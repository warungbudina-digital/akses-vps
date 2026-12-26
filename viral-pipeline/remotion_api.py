#!/usr/bin/env python3
"""remotion_api.py — backend input_remotion.html (pipeline.obc-crypto.com).

User tempel <job>.remotion-props.json yang SUDAH JADI (hasil ir_to_remotion.py,
dijalankan manual per job, BUKAN bagian servis ini) ke satu textarea -> servis
ini: (1) dispatch render via GitHub Actions workflow_dispatch di repo publik
remotion-gha-test (CI minutes gratis tak terbatas -- GANTI render manual lewat
Codespace yg dipakai v1), (2) poll run sampai selesai, (3) unduh artifact mp4,
(4) push ke RN7 /sdcard/Movies/Seal/ (folder SAMA PERSIS dgn footage manual
Pexels/Pixabay yg sudah ada -- reuse push_raw_footage.resolve_udid/adb_push/adb,
JANGAN duplikasi). Lihat plan nifty-launching-hamming.md bagian "v2" utk
rasional lengkap tiap keputusan desain di bawah.

Pola arsitektur SAMA PERSIS manual_fetch_api.py: ThreadingHTTPServer, Bearer
token dari ~/.config/viral-dashboard/credentials.env (SAMA token, localStorage
key sama di frontend), bind 172.19.0.1:<PORT> (gateway docker -- nginx jalan
di container, bukan host), POST trigger threading.Thread background, status
ditulis file JSON di-poll via GET, _recover_interrupted() saat startup.

(2026-12-19) 2 lane render independen (akun GitHub kedua clawapp193, lihat
_load_lanes()) -- tiap lane genggam 1 job end-to-end (dispatch..push RN7),
jadi 2 job bisa render BERSAMAAN (beda akun = beda GHA concurrency group).
Operasi hub-saja yg jalan setelah job lepas lane (apply-narration, retry
push-only) diserialkan terpisah lewat _hub_only_busy (hub RAM terbatas).

Kenapa gzip+base64 utk props (bukan JSON mentah) sbg workflow_dispatch input:
batas ukuran payload workflow_dispatch (~65535 karakter, dilaporkan komunitas,
tak terdokumentasi gamblang resmi) -- video panjang/banyak caption bisa
mendekati itu kalau JSON mentah. gzip+base64 kompres besar utk teks berulang,
beri headroom jauh lebih besar. TETAP bukan commit ke git (.gitignore
*.remotion-props.json di repo remotion-gha-test TETAP berlaku) -- cuma lapis
encoding tambahan di atas workflow_dispatch input yg sudah dipakai sejak awal.

Env: REMOTION_API_PORT (default 8100), REMOTION_API_BIND (default 172.19.0.1).
"""
import base64
import glob
import gzip
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import push_raw_footage as prf  # reuse resolve_udid/adb/adb_push -- jangan duplikasi
import sfx_rules  # (v4) turunan kategori+cue SFX dari scenespec -- lihat plan "v4"
import sfx_fetch  # (v4) klien Freesound + cache lokal -- lihat plan "v4"

REPRO_DIR = os.path.expanduser("~/viral-pipeline/reproductions")  # symlink sama persis manual_fetch_api.py
GH_BIN = os.path.expanduser("~/bin/gh")  # path absolut -- PATH systemd mungkin tak include ~/bin
GH_REF = "main"
WORKFLOW_FILE = "render-repro.yml"
ARTIFACT_NAME = "repro-video"
RN7_TARGET = "/sdcard/Movies/Seal/remotion/"  # (2026-11-28, permintaan user) subfolder
                                                # KHUSUS hasil Remotion -- terpisah dr flat
                                                # footage Pexels/Pixabay di Seal/ root
RN7_CONTAINER = "tool-appium-appium-1"
RN7_IP = "10.66.66.6"

ENCODED_PAYLOAD_LIMIT = 60_000       # karakter, margin aman dr batas workflow_dispatch ~65535
DISK_FLOOR_MB = 1024                 # host cuma ~6GB bebas -- lebih ketat dr manual_fetch_api (700MB)
DISPATCH_FIND_TIMEOUT_SEC = 90        # tunggu run muncul di gh run list
RUN_POLL_INTERVAL_SEC = 10
RENDER_POLL_TIMEOUT_SEC = 260 * 60    # > timeout-minutes workflow render-repro.yml (240, naik dr 150 25/12) + buffer antre

REQUIRED_PROPS_FIELDS = ("fps", "width", "height", "total_frames", "captions", "phases")

BIND = os.getenv("REMOTION_API_BIND", "172.19.0.1")
PORT = int(os.getenv("REMOTION_API_PORT", "8100"))
TOKEN_FILE = os.path.expanduser("~/.config/viral-dashboard/credentials.env")  # SAMA token, jgn bikin key baru

ACTIVE_STATES = {"dispatching", "rendering", "downloading_artifact", "muxing_audio",
                  "muxing_narration", "pushing_rn7"}

SFX_CACHE_N = 2  # kandidat per kategori yg dipertahankan di cache utk auto-mux (just-in-time)

JOB_ID_RE = re.compile(r"^(?:job-)?([A-Za-z0-9_-]{1,40})$")


def log(*a):
    print("[remotion_api]", *a, file=sys.stderr, flush=True)


def _load_lanes():
    """N lane render independen (2026-12-19 lane-2 clawapp193, 2026-12-20
    digeneralisasi utk lane-3 clawapp810 dst) -- tiap akun GitHub tambahan
    bikin job-N lain tak perlu antre satu akun, DAN ke depan dipakai utk
    model template render yg berbeda/lebih eksperimental (rencana user,
    lihat project memory remotion_studio_render_pipeline). Lane "primary"
    pakai auth `gh` CLI yg SUDAH login (warungbudina-digital) -- token=None
    artinya _gh() tak override env GH_TOKEN, jalur lama (teruji bertahun-
    tahun) nol berubah. Tiap lane tambahan di-scan dari
    ~/.config/github-<nama>/credentials.env (nama lane = suffix folder
    setelah "github-") -- OPSIONAL per-file: kalau satu file kredensial
    tak ada/rusak, lane itu di-skip (log, bukan exception) dan lane lain +
    primary tetap jalan (nol downtime kalau satu token nanti dicabut/
    diganti)."""
    lanes = {"primary": {"repo": "warungbudina-digital/remotion-gha-test", "token": None}}
    for cred_path in sorted(glob.glob(os.path.expanduser("~/.config/github-*/credentials.env"))):
        lane_name = os.path.basename(os.path.dirname(cred_path)).removeprefix("github-")
        try:
            env = {}
            with open(cred_path) as f:
                for line in f:
                    line = line.strip()
                    if "=" in line and not line.startswith("#"):
                        k, v = line.split("=", 1)
                        env[k.strip()] = v.strip()
            if env.get("GH_TOKEN") and env.get("GH_REPO"):
                lanes[lane_name] = {"repo": env["GH_REPO"], "token": env["GH_TOKEN"]}
            else:
                log(f"lane {lane_name} tak dimuat: {cred_path} ada tapi GH_TOKEN/GH_REPO kosong")
        except Exception as e:
            log(f"lane {lane_name} tak dimuat (bukan fatal, lane lain tetap jalan): {e!r}"[:300])
    return lanes


LANES = _load_lanes()

# _lane_busy: tahap DISPATCH..PUSH digenggam PENUH end-to-end oleh satu job
# per lane (satu lane = satu akun GitHub, tiap akun py GHA concurrency group
# `render-repro` sendiri di render-repro.yml -- 2 lane = 2 render paralel
# nyata). _hub_only_busy: operasi hub-SAJA yg jalan SETELAH job lepas lane
# (apply-narration, retry push-only) -- diserialkan TERPISAH dari lane, krn
# hub cuma ~135MB RAM bebas (diukur 2026-12-19) & operasi ini (ffmpeg mux
# audio -c:v copy, adb push) tetap pakai CPU/network hub walau videonya
# sendiri dirender di runner GitHub, bukan di sini.
_lock = threading.Lock()
_lane_busy = {name: None for name in LANES}
_hub_only_busy = {"job_id": None}


def _claim_lane(nid, preferred=None):
    """Klaim 1 lane utk job `nid`, atomic (pick+set 1x lock). `preferred`
    opsional (dari field 'lane' di request) -- kalau diisi tapi lane itu
    sedang dipakai, GAGAL (bukan fallback diam ke lane lain -- user yg minta
    lane spesifik harus tahu kalau itu masih sibuk). Return (lane_name, None)
    kalau sukses, atau (None, pesan_error)."""
    with _lock:
        if preferred:
            if preferred not in LANES:
                return None, f"lane '{preferred}' tak dikenal (tersedia: {', '.join(LANES)})"
            if _lane_busy.get(preferred) is not None:
                return None, f"lane '{preferred}' sedang dipakai job-{_lane_busy[preferred]}"
            _lane_busy[preferred] = nid
            return preferred, None
        for name in LANES:
            if _lane_busy.get(name) is None:
                _lane_busy[name] = nid
                return name, None
        busy_desc = ", ".join(f"{k}=job-{v}" for k, v in _lane_busy.items())
        return None, f"semua lane sedang render ({busy_desc})"


def _release_lane(lane):
    if not lane:
        return
    with _lock:
        if _lane_busy.get(lane) is not None:
            _lane_busy[lane] = None


def load_token():
    try:
        with open(TOKEN_FILE) as f:
            for line in f:
                line = line.strip()
                if line.startswith("DASHBOARD_TOKEN="):
                    return line.split("=", 1)[1].strip()
    except FileNotFoundError:
        pass
    return None


TOKEN = load_token()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _disk_avail_mb(path="/"):
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize // (1024 * 1024)


def norm_id(raw):
    m = JOB_ID_RE.match((raw or "").strip())
    return m.group(1) if m else None


def _job_dir(nid):
    # ✅2026-12-21: nid "<id>-short" (lihat ir_to_vn.py pick_short_window()) TAK
    # dapat folder top-level sendiri -- file turunan short (ir.json/srt/props/
    # scenespec) selalu ditulis orchestrator.py/ir_to_vn.py/package_remotion_
    # handoff.py DI DALAM folder job UTAMA (reproductions/job-<id>/), cuma nama
    # file-nya dikasih akhiran -short. Tanpa strip ini, _job_dir("26-short")
    # akan resolve ke reproductions/job-26-short/remotion/ (folder lain yg TAK
    # PERNAH dibuat) -- render/narasi short jadi "file tak ketemu" terus.
    base = nid[:-len("-short")] if nid.endswith("-short") else nid
    return os.path.join(REPRO_DIR, f"job-{base}", "remotion")


def _props_path(nid):
    return os.path.join(_job_dir(nid), f"job-{nid}.remotion-props.json")


def _scenespec_path(nid):
    return os.path.join(_job_dir(nid), f"job-{nid}.scenespec.json")


def _sfx_cues_path(nid):
    """(v4) override OPSIONAL dari AI lain (via ZIP handoff §9) -- array
    [{"scene_index":N,"freesound_id":"<id>"}]. Kalau tak ada, auto-derivasi
    sfx_rules.py dipakai apa adanya."""
    return os.path.join(_job_dir(nid), f"job-{nid}.sfx_cues.json")


def _status_path(nid):
    return os.path.join(_job_dir(nid), f"job-{nid}.remotion-status.json")


def _mp4_path(nid):
    return os.path.join(_job_dir(nid), f"job-{nid}.repro.mp4")


def _narration_path(nid):
    """Konvensi nama tetap dari tts_api.py -- JANGAN cocok file `.OLD-*` (versi lama
    yg sengaja disisihkan, lihat reproductions/job-10/tts/). Provider ganti ElevenLabs
    -> Gemini TTS 2026-12-10: cek nama baru dulu, fallback ke nama lama utk job lama
    yang narasinya sudah digenerate sebelum migrasi (jangan patahkan job-10 dkk).

    (2026-12-21) Tulis ULANG pakai pola _job_dir() (strip "-short" ke folder
    job UTAMA) -- fungsi ini TAK reuse _job_dir() krn subfolder beda ("tts",
    bukan "remotion"), tapi aturan nest-nya harus SAMA PERSIS, jangan sampai
    cuma _job_dir() yg kebenerin sementara fungsi ini tetap pakai nid mentah."""
    base = nid[:-len("-short")] if nid.endswith("-short") else nid
    tts_dir = os.path.join(REPRO_DIR, f"job-{base}", "tts")
    gemini_path = os.path.join(tts_dir, f"job-{nid}-narration-gemini.mp3")
    if os.path.isfile(gemini_path):
        return gemini_path
    return os.path.join(tts_dir, f"job-{nid}-narration-elevenlabs.mp3")


def _read_json(path, default=None):
    if not os.path.isfile(path):
        return default
    try:
        return json.load(open(path))
    except Exception:
        return default


def _write_status(nid, status):
    os.makedirs(_job_dir(nid), exist_ok=True)
    status["updated_utc"] = _now()
    json.dump(status, open(_status_path(nid), "w"), ensure_ascii=False, indent=2)


def _gh(args, timeout=30, lane="primary"):
    """TAK PERNAH raise -- pola sh_safe()/adb() di orchestrator.py/push_raw_footage.py,
    stderr/stdout gabung demi pesan error asli apa pun bentuknya.

    `lane` pilih token lewat env var GH_TOKEN PER-PANGGILAN (BUKAN `gh auth
    switch` -- itu state GLOBAL di ~/.config/gh/hosts.yml, 2 lane dispatch
    bersamaan akan saling tabrak kalau pakai switch). Lane "primary" (token
    None) = pakai auth `gh` CLI yg sudah login, nol env override, SAMA PERSIS
    perilaku lama."""
    env = None
    tok = (LANES.get(lane) or {}).get("token")
    if tok:
        env = dict(os.environ)
        env["GH_TOKEN"] = tok
    try:
        r = subprocess.run([GH_BIN] + args, capture_output=True, text=True, timeout=timeout, env=env)
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 1, "", f"timeout {timeout}s"
    except Exception as e:
        return 1, "", repr(e)[:300]


def _run_render(nid, lane, props_text, encoded_b64, props_meta, scenespec_b64=None):
    jid = f"job-{nid}"
    repo = LANES[lane]["repo"]
    status = _read_json(_status_path(nid)) or {}
    status["lane"] = lane
    status["gh_repo"] = repo
    nonce = uuid.uuid4().hex[:8]

    def fail(stage, message):
        status.update(state="error", error_stage=stage, message=message)
        _write_status(nid, status)
        log(f"[{jid}] ERROR @ {stage}: {message}")

    try:
        # ---- Tahap 1: dispatching ----
        status.update(state="dispatching", error_stage=None,
                       message=f"Mengirim ke GitHub Actions (lane {lane})...", nonce=nonce)
        _write_status(nid, status)

        dispatch_before = time.time()
        gh_args = ["workflow", "run", WORKFLOW_FILE,
                   "--repo", repo, "--ref", GH_REF,
                   "-f", f"job_id={jid}", "-f", f"nonce={nonce}",
                   "-f", f"props_gz_b64={encoded_b64}"]
        if scenespec_b64:
            # Scene-spec OPSIONAL (lihat src/explainer/SCENESPEC.md) -- kalau
            # kosong, render-repro.yml fallback ke ReproFromIR spt biasa.
            gh_args += ["-f", f"scenespec_gz_b64={scenespec_b64}"]
        rc, out, err = _gh(gh_args, timeout=30, lane=lane)
        if rc != 0:
            fail("dispatching", f"gh workflow run gagal (rc={rc}): {(err or out).strip()[:500]}")
            return

        run_id = None
        deadline = dispatch_before + DISPATCH_FIND_TIMEOUT_SEC
        while time.time() < deadline and run_id is None:
            rc2, out2, err2 = _gh(["run", "list", "--repo", repo,
                                    "--workflow", WORKFLOW_FILE, "-e", "workflow_dispatch",
                                    "--json", "databaseId,status,conclusion,createdAt,displayTitle",
                                    "--limit", "10"], timeout=30, lane=lane)
            if rc2 == 0:
                try:
                    runs = json.loads(out2 or "[]")
                except json.JSONDecodeError:
                    runs = []
                cand = [r for r in runs if nonce in (r.get("displayTitle") or "")]
                if cand:
                    run_id = cand[0]["databaseId"]
                    break
            time.sleep(3)

        if run_id is None:
            fail("dispatching",
                 f"dispatch terkirim tapi run tak muncul dlm {DISPATCH_FIND_TIMEOUT_SEC}s -- "
                 f"cek manual https://github.com/{repo}/actions")
            return

        run_url = f"https://github.com/{repo}/actions/runs/{run_id}"
        log(f"[{jid}] run ditemukan ({lane}): {run_url}")

        # ---- Tahap 2: rendering ----
        status.update(state="rendering", run_id=run_id, run_url=run_url,
                       message=f"Render berjalan di GitHub Actions ({run_url})...")
        _write_status(nid, status)

        t0 = time.time()
        deadline2 = t0 + RENDER_POLL_TIMEOUT_SEC
        info = None
        while time.time() < deadline2:
            rc3, out3, err3 = _gh(["run", "view", str(run_id), "--repo", repo,
                                    "--json", "status,conclusion"], timeout=30, lane=lane)
            if rc3 == 0:
                try:
                    info = json.loads(out3)
                except json.JSONDecodeError:
                    info = None
            if info and info.get("status") == "completed":
                break
            mins = int((time.time() - t0) // 60)
            status["message"] = f"Render berjalan di GitHub Actions ({mins} menit berjalan)... {run_url}"
            _write_status(nid, status)
            time.sleep(RUN_POLL_INTERVAL_SEC)
        else:
            fail("rendering", f"timeout >{RENDER_POLL_TIMEOUT_SEC // 60} menit, run mungkin masih jalan: {run_url}")
            return

        if not info or info.get("conclusion") != "success":
            rc4, out4, err4 = _gh(["run", "view", str(run_id), "--repo", repo, "--log-failed"], timeout=60, lane=lane)
            tail = (out4 or err4 or "").strip()[-3000:]
            fail("rendering", f"render GHA gagal (conclusion={info.get('conclusion') if info else '?'}): {tail}")
            return

        # ---- Tahap 3: downloading_artifact ----
        status.update(state="downloading_artifact", message="Render selesai, mengunduh video...")
        _write_status(nid, status)

        rc5, out5, err5 = _gh(["api", f"repos/{repo}/actions/runs/{run_id}/artifacts"], timeout=30, lane=lane)
        if rc5 != 0:
            fail("downloading_artifact", f"gagal ambil daftar artifact (rc={rc5}): {(err5 or out5).strip()[:500]}")
            return
        try:
            arts = json.loads(out5).get("artifacts", [])
        except json.JSONDecodeError:
            arts = []
        art = next((a for a in arts if a.get("name") == ARTIFACT_NAME), None)
        if not art:
            fail("downloading_artifact",
                 f"artifact '{ARTIFACT_NAME}' tak ditemukan di run {run_id} (conclusion success tapi artifact kosong?)")
            return

        need_mb = art.get("size_in_bytes", 0) / 1024 / 1024 * 1.2  # buffer ekstraksi
        avail_mb = _disk_avail_mb()
        if avail_mb - need_mb < DISK_FLOOR_MB:
            fail("downloading_artifact",
                 f"disk hub {avail_mb}MB, artifact butuh ~{need_mb:.0f}MB -- di bawah floor {DISK_FLOOR_MB}MB")
            return

        dl_timeout = max(300, int(art.get("size_in_bytes", 0) / 1024 / 1024 * 3))
        rc6, out6, err6 = _gh(["run", "download", str(run_id), "--repo", repo,
                                "--name", ARTIFACT_NAME, "-D", _job_dir(nid)], timeout=dl_timeout, lane=lane)
        downloaded = os.path.join(_job_dir(nid), "repro.mp4")
        if rc6 != 0 or not os.path.isfile(downloaded) or os.path.getsize(downloaded) == 0:
            fail("downloading_artifact", f"gh run download gagal/kosong (rc={rc6}): {(err6 or out6).strip()[:500]}")
            return

        os.replace(downloaded, _mp4_path(nid))
        local_size = os.path.getsize(_mp4_path(nid))
        status["local_mp4_path"] = _mp4_path(nid)
        status["local_size_bytes"] = local_size
        _write_status(nid, status)
        log(f"[{jid}] artifact terunduh: {local_size} bytes")

        _apply_sfx(nid, status)
        _try_auto_narration(nid, status)
        _push_to_rn7(nid, status)

    except Exception as e:
        fail("unknown", f"exception tak terduga: {e!r}"[:500])
    finally:
        _release_lane(lane)


def _apply_sfx(nid, status):
    """(v4) Tahap OPSIONAL antara unduh artifact & push RN7 -- tempel sound
    effect (SFX) otomatis ke video senyap hasil Remotion, dari file NYATA
    Freesound (cache lokal sfx_fetch.py), diturunkan dari scenespec via
    sfx_rules.py. Dipanggil dari _run_render DAN _resume_from_run (pola sama
    _push_to_rn7 -- fungsi dibagi persis demi alasan itu).

    Fail-open PENUH & SENGAJA dibungkus try/except SATU LAPIS LUAS (bukan
    per-langkah): scenespec tak ada/kosong, token Freesound kosong, Freesound
    down, atau ffmpeg gagal -> log & return, video senyap ASLI tetap dipush
    apa adanya. Audio adalah BONUS di atas video yg sudah susah-payah lolos
    render+verifikasi -- bug di fitur ini TAK BOLEH menggagalkan job."""
    jid = f"job-{nid}"
    try:
        scenespec = _read_json(_scenespec_path(nid))
        if not scenespec:
            return  # job ReproFromIR tanpa scenespec -- nol mux, ini BUKAN error
        cues = sfx_rules.derive_cues(scenespec)
        if not cues:
            return  # scenespec ada tapi nol scene/template dikenali -- nol mux

        status.update(state="muxing_audio", message="Menyisipkan sound effect otomatis...")
        _write_status(nid, status)

        token = sfx_fetch.load_token()
        sfx_fetch.ensure_cached(sfx_rules.needed_categories(scenespec), token, n=SFX_CACHE_N)

        # Override OPSIONAL dari AI lain (ZIP handoff §9) -- scene_index -> freesound_id.
        # Tak ada file -> dict kosong, auto-derivasi dipakai 100% apa adanya.
        overrides = {}
        override_obj = _read_json(_sfx_cues_path(nid))
        if isinstance(override_obj, list):
            for item in override_obj:
                if isinstance(item, dict) and "scene_index" in item and "freesound_id" in item:
                    try:
                        overrides[int(item["scene_index"])] = str(item["freesound_id"])
                    except (TypeError, ValueError):
                        continue

        props_meta = status.get("props_meta") or {}
        fps = props_meta.get("fps") or 30
        total_frames = props_meta.get("total_frames")
        if not total_frames:
            log(f"[{jid}] sfx: total_frames tak ada di props_meta, mux dilewati")
            return
        total_sec = total_frames / fps

        AFMT = "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo"
        video_path = _mp4_path(nid)
        # input 1 = base diam sepanjang DURASI PERSIS video -- jaga -shortest
        # di bawah jadi cuma pengaman, BUKAN yg menentukan durasi (kalau cue
        # SFX berakhir lebih awal dari video, video TIDAK ikut terpotong).
        inputs = ["-i", video_path,
                  "-f", "lavfi", "-t", f"{total_sec:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
        filt = [f"[1:a]{AFMT}[abase]"]
        labels = ["[abase]"]
        used = 0
        for cue in cues:
            override_id = overrides.get(cue.get("scene_index"))
            path = sfx_fetch.get_cached_path(override_id) if override_id else None
            if not path:
                path = sfx_fetch.pick_cached(cue["category"])  # fallback: auto, atau override id belum ter-cache
            if not path:
                continue  # kategori ini belum/tak ter-cache -- lewati cue ini saja
            inputs += ["-i", path]
            idx = 2 + used
            ms = max(0, int(cue["frame"] / fps * 1000))
            vol = 0.5 + 0.25 * cue.get("intensity", 1)  # intensity 1-3 -> 0.75/1.0/1.25
            filt.append(f"[{idx}:a]adelay={ms}|{ms},volume={vol},{AFMT}[sfx{used}]")
            labels.append(f"[sfx{used}]")
            used += 1
        if used == 0:
            log(f"[{jid}] sfx: nol kategori ter-cache (cek FREESOUND_API_KEY/jaringan), mux dilewati")
            return
        filt.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:dropout_transition=0[aout]")

        muxed_path = video_path + ".sfx.mp4"
        cmd = ["ffmpeg", "-y", *inputs,
               "-filter_complex", ";".join(filt),
               "-map", "0:v", "-map", "[aout]",
               "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest",
               "-movflags", "+faststart", muxed_path]
        # timeout skala jumlah input amix -- diukur nyata lokal: 79 cue (job-3
        # 46-scene) = 50.5dtk dgn -c:v copy. 120dtk tetap (cukup utk job kecil/
        # synthetic), +2dtk/cue di atas itu biar video long-form macam ini
        # punya margin asli, bukan cuma lolos di box dev yg mungkin lebih
        # longgar dari hub produksi.
        ffmpeg_timeout = max(120, 120 + used * 2)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=ffmpeg_timeout)
        if r.returncode != 0 or not os.path.isfile(muxed_path) or os.path.getsize(muxed_path) == 0:
            log(f"[{jid}] sfx: ffmpeg mux gagal (rc={r.returncode}): {(r.stderr or '').strip()[-500:]}")
            if os.path.isfile(muxed_path):
                os.remove(muxed_path)
            return

        os.replace(muxed_path, video_path)
        status["local_size_bytes"] = os.path.getsize(video_path)
        status["sfx_cues_applied"] = used
        _write_status(nid, status)
        log(f"[{jid}] sfx: {used}/{len(cues)} cue termux ke video ({status['local_size_bytes']} bytes)")
    except Exception as e:
        log(f"[{jid}] sfx: exception tak terduga (dilewati, video senyap tetap dipush): {e!r}"[:500])


def _narration_duration_sec(path):
    """ffprobe durasi audio file narasi. None kalau gagal/tak ada stream audio."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a",
                             "-show_entries", "stream=duration", "-of",
                             "default=noprint_wrappers=1:nokey=1", path],
                            capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip())
    except (ValueError, TypeError, subprocess.TimeoutExpired, OSError):
        return None


def _narration_mismatch_hint(nid):
    """Baca tts/job-<id>.narration-realign-status.json (kalau ada) utk kasih
    petunjuk konkret di pesan error -- bukan cuma angka selisih durasi. File
    ini opsional (job era ElevenLabs lama tak punya), jadi absennya BUKAN error,
    cuma fallback ke pesan generik. (2026-12-21) nest "-short" ke folder job
    utama, sama persis _job_dir()/_narration_path()."""
    base = nid[:-len("-short")] if nid.endswith("-short") else nid
    realign_path = os.path.join(REPRO_DIR, f"job-{base}", "tts",
                                 f"job-{nid}.narration-realign-status.json")
    realign = _read_json(realign_path)
    if not realign:
        return ("narasi tak pernah di-realign ke timing video (job lama?) -- jalankan "
                 f"'python3 narration_realign.py job-{nid}' manual, lalu render ulang "
                 "scenespec baru sebelum mux.")
    state = realign.get("state")
    if state == "paused_c50_offline":
        return ("step narration_realign (4b) terhenti krn Cloud Shell .50 offline saat "
                "narasi ini dibuat -- aktifkan .50, jalankan ulang "
                f"'python3 narration_realign.py job-{nid}', lalu minta scenespec baru "
                "dirender ULANG (total_frames akan berubah) sebelum klik Mux Narasi lagi.")
    if state == "done":
        return ("narration_realign sudah PERNAH sukses tapi video yg di-mux sekarang "
                "tampaknya dirender dari scenespec SEBELUM/SESUDAH realign itu (timing "
                "tak nyambung) -- cek scenespec saat ini dibangun dari total_frames yg "
                "mana, render ulang kalau perlu.")
    return f"status narration_realign terakhir: {state!r} -- cek {realign_path}."


def _narration_precheck(nid, status):
    """Validasi SINKRON (nol side-effect) dipanggil endpoint SEBELUM thread
    background dimulai -- supaya respons 4xx langsung & status.json TAK
    disentuh kalau precondition gagal (dulu: mp3 hilang bikin status "done"
    yg sehat ketimpa "error" krn validasi baru ketahuan DI DALAM thread).
    Dipanggil lagi di awal _apply_narration() sbg defense-in-depth. Return
    pesan error (str) atau None kalau lolos.

    Cek durasi narasi vs durasi video YG DIHARAPKAN (dari props_meta.total_frames,
    bukan pull video 100+MB dari RN7 dulu) ditambahkan di sini -- sebelumnya gate
    ini cuma dicek SETELAH pull+ffmpeg mux penuh (mahal, baru ketahuan gagal di
    ujung). Gate ini JUGA simetris (lebih panjang ATAU lebih pendek sama-sama
    ditolak) -- gate lama di _apply_narration cuma ffprobe OUTPUT hasil amix
    duration=longest, yg otomatis adur==vdur kalau narasi LEBIH PENDEK dari
    video (longest branch pilih video), jadi narasi kurang panjang pernah lolos
    diam-diam. Gate lama DIPERTAHANKAN sbg defense-in-depth kedua (reencode bisa
    geser durasi dikit), bukan diganti."""
    if status.get("narration_muxed"):
        return ("narasi SUDAH termux di video ini sebelumnya -- klik lagi akan "
                 "menumpuk narasi kedua (gema). Render ulang dulu kalau mau ganti narasi.")
    narration_path = _narration_path(nid)
    if not os.path.isfile(narration_path):
        return f"file narasi tak ada: {narration_path}"
    if not os.path.isfile(_mp4_path(nid)) and not status.get("rn7_path"):
        return "video lokal tak ada & rn7_path kosong -- job ini belum pernah selesai"
    props_meta = status.get("props_meta") or {}
    total_frames = props_meta.get("total_frames")
    fps = props_meta.get("fps") or 30
    if total_frames:
        expected_video_sec = total_frames / fps
        adur = _narration_duration_sec(narration_path)
        if adur is not None and abs(expected_video_sec - adur) > 0.5:
            hint = _narration_mismatch_hint(nid)
            return (f"durasi narasi ({adur:.1f}dtk) tak cocok durasi video "
                     f"({expected_video_sec:.1f}dtk, selisih "
                     f"{abs(expected_video_sec - adur):.1f}dtk >0.5dtk) -- {hint}")
    return None


def _apply_narration(nid, status):
    """Tahap OPSIONAL, dipicu MANUAL dari dashboard (tombol terpisah di
    input_remotion.html, endpoint /apply-narration) -- BUKAN bagian otomatis
    _run_render. Alasan manual (beda dari _apply_sfx yg otomatis): file narasi
    disiapkan lewat proses terpisah (tts_api.py/inputsrt.html, pakai Gemini TTS
    sejak 2026-12-10, kadang direvisi beberapa kali -- lihat *.OLD-*.mp3 di
    reproductions/job-10/tts/), jarang siap PAS saat render dipicu. User klik
    sendiri begitu file narasi final ada, sama pola /retry.

    Beda dari _apply_sfx (fail-open, SFX cuma bonus): narasi BUKAN bonus --
    gagal verifikasi durasi video/audio -> DIBATALKAN, mp4 asli (SFX only)
    tak disentuh, caller dapat (False, alasan) jelas.

    Return (ok: bool, message: str)."""
    jid = f"job-{nid}"
    precheck_err = _narration_precheck(nid, status)
    if precheck_err:
        return False, precheck_err
    narration_path = _narration_path(nid)

    # Video lokal biasanya SUDAH DIHAPUS oleh _push_to_rn7 (local_mp4_path=None)
    # -- tarik ulang dari RN7 dulu kalau belum ada, byte-exact thd local_size_bytes
    # tercatat (gotcha adb besar: exec-out bisa truncate senyap, lihat memori
    # project_seal_rn7_audit.md).
    video_path = _mp4_path(nid)
    if not os.path.isfile(video_path):
        rn7_path = status.get("rn7_path")
        if not rn7_path:
            return False, "video lokal tak ada & rn7_path kosong -- job ini belum pernah selesai"
        # Pull + mux butuh video asli + file ditarik + file hasil mux hidup
        # bersamaan sesaat (~3x local_size_bytes puncaknya) -- cek longgar 2x
        # cukup krn video asli dihapus stlh _push_to_rn7 sukses biasanya,
        # TAPI disk hub tipis (lihat DISK_FLOOR_MB), mending gagal di sini
        # drpd ffmpeg mogok separuh jalan nanti.
        need_mb = ((status.get("local_size_bytes") or 0) * 2) / 1024 / 1024
        avail_mb = _disk_avail_mb()
        if avail_mb - need_mb < DISK_FLOOR_MB:
            return False, f"disk hub {avail_mb}MB, mux narasi butuh ~{need_mb:.0f}MB -- di bawah floor {DISK_FLOOR_MB}MB"
        udid = prf.resolve_udid(RN7_CONTAINER, RN7_IP)
        if not udid:
            return False, "RN7 tak terjangkau adb -- coba lagi nanti"
        tmp_pull = video_path + ".pulled-tmp"
        pull_timeout = max(300, int((status.get("local_size_bytes") or 0) / (256 * 1024)))
        rc, msg = prf.adb_pull(RN7_CONTAINER, udid, rn7_path, tmp_pull, timeout=pull_timeout)
        ok_size = os.path.isfile(tmp_pull) and os.path.getsize(tmp_pull) > 0
        expected_size = status.get("local_size_bytes")
        if rc != 0 or not ok_size:
            if os.path.isfile(tmp_pull):
                os.remove(tmp_pull)
            return False, f"gagal tarik video dari RN7 (rc={rc}): {msg}"
        pulled_size = os.path.getsize(tmp_pull)
        if expected_size and pulled_size != expected_size:
            os.remove(tmp_pull)
            return False, (f"ukuran video tertarik {pulled_size} byte != "
                            f"{expected_size} byte tercatat -- pull gagal/korup, coba lagi")
        os.replace(tmp_pull, video_path)
        log(f"[{jid}] narasi: video ditarik ulang dari RN7 ({os.path.getsize(video_path)} bytes)")

    status.update(state="muxing_narration", message="Menyisipkan narasi (dipicu manual dari dashboard)...")
    _write_status(nid, status)

    props_meta = status.get("props_meta") or {}
    total_frames = props_meta.get("total_frames")
    fps = props_meta.get("fps") or 30
    total_sec = (total_frames / fps) if total_frames else 2000

    AFMT = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
    muxed_path = video_path + ".narrated.mp4"

    # _apply_sfx() fail-open bisa lolos hasilkan video TANPA audio track sama
    # sekali (scenespec kosong/Freesound down/nol cue cocok) -- `[0:a]` di
    # filter_complex akan bikin ffmpeg gagal keras (bukan fail-open) kalau
    # dipaksa tanpa cek. Base diam via anullsrc kalau video memang bisu, pola
    # SAMA PERSIS base `_apply_sfx` sendiri.
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a",
                            "-show_entries", "stream=index", "-of", "csv=p=0", video_path],
                           capture_output=True, text=True, timeout=30)
    video_has_audio = bool((probe.stdout or "").strip())
    if video_has_audio:
        bg_inputs = ["-i", video_path]
        bg_filter = f"[0:a]{AFMT},volume=0.7[bg]"
        fg_idx = 1
    else:
        log(f"[{jid}] narasi: video tanpa audio track (SFX fail-open?), base diam anullsrc dipakai")
        bg_inputs = ["-i", video_path, "-f", "lavfi", "-t", f"{total_sec:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        bg_filter = f"[1:a]{AFMT}[bg]"
        fg_idx = 2

    cmd = ["ffmpeg", "-y", *bg_inputs, "-i", narration_path,
           "-filter_complex",
           f"{bg_filter};[{fg_idx}:a]{AFMT},volume=1.0[fg];"
           f"[bg][fg]amix=inputs=2:normalize=0:dropout_transition=0:duration=longest[aout]",
           "-map", "0:v", "-map", "[aout]",
           "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
           "-movflags", "+faststart", muxed_path]
    # Diukur NYATA job-10 (60897 frame/30fps=2029.9dtk): mux ~210dtk vs floor
    # lama 300dtk (size-based, 428MB/2MB=214) -- 70% budget terpakai, NYARIS utk
    # video skala ini, bakal GAGAL utk video lbh panjang. Skala dari DURASI
    # (audio re-encode mendominasi, bukan size file) + margin 2x diukur.
    ffmpeg_timeout = max(600, int(2 * total_sec))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=ffmpeg_timeout)
    except subprocess.TimeoutExpired:
        if os.path.isfile(muxed_path):
            os.remove(muxed_path)
        return False, f"ffmpeg timeout >{ffmpeg_timeout}s"
    if r.returncode != 0 or not os.path.isfile(muxed_path) or os.path.getsize(muxed_path) == 0:
        if os.path.isfile(muxed_path):
            os.remove(muxed_path)
        return False, f"ffmpeg mux gagal (rc={r.returncode}): {(r.stderr or '').strip()[-500:]}"

    # Gate WAJIB (bukan cuma exit=0 ffmpeg -- lihat feedback_kegagalan_menyamar_sukses):
    # durasi video vs audio hasil mux harus dekat, else video/narasi "sukses" tp kepotong senyap.
    def _dur(path, stream):
        rr = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream,
                              "-show_entries", "stream=duration", "-of",
                              "default=noprint_wrappers=1:nokey=1", path],
                             capture_output=True, text=True, timeout=30)
        try:
            return float(rr.stdout.strip())
        except (ValueError, TypeError):
            return None

    vdur = _dur(muxed_path, "v:0")
    adur = _dur(muxed_path, "a:0")
    if vdur is None or adur is None or abs(vdur - adur) > 0.5:
        os.remove(muxed_path)
        return False, f"verifikasi durasi gagal: video={vdur} audio={adur} (selisih >0.5dtk)"

    # Gate WAJIB kedua: durasi cocok TAK membuktikan narasi NYATA ada di track
    # (mp3 sumber bisa senyap/korup, amix tetap "sukses" durasi-wise) --
    # volumedetect 3 jendela tersebar (15/50/85% durasi) mean_volume harus di
    # atas floor WAJAR (narasi kontinu job-10 terverifikasi -19 s/d -20dB;
    # SFX-doang/jeda bisa serendah -91dB -- lihat project_remotion_studio_render_pipeline.md).
    def _mean_volume(path, start, dur=30):
        rr = subprocess.run(["ffmpeg", "-ss", str(max(0, start)), "-t", str(dur), "-i", path,
                              "-vn", "-af", "volumedetect", "-f", "null", "-"],
                             capture_output=True, text=True, timeout=60)
        m = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", rr.stderr or "")
        return float(m.group(1)) if m else None

    MEAN_VOLUME_FLOOR_DB = -35.0
    windows = sorted({max(0, min(int(vdur * f), max(0, vdur - 31))) for f in (0.15, 0.5, 0.85)})
    levels = [(t, _mean_volume(muxed_path, t)) for t in windows]
    bad = [(t, db) for t, db in levels if db is None or db < MEAN_VOLUME_FLOOR_DB]
    if bad:
        os.remove(muxed_path)
        return False, (f"verifikasi volumedetect gagal di {len(bad)}/{len(levels)} jendela "
                        f"(< {MEAN_VOLUME_FLOOR_DB}dB, narasi mungkin senyap/korup): {levels}")
    log(f"[{jid}] narasi: volumedetect {len(levels)} jendela OK: {levels}")

    os.replace(muxed_path, video_path)
    status["local_mp4_path"] = video_path
    status["local_size_bytes"] = os.path.getsize(video_path)
    status["narration_muxed"] = True
    status["narration_source"] = narration_path
    _write_status(nid, status)
    log(f"[{jid}] narasi termux ({status['local_size_bytes']} bytes, durasi v={vdur:.1f}/a={adur:.1f}dtk)")
    return True, "narasi berhasil dimux, mengirim ulang ke RN7..."


def _try_auto_narration(nid, status):
    """(2026-12-22) Kalau narasi SUDAH siap saat video masih lokal (jarang,
    tapi terjadi -- job-31 main, mp3 disiapkan lebih dulu lewat tts_api.py
    terpisah, SELESAI sebelum render dipicu), mux SEKARANG sebelum push
    pertama ke RN7 -- hindari round-trip pull besar dari RN7 kalau narasi
    baru dimux manual lewat /apply-narration nanti (insiden job-31: pull
    ulang 548MB dari RN7 gagal berkali-kali, adbd sempat wedge total, lihat
    RUNBOOK/memori sesi 2026-12-22).

    Dipanggil dari _run_render DAN _resume_from_run, tepat sebelum
    _push_to_rn7 (pola sama _apply_sfx -- fungsi dibagi persis demi itu).

    Fail-open PENUH (beda dari _apply_narration sendiri yg BUKAN fail-open
    kalau dipanggil manual) -- di titik OTOMATIS ini, narasi belum siap
    adalah kasus NORMAL (kebanyakan job), bukan error: video SFX-only tetap
    dipush apa adanya, /apply-narration manual tetap fallback SAMA PERSIS
    kalau mux otomatis ini dilewati/gagal."""
    jid = f"job-{nid}"
    try:
        if _narration_precheck(nid, status) is None:
            ok, msg = _apply_narration(nid, status)
            if ok:
                log(f"[{jid}] narasi langsung termux saat render (sudah siap duluan): {msg}")
            else:
                log(f"[{jid}] narasi ada tapi mux otomatis gagal (dilewati, fallback manual via /apply-narration tetap bisa): {msg}")
    except Exception as e:
        log(f"[{jid}] exception saat coba mux narasi otomatis (dilewati): {e!r}"[:500])


def _delete_rn7_file(path):
    """Hapus 1 file RN7 by path -- dipakai `_apply_narration` setelah mux+push
    sukses, biar versi pra-narasi tak menumpuk di RN7 tiap kali tombol "Mux
    Narasi" dipakai. Fail-open & TAK PERNAH raise (video baru SUDAH terkirim
    sukses saat ini dipanggil -- gagal bersih-bersih bukan alasan job jadi
    error)."""
    try:
        udid = prf.resolve_udid(RN7_CONTAINER, RN7_IP)
        if not udid:
            log(f"hapus RN7 versi lama dilewati (RN7 tak terjangkau): {path}")
            return
        rc, msg = prf.adb(RN7_CONTAINER, ["-s", udid, "shell", "rm", "-f", path], timeout=30)
        if rc == 0:
            log(f"RN7 versi lama dihapus: {path}")
        else:
            log(f"gagal hapus RN7 versi lama (bukan fatal): {path} ({msg})")
    except Exception as e:
        log(f"exception hapus RN7 versi lama (bukan fatal): {e!r}"[:300])


HF_ARCHIVE_LANE = "clawapp193"  # (2026-12-19, permintaan user "karena kestabilan")
HF_ARCHIVE_REPO = "clawapp/remotion-render-archive"
HF_ARCHIVE_TOKEN_FILE = os.path.expanduser("~/.config/huggingface/clawapp_full-access-key.txt")
HF_ARCHIVE_VENV_PY = os.path.expanduser("~/akses-vps/backup/.venv-hf/bin/python3")
HF_ARCHIVE_UPLOAD_SCRIPT = """
import sys
from huggingface_hub import HfApi
token_file, repo_id, local, relpath = sys.argv[1:5]
api = HfApi(token=open(token_file).read().strip())
api.create_repo(repo_id=repo_id, repo_type="dataset", private=True, exist_ok=True)
res = api.upload_file(path_or_fileobj=local, path_in_repo=relpath, repo_id=repo_id,
                       repo_type="dataset", commit_message=f"arsip render Remotion: {relpath}")
print(f"OK commit={getattr(res, 'oid', res)}")
"""


def _archive_to_hf(nid, status, local_path, local_size, dest_filename):
    """Arsip salinan hasil render lane clawapp193 ke dataset HF privat
    (permintaan user 2026-12-19, "karena kestabilan" -- akun GitHub kedua
    masih baru, backup independen dari RN7 kalau ada apa-apa). HANYA jalan
    utk lane clawapp193 (bukan primary -- lane lama sudah bertahun-tahun
    stabil, nol kebutuhan serupa). Fail-open MURNI (exception apa pun
    ditangkap+dilog ke status.json field 'hf_archive', job TETAP 'done'
    apa pun hasilnya) -- filosofi SAMA PERSIS _apply_sfx(). Dipanggil
    SEBELUM mp4 lokal dihapus _push_to_rn7, BUKAN pull ulang dari RN7.

    Venv Python TERPISAH (~/akses-vps/backup/.venv-hf/) dipakai krn
    huggingface_hub TAK diinstal di python3 sistem yg jalankan service ini
    -- pola SAMA PERSIS backup/rn7-vn-video-hf-backup.sh."""
    if status.get("lane") != HF_ARCHIVE_LANE:
        return
    jid = f"job-{nid}"
    if not os.path.isfile(HF_ARCHIVE_TOKEN_FILE) or not os.path.isfile(HF_ARCHIVE_VENV_PY):
        log(f"[{jid}] arsip HF dilewati (token/venv tak ada): {HF_ARCHIVE_TOKEN_FILE} / {HF_ARCHIVE_VENV_PY}")
        status["hf_archive"] = {"ok": False, "error": "token/venv HF tak ditemukan di hub"}
        return
    path_in_repo = f"{jid}/{dest_filename}"
    timeout = max(300, int(local_size / (256 * 1024)))  # asumsi throughput minimum sama spt adb push
    try:
        r = subprocess.run([HF_ARCHIVE_VENV_PY, "-c", HF_ARCHIVE_UPLOAD_SCRIPT,
                            HF_ARCHIVE_TOKEN_FILE, HF_ARCHIVE_REPO, local_path, path_in_repo],
                           capture_output=True, text=True, timeout=timeout)
        if r.returncode == 0:
            status["hf_archive"] = {"repo": HF_ARCHIVE_REPO, "path": path_in_repo, "ok": True}
            log(f"[{jid}] arsip HF OK: {HF_ARCHIVE_REPO}/{path_in_repo}")
        else:
            err = (r.stderr or r.stdout or "").strip()[:300]
            status["hf_archive"] = {"repo": HF_ARCHIVE_REPO, "path": path_in_repo, "ok": False, "error": err}
            log(f"[{jid}] arsip HF GAGAL (rc={r.returncode}, bukan fatal): {err}")
    except Exception as e:
        status["hf_archive"] = {"repo": HF_ARCHIVE_REPO, "path": path_in_repo, "ok": False, "error": repr(e)[:300]}
        log(f"[{jid}] arsip HF exception (bukan fatal): {e!r}"[:300])


def _push_to_rn7(nid, status):
    """Tahap 4 -- dipisah dari _run_render supaya bisa dipanggil ulang sendiri
    oleh /retry tanpa render ulang (mp4 lokal sudah ada)."""
    jid = f"job-{nid}"
    local_path = status.get("local_mp4_path") or _mp4_path(nid)
    local_size = status.get("local_size_bytes") or (os.path.getsize(local_path) if os.path.isfile(local_path) else 0)

    status.update(state="pushing_rn7", message="Mengirim video ke RN7 (adb push)...")
    _write_status(nid, status)

    udid = prf.resolve_udid(RN7_CONTAINER, RN7_IP)
    if not udid:
        status.update(state="paused_rn7_offline",
                       message="Render+unduh sukses, mp4 tersimpan lokal -- RN7 tak terjangkau adb. "
                               "Klik Retry setelah RN7 online.")
        _write_status(nid, status)
        log(f"[{jid}] RN7 offline, mp4 lokal ditahan: {local_path}")
        return

    # mkdir -p dulu -- `adb shell cat > path` TAK membuat parent dir yg hilang,
    # beda dari Seal/ root (selalu sudah ada, dibuat aplikasi lain).
    prf.adb(RN7_CONTAINER, ["-s", udid, "shell", "mkdir", "-p", RN7_TARGET.rstrip("/")], timeout=15)

    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    dest_filename = f"{jid}_repro-{ts}.mp4"
    dest = RN7_TARGET.rstrip("/") + "/" + dest_filename
    push_timeout = max(300, int(local_size / (256 * 1024)))  # asumsi throughput minimum ~256KB/s via WG

    rc, msg = prf.adb_push(RN7_CONTAINER, udid, local_path, dest, dry_run=False, timeout=push_timeout)
    if rc != 0:
        status.update(state="error", error_stage="pushing_rn7", message=f"adb push gagal (rc={rc}): {msg}")
        _write_status(nid, status)
        log(f"[{jid}] ERROR push: {msg}")
        return

    rc2, out2 = prf.adb(RN7_CONTAINER, ["-s", udid, "shell", "stat", "-c", "%s", dest], timeout=30)
    remote_size = int(out2.strip()) if out2.strip().isdigit() else None
    if remote_size != local_size:
        prf.adb(RN7_CONTAINER, ["-s", udid, "shell", "rm", "-f", dest], timeout=30)
        status.update(state="error", error_stage="pushing_rn7",
                       message=f"verifikasi gagal: remote {remote_size} byte != lokal {local_size} byte, "
                               f"file korup di RN7 sudah dihapus. Klik Retry.")
        _write_status(nid, status)
        log(f"[{jid}] ERROR verifikasi ukuran: remote={remote_size} lokal={local_size}")
        return

    _archive_to_hf(nid, status, local_path, local_size, dest_filename)

    try:
        os.remove(local_path)
    except OSError as e:
        log(f"[{jid}] gagal hapus mp4 lokal (bukan fatal): {e!r}")

    status.update(state="done", rn7_path=dest, local_mp4_path=None,
                  message=f"Selesai. {dest_filename} ({local_size // 1024 // 1024}MB) terkirim ke RN7 {RN7_TARGET}.")
    _write_status(nid, status)
    log(f"[{jid}] DONE -> {dest}")


def _retry(nid):
    jid = f"job-{nid}"
    status = _read_json(_status_path(nid))
    if status is None:
        return 404, {"ok": False, "error": "belum ada run utk job ini"}

    state = status.get("state")
    has_local_mp4 = bool(status.get("local_mp4_path")) and os.path.isfile(status.get("local_mp4_path") or "")

    if has_local_mp4:
        # paused_rn7_offline ATAU error di tahap pushing_rn7 -- ulang cuma Tahap
        # 4. Job ini SUDAH lepas lane (render selesai) -- diserialkan via
        # _hub_only_busy (operasi hub-saja), BUKAN lane.
        with _lock:
            if _hub_only_busy["job_id"] is not None:
                return 409, {"ok": False, "error": f"job-{_hub_only_busy['job_id']} sedang proses hub, tunggu selesai."}
            _hub_only_busy["job_id"] = nid

        def _retry_push():
            try:
                _push_to_rn7(nid, status)
            finally:
                with _lock:
                    _hub_only_busy["job_id"] = None
        t = threading.Thread(target=_retry_push, daemon=True)
        t.start()
        return 202, {"ok": True, "message": "Mengulang pengiriman ke RN7 (tanpa render ulang)."}

    can_resume_run = status.get("run_id") and (
        state == "interrupted"
        or (state == "error" and status.get("error_stage") == "downloading_artifact")
    )
    if can_resume_run:
        # service restart ATAU timeout transient saat unduh artifact (run GHA sudah
        # sukses) -- resume dari polling run (JANGAN dispatch baru, hemat CI run).
        # Resume masih perlu token akun YG SAMA dgn dispatch asli -> klaim ulang
        # lane yg sama (status['lane'], fallback 'primary' utk job lama sblm
        # fitur 2-lane ini ada).
        lane_pref = status.get("lane") or "primary"
        lane, lane_err = _claim_lane(nid, preferred=lane_pref)
        if lane_err:
            return 409, {"ok": False, "error": lane_err}

        def _resume():
            try:
                _resume_from_run(nid, status)
            finally:
                _release_lane(lane)
        t = threading.Thread(target=_resume, daemon=True)
        t.start()
        return 202, {"ok": True, "message": "Melanjutkan dari run GitHub Actions sebelumnya (tanpa render ulang)."}

    return 409, {"ok": False, "error": "Gagal sebelum file video siap -- tak ada yang bisa di-retry, submit render baru."}


def _resume_from_run(nid, status):
    jid = f"job-{nid}"
    # Job lama (sebelum fitur 2-lane ini) tak punya 'lane'/'gh_repo' di status
    # -- default 'primary' PERSIS cocok, krn itu satu-satunya lane yg ada saat
    # job itu dibuat.
    lane = status.get("lane") or "primary"
    repo = status.get("gh_repo") or (LANES.get(lane) or LANES["primary"])["repo"]
    status["lane"] = lane
    status["gh_repo"] = repo
    run_id = status["run_id"]
    run_url = status.get("run_url", f"https://github.com/{repo}/actions/runs/{run_id}")
    status.update(state="rendering", message=f"Melanjutkan pemantauan run {run_url}...")
    _write_status(nid, status)

    def fail(stage, message):
        status.update(state="error", error_stage=stage, message=message)
        _write_status(nid, status)
        log(f"[{jid}] ERROR @ {stage}: {message}")

    deadline = time.time() + RENDER_POLL_TIMEOUT_SEC
    info = None
    while time.time() < deadline:
        rc, out, err = _gh(["run", "view", str(run_id), "--repo", repo,
                             "--json", "status,conclusion"], timeout=30, lane=lane)
        if rc == 0:
            try:
                info = json.loads(out)
            except json.JSONDecodeError:
                info = None
        if info and info.get("status") == "completed":
            break
        time.sleep(RUN_POLL_INTERVAL_SEC)
    else:
        fail("rendering", f"timeout menunggu run {run_url} selesai.")
        return

    if not info or info.get("conclusion") != "success":
        fail("rendering", f"run {run_url} berakhir conclusion={info.get('conclusion') if info else '?'}")
        return

    status.update(state="downloading_artifact", message="Render selesai, mengunduh video...")
    _write_status(nid, status)
    rc5, out5, err5 = _gh(["api", f"repos/{repo}/actions/runs/{run_id}/artifacts"], timeout=30, lane=lane)
    try:
        arts = json.loads(out5).get("artifacts", []) if rc5 == 0 else []
    except json.JSONDecodeError:
        arts = []
    art = next((a for a in arts if a.get("name") == ARTIFACT_NAME), None)
    if not art:
        fail("downloading_artifact", f"artifact '{ARTIFACT_NAME}' tak ditemukan di run {run_id}")
        return
    dl_timeout = max(300, int(art.get("size_in_bytes", 0) / 1024 / 1024 * 3))
    rc6, out6, err6 = _gh(["run", "download", str(run_id), "--repo", repo,
                            "--name", ARTIFACT_NAME, "-D", _job_dir(nid)], timeout=dl_timeout, lane=lane)
    downloaded = os.path.join(_job_dir(nid), "repro.mp4")
    if rc6 != 0 or not os.path.isfile(downloaded) or os.path.getsize(downloaded) == 0:
        fail("downloading_artifact", f"gh run download gagal/kosong (rc={rc6}): {(err6 or out6).strip()[:500]}")
        return
    os.replace(downloaded, _mp4_path(nid))
    local_size = os.path.getsize(_mp4_path(nid))
    status["local_mp4_path"] = _mp4_path(nid)
    status["local_size_bytes"] = local_size
    _write_status(nid, status)
    _apply_sfx(nid, status)
    _try_auto_narration(nid, status)
    _push_to_rn7(nid, status)


def _validate_props(obj):
    missing = [k for k in REQUIRED_PROPS_FIELDS if k not in obj]
    if missing:
        return f"field wajib hilang di props JSON: {', '.join(missing)}"
    for k in ("fps", "width", "height", "total_frames"):
        if not isinstance(obj[k], (int, float)):
            return f"field '{k}' harus angka, dapat: {type(obj[k]).__name__}"
    for k in ("captions", "phases"):
        if not isinstance(obj[k], list):
            return f"field '{k}' harus list, dapat: {type(obj[k]).__name__}"
    return None


_BROLL_KINDS = ("video", "photo", "still")


def _validate_scenespec(obj, total_frames=None):
    """Scene-spec OPSIONAL (lihat src/explainer/SCENESPEC.md) -- dipanggil
    HANYA kalau user mengisi field itu. `scenes` wajib list (boleh kosong),
    tiap elemen wajib from_frame/duration_frames/template/params -- pola
    pesan error sama persis _validate_props (nama field konkret, bukan
    generik)."""
    if not isinstance(obj, dict):
        return "scenespec_json harus object JSON, bukan list/primitif"
    if "scenes" not in obj:
        return "field wajib hilang di scenespec JSON: scenes"
    if not isinstance(obj["scenes"], list):
        return f"field 'scenes' harus list, dapat: {type(obj['scenes']).__name__}"
    for i, s in enumerate(obj["scenes"]):
        if not isinstance(s, dict):
            return f"scenes[{i}] harus object, dapat: {type(s).__name__}"
        missing = [k for k in ("from_frame", "duration_frames", "template", "params") if k not in s]
        if missing:
            return f"scenes[{i}] field wajib hilang: {', '.join(missing)}"
        for k in ("from_frame", "duration_frames"):
            if not isinstance(s[k], (int, float)):
                return f"scenes[{i}].{k} harus angka, dapat: {type(s[k]).__name__}"
        if not isinstance(s["template"], str):
            return f"scenes[{i}].template harus string, dapat: {type(s['template']).__name__}"
        if not isinstance(s["params"], dict):
            return f"scenes[{i}].params harus object, dapat: {type(s['params']).__name__}"
    # (2026-12-19, permintaan user, insiden job-26) scenes WAJIB menutup PERSIS
    # 0..total_frames, nol gap/overlap -- sebelum gate ini, scenespec yg scene-nya
    # cuma menutup SEBAGIAN total_frames (mis. dibangun thd total_frames LAMA
    # sebelum narration_realign mengubahnya) lolos tanpa ditolak, baru ketahuan
    # SETELAH render selesai+dipush ke RN7 (caption/narasi vs visual scene jadi
    # tak sejalan, job-26 19/12). Dicek di sini, BUKAN cuma per-entri spt broll
    # di bawah, krn yg salah di job-26 itu TOTAL cakupannya, bukan 1 entri lepas
    # batas. Urutkan dulu by from_frame -- urutan array JSON tak dijamin
    # kronologis.
    if total_frames is not None and obj["scenes"]:
        ordered = sorted(obj["scenes"], key=lambda s: s["from_frame"])
        prev_end = 0
        for i, s in enumerate(ordered):
            start, dur = s["from_frame"], s["duration_frames"]
            if start != prev_end:
                return (f"scenes tak menutup rentang penuh tanpa gap/overlap: scene urutan "
                         f"ke-{i} (by from_frame) mulai di frame {start}, tapi scene sebelumnya "
                         f"berakhir di frame {prev_end} (selisih {start - prev_end} frame) -- "
                         "cek lagi posisi from_frame/duration_frames tiap scene.")
            prev_end = start + dur
        if prev_end != total_frames:
            return (f"total frame SELURUH scenes ({prev_end}) tak sama dengan total_frames "
                     f"video ({total_frames}) -- selisih {total_frames - prev_end} frame. "
                     "Scenespec harus menutup PERSIS 0..total_frames (kalau job ini baru "
                     "di-narration_realign, total_frames di sini WAJIB angka yg BARU, bukan "
                     "yg lama sebelum realign).")
    # chapters OPSIONAL (lihat src/explainer/SCENESPEC.md, ChapterBar) --
    # validasi longgar HANYA kalau field-nya memang diisi.
    if "chapters" in obj:
        if not isinstance(obj["chapters"], list):
            return f"field 'chapters' harus list, dapat: {type(obj['chapters']).__name__}"
        for i, c in enumerate(obj["chapters"]):
            if not isinstance(c, dict):
                return f"chapters[{i}] harus object, dapat: {type(c).__name__}"
            missing = [k for k in ("label", "from_frame") if k not in c]
            if missing:
                return f"chapters[{i}] field wajib hilang: {', '.join(missing)}"
            if not isinstance(c["from_frame"], (int, float)):
                return f"chapters[{i}].from_frame harus angka, dapat: {type(c['from_frame']).__name__}"
    # broll OPSIONAL (lihat src/explainer/SCENESPEC.md) -- divalidasi KETAT
    # (beda dari chapters/scenes yg cuma cek tipe) krn src URL mentah dari
    # resolver eksternal (viral-pipeline), bukan ditulis tangan spt scenes --
    # 1 entri rusak/kosong baru ketahuan ~35mnt masuk render GHA kalau tak
    # dicegat di sini (lihat SCENESPEC.md §B-roll).
    if "broll" in obj:
        if not isinstance(obj["broll"], list):
            return f"field 'broll' harus list, dapat: {type(obj['broll']).__name__}"
        for i, b in enumerate(obj["broll"]):
            if not isinstance(b, dict):
                return f"broll[{i}] harus object, dapat: {type(b).__name__}"
            missing = [k for k in ("from_frame", "duration_frames", "kind", "src") if k not in b]
            if missing:
                return f"broll[{i}] field wajib hilang: {', '.join(missing)}"
            for k in ("from_frame", "duration_frames"):
                if not isinstance(b[k], (int, float)) or b[k] < 0:
                    return f"broll[{i}].{k} harus angka >= 0, dapat: {b[k]!r}"
            if b["kind"] not in _BROLL_KINDS:
                return f"broll[{i}].kind harus salah satu dari {_BROLL_KINDS}, dapat: {b['kind']!r}"
            if not isinstance(b["src"], str) or not b["src"].startswith("https://"):
                return f"broll[{i}].src harus URL https://, dapat: {b['src']!r}"
            if b["kind"] == "still" and "freeze_at" in b and not isinstance(b["freeze_at"], (int, float)):
                return f"broll[{i}].freeze_at harus angka, dapat: {type(b['freeze_at']).__name__}"
            if total_frames is not None and b["from_frame"] + b["duration_frames"] > total_frames:
                return (f"broll[{i}] rentang frame ({b['from_frame']}+{b['duration_frames']}) "
                        f"melampaui total_frames ({total_frames})")
    return None


def _recover_interrupted():
    """Service restart di tengah run -> state aktif nyangkut selamanya (tak ada
    thread yg nulis update lagi). Tandai 'interrupted', TAPI run_id/local_mp4_path
    TETAP disimpan (beda dari manual_fetch_api.py) supaya /retry bisa resume
    cerdas, bukan cuma suruh submit ulang dari nol.

    `muxing_narration` DIKECUALIKAN dari pola 'interrupted' biasa -- `_retry()`
    punya `can_resume_run` yg akan panggil `_resume_from_run()` (unduh ULANG
    artifact GHA lama + push) kalau run_id tersimpan, yg artinya PUSH ULANG
    VIDEO SENYAP (pra-narasi) ketimpa ke RN7 tanpa sadar. Map ke state='error'
    + error_stage='muxing_narration' supaya dashboard nunjuk tombol 'Mux Narasi'
    (retry yg BENAR: ulang mux, bukan resume render)."""
    for sf in glob.glob(os.path.join(REPRO_DIR, "job-*", "remotion", "job-*.remotion-status.json")):
        st = _read_json(sf)
        if st and st.get("state") in ACTIVE_STATES:
            if st.get("state") == "muxing_narration":
                st["state"] = "error"
                st["error_stage"] = "muxing_narration"
                st["message"] = "Service restart di tengah mux narasi -- klik Mux Narasi lagi utk mengulang."
            else:
                st["state"] = "interrupted"
                st["message"] = "Service remotion-api restart di tengah run -- klik Retry utk melanjutkan."
            json.dump(st, open(sf, "w"), ensure_ascii=False, indent=2)
            log("recover: tandai", st["state"], "->", sf)


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth_ok(self):
        if not TOKEN:
            return False
        return self.headers.get("Authorization", "") == f"Bearer {TOKEN}"

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/remotion/health":
            self._send(200, {"ok": True}); return
        if path == "/api/remotion/lanes":
            # Nol auth (sejajar /health) -- cuma nama lane+repo+busy job_id,
            # dipakai dashboard isi picker lane TANPA hardcode nama lane di
            # HTML (lane baru/berubah di LANES otomatis muncul).
            with _lock:
                lanes = {name: {"repo": cfg["repo"], "busy_job": _lane_busy.get(name)}
                         for name, cfg in LANES.items()}
            self._send(200, {"ok": True, "lanes": lanes}); return
        if not self._auth_ok():
            self._send(401, {"ok": False, "error": "unauthorized"}); return
        m = re.match(r"^/api/remotion/jobs/([^/]+)/status$", path)
        if m:
            nid = norm_id(m.group(1))
            if not nid:
                self._send(400, {"ok": False, "error": "Job ID tak valid"}); return
            status = _read_json(_status_path(nid))
            if status is None:
                self._send(404, {"ok": False, "error": "belum ada run utk job ini"}); return
            self._send(200, {"ok": True, "status": status}); return
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if not self._auth_ok():
            self._send(401, {"ok": False, "error": "unauthorized"}); return
        path = self.path.split("?")[0]

        m = re.match(r"^/api/remotion/jobs/([^/]+)/retry$", path)
        if m:
            nid = norm_id(m.group(1))
            if not nid:
                self._send(400, {"ok": False, "error": "Job ID tak valid"}); return
            code, obj = _retry(nid)
            self._send(code, obj); return

        m = re.match(r"^/api/remotion/jobs/([^/]+)/apply-narration$", path)
        if m:
            nid = norm_id(m.group(1))
            if not nid:
                self._send(400, {"ok": False, "error": "Job ID tak valid"}); return
            status = _read_json(_status_path(nid))
            if status is None:
                self._send(404, {"ok": False, "error": "belum ada run utk job ini"}); return
            # Precheck SINKRON dulu (nol side-effect) -- 4xx langsung, status.json
            # job yg sehat (mis. "done") TAK ketimpa "error" krn mp3 ternyata
            # belum ada. Dicek lagi di dalam _apply_narration sbg defense-in-depth.
            precheck_err = _narration_precheck(nid, status)
            if precheck_err:
                self._send(400, {"ok": False, "error": precheck_err}); return
            with _lock:
                if _hub_only_busy["job_id"] is not None:
                    self._send(409, {"ok": False, "error": f"job-{_hub_only_busy['job_id']} sedang proses hub, tunggu selesai."}); return
                _hub_only_busy["job_id"] = nid

            # State ditulis SEBELUM thread mulai (bukan di dalam _apply_narration
            # stlh pull RN7 selesai) -- dulu poll dashboard pertama stlh klik
            # tombol masih lihat state "done" LAMA, renderStatus() JS anggap
            # "tak lagi jalan", timer poll berhenti, tombol balik muncul
            # seolah nol terjadi walau thread SUNGGUH jalan di background.
            status.update(state="muxing_narration", error_stage=None,
                           message="Menarik video dari RN7 (kalau perlu) & menyiapkan mux narasi...")
            _write_status(nid, status)

            def _run_narration():
                try:
                    old_rn7_path = status.get("rn7_path")  # versi pra-narasi, hapus kalau mux+push baru sukses
                    ok, msg = _apply_narration(nid, status)
                    if ok:
                        _push_to_rn7(nid, status)
                        new_rn7_path = status.get("rn7_path")
                        if status.get("state") == "done" and old_rn7_path and old_rn7_path != new_rn7_path:
                            _delete_rn7_file(old_rn7_path)
                    else:
                        status.update(state="error", error_stage="muxing_narration", message=msg)
                        _write_status(nid, status)
                        log(f"[job-{nid}] ERROR @ muxing_narration: {msg}")
                except Exception as e:
                    status.update(state="error", error_stage="muxing_narration",
                                  message=f"exception tak terduga: {e!r}"[:500])
                    _write_status(nid, status)
                    log(f"[job-{nid}] ERROR @ muxing_narration (exception): {e!r}"[:500])
                finally:
                    with _lock:
                        _hub_only_busy["job_id"] = None
            t = threading.Thread(target=_run_narration, daemon=True)
            t.start()
            self._send(202, {"ok": True, "message": "Memulai mux narasi (background)..."}); return

        m = re.match(r"^/api/remotion/jobs/([^/]+)/render$", path)
        if not m:
            self._send(404, {"ok": False, "error": "not found"}); return
        nid = norm_id(m.group(1))
        if not nid:
            self._send(400, {"ok": False, "error": "Job ID tak valid (alfanumerik/dash/underscore, maks 40 karakter)"}); return

        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b""
            data = json.loads(raw or b"{}")
        except Exception:
            self._send(400, {"ok": False, "error": "body request bukan JSON valid"}); return

        props_text = data.get("props_json")
        if not props_text or not isinstance(props_text, str):
            self._send(400, {"ok": False, "error": "field 'props_json' kosong/hilang"}); return

        try:
            props_obj = json.loads(props_text)
        except json.JSONDecodeError as e:
            self._send(400, {"ok": False, "error": f"props_json bukan JSON valid: {e}"}); return

        err = _validate_props(props_obj)
        if err:
            self._send(400, {"ok": False, "error": err}); return

        # scenespec_json OPSIONAL (lihat src/explainer/SCENESPEC.md) -- kalau
        # diisi, render pakai "ExplainerFromSpec" (karakter/storyboard) bukan
        # "ReproFromIR" (hijau polos). Kalau kosong/absen, jalur lama SAMA
        # PERSIS seperti sebelumnya, nol field baru dikirim ke GHA.
        scenespec_text = data.get("scenespec_json")
        scenespec_obj = None
        if scenespec_text:
            if not isinstance(scenespec_text, str):
                self._send(400, {"ok": False, "error": "field 'scenespec_json' harus string JSON"}); return
            try:
                scenespec_obj = json.loads(scenespec_text)
            except json.JSONDecodeError as e:
                self._send(400, {"ok": False, "error": f"scenespec_json bukan JSON valid: {e}"}); return
            err = _validate_scenespec(scenespec_obj, total_frames=props_obj.get("total_frames"))
            if err:
                self._send(400, {"ok": False, "error": err}); return

        # Cek durasi thd narasi SEBELUM render dispatch (bukan cuma nanti pas Mux
        # Narasi) -- kalau narasi SUDAH digenerate (job pasca-TTS/4b), tapi
        # scenespec/props yg disubmit sekarang masih tempo LAMA (mis. dari
        # handoff ZIP STALE yg dibangun SEBELUM narration_realign selesai),
        # render 20-40mnt GHA + SFX akan SIA-SIA krn bakal gagal mux nanti --
        # lihat insiden job-25 14/12 di project_remotion_studio_render_pipeline.md.
        # Kalau narasi BELUM ada (render pertama-kali, tempo kasar sblm TTS),
        # cek ini otomatis skip -- itu alur NORMAL, bukan error.
        narration_path = _narration_path(nid)
        if os.path.isfile(narration_path):
            fps_submit = props_obj.get("fps") or 30
            expected_video_sec = (props_obj.get("total_frames") or 0) / fps_submit
            adur = _narration_duration_sec(narration_path)
            if adur is not None and expected_video_sec and abs(expected_video_sec - adur) > 0.5:
                hint = _narration_mismatch_hint(nid)
                self._send(409, {"ok": False, "error": (
                    f"narasi SUDAH ada ({adur:.1f}dtk) tapi scenespec/props ini bakal "
                    f"render video {expected_video_sec:.1f}dtk (selisih "
                    f"{abs(expected_video_sec - adur):.1f}dtk >0.5dtk) -- render akan SIA-SIA, "
                    f"bakal gagal lagi di Mux Narasi nanti. {hint}")}); return

        compact = json.dumps(props_obj, separators=(",", ":"), ensure_ascii=False)
        encoded_b64 = base64.b64encode(gzip.compress(compact.encode("utf-8"))).decode("ascii")
        scenespec_b64 = None
        if scenespec_obj is not None:
            scenespec_compact = json.dumps(scenespec_obj, separators=(",", ":"), ensure_ascii=False)
            scenespec_b64 = base64.b64encode(gzip.compress(scenespec_compact.encode("utf-8"))).decode("ascii")
        # Cek budget GABUNGAN (props + scenespec) -- limit workflow_dispatch
        # GitHub ~65535 KARAKTER TOTAL utk SEMUA input sekaligus, bukan per-field.
        total_chars = len(encoded_b64) + len(scenespec_b64 or "")
        if total_chars > ENCODED_PAYLOAD_LIMIT:
            self._send(413, {"ok": False, "error":
                       f"props+scenespec terkompresi {total_chars} karakter (props={len(encoded_b64)}, "
                       f"scenespec={len(scenespec_b64 or '')}), limit aman {ENCODED_PAYLOAD_LIMIT} "
                       f"(batas workflow_dispatch GitHub ~65535 total). Kurangi jumlah caption/scene/potong durasi."})
            return

        requested_lane = data.get("lane")
        if requested_lane is not None and not isinstance(requested_lane, str):
            self._send(400, {"ok": False, "error": "field 'lane' harus string"}); return
        lane, lane_err = _claim_lane(nid, preferred=requested_lane or None)
        if lane_err:
            self._send(409, {"ok": False, "error": lane_err}); return

        avail = _disk_avail_mb()
        if avail < DISK_FLOOR_MB:
            _release_lane(lane)
            self._send(507, {"ok": False, "error": f"disk hub tersisa {avail}MB, di bawah floor {DISK_FLOOR_MB}MB"}); return

        os.makedirs(_job_dir(nid), exist_ok=True)
        with open(_props_path(nid), "w") as f:
            f.write(props_text)
        if scenespec_text:
            with open(_scenespec_path(nid), "w") as f:
                f.write(scenespec_text)

        props_meta = {k: props_obj.get(k) for k in ("fps", "width", "height", "total_frames")}
        props_meta["n_captions"] = len(props_obj.get("captions") or [])
        props_meta["n_phases"] = len(props_obj.get("phases") or [])
        if scenespec_obj is not None:
            props_meta["n_scenes"] = len(scenespec_obj.get("scenes") or [])
            props_meta["composition"] = "ExplainerFromSpec"
        else:
            props_meta["composition"] = "ReproFromIR"

        status = {"job_id": f"job-{nid}", "state": "dispatching", "error_stage": None,
                   "message": "Memulai...", "started_utc": _now(), "props_meta": props_meta,
                   "encoded_payload_chars": total_chars, "run_id": None, "run_url": None,
                   "local_mp4_path": None, "local_size_bytes": None, "rn7_path": None,
                   "lane": lane, "gh_repo": LANES[lane]["repo"]}
        _write_status(nid, status)

        t = threading.Thread(target=_run_render, args=(nid, lane, compact, encoded_b64, props_meta, scenespec_b64), daemon=True)
        t.start()
        self._send(202, {"ok": True, "status_url": f"/api/remotion/jobs/{nid}/status", "lane": lane})

    def log_message(self, fmt, *args):
        pass  # pakai log() sendiri, jangan dobel access-log bawaan


def main():
    if not TOKEN:
        sys.exit(f"DASHBOARD_TOKEN tak ketemu di {TOKEN_FILE} -- buat file berisi baris 'DASHBOARD_TOKEN=<acak>' (mode 600)")
    _recover_interrupted()
    srv = ThreadingHTTPServer((BIND, PORT), Handler)
    log(f"listen {BIND}:{PORT}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
