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
di container, bukan host), POST trigger threading.Thread background + _busy
lock (1 render sekaligus), status ditulis file JSON di-poll via GET,
_recover_interrupted() saat startup.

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
GH_REPO = "warungbudina-digital/remotion-gha-test"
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
RENDER_POLL_TIMEOUT_SEC = 170 * 60    # > timeout-minutes workflow (150) + buffer antre

REQUIRED_PROPS_FIELDS = ("fps", "width", "height", "total_frames", "captions", "phases")

BIND = os.getenv("REMOTION_API_BIND", "172.19.0.1")
PORT = int(os.getenv("REMOTION_API_PORT", "8100"))
TOKEN_FILE = os.path.expanduser("~/.config/viral-dashboard/credentials.env")  # SAMA token, jgn bikin key baru

ACTIVE_STATES = {"dispatching", "rendering", "downloading_artifact", "muxing_audio", "pushing_rn7"}

SFX_CACHE_N = 2  # kandidat per kategori yg dipertahankan di cache utk auto-mux (just-in-time)

_lock = threading.Lock()
_busy = {"job_id": None}
JOB_ID_RE = re.compile(r"^(?:job-)?([A-Za-z0-9_-]{1,40})$")


def log(*a):
    print("[remotion_api]", *a, file=sys.stderr, flush=True)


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
    return os.path.join(REPRO_DIR, f"job-{nid}", "remotion")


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


def _gh(args, timeout=30):
    """TAK PERNAH raise -- pola sh_safe()/adb() di orchestrator.py/push_raw_footage.py,
    stderr/stdout gabung demi pesan error asli apa pun bentuknya."""
    try:
        r = subprocess.run([GH_BIN] + args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 1, "", f"timeout {timeout}s"
    except Exception as e:
        return 1, "", repr(e)[:300]


def _run_render(nid, props_text, encoded_b64, props_meta, scenespec_b64=None):
    jid = f"job-{nid}"
    status = _read_json(_status_path(nid)) or {}
    nonce = uuid.uuid4().hex[:8]

    def fail(stage, message):
        status.update(state="error", error_stage=stage, message=message)
        _write_status(nid, status)
        log(f"[{jid}] ERROR @ {stage}: {message}")

    try:
        # ---- Tahap 1: dispatching ----
        status.update(state="dispatching", error_stage=None,
                       message="Mengirim ke GitHub Actions...", nonce=nonce)
        _write_status(nid, status)

        dispatch_before = time.time()
        gh_args = ["workflow", "run", WORKFLOW_FILE,
                   "--repo", GH_REPO, "--ref", GH_REF,
                   "-f", f"job_id={jid}", "-f", f"nonce={nonce}",
                   "-f", f"props_gz_b64={encoded_b64}"]
        if scenespec_b64:
            # Scene-spec OPSIONAL (lihat src/explainer/SCENESPEC.md) -- kalau
            # kosong, render-repro.yml fallback ke ReproFromIR spt biasa.
            gh_args += ["-f", f"scenespec_gz_b64={scenespec_b64}"]
        rc, out, err = _gh(gh_args, timeout=30)
        if rc != 0:
            fail("dispatching", f"gh workflow run gagal (rc={rc}): {(err or out).strip()[:500]}")
            return

        run_id = None
        deadline = dispatch_before + DISPATCH_FIND_TIMEOUT_SEC
        while time.time() < deadline and run_id is None:
            rc2, out2, err2 = _gh(["run", "list", "--repo", GH_REPO,
                                    "--workflow", WORKFLOW_FILE, "-e", "workflow_dispatch",
                                    "--json", "databaseId,status,conclusion,createdAt,displayTitle",
                                    "--limit", "10"], timeout=30)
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
                 f"cek manual https://github.com/{GH_REPO}/actions")
            return

        run_url = f"https://github.com/{GH_REPO}/actions/runs/{run_id}"
        log(f"[{jid}] run ditemukan: {run_url}")

        # ---- Tahap 2: rendering ----
        status.update(state="rendering", run_id=run_id, run_url=run_url,
                       message=f"Render berjalan di GitHub Actions ({run_url})...")
        _write_status(nid, status)

        t0 = time.time()
        deadline2 = t0 + RENDER_POLL_TIMEOUT_SEC
        info = None
        while time.time() < deadline2:
            rc3, out3, err3 = _gh(["run", "view", str(run_id), "--repo", GH_REPO,
                                    "--json", "status,conclusion"], timeout=30)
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
            rc4, out4, err4 = _gh(["run", "view", str(run_id), "--repo", GH_REPO, "--log-failed"], timeout=60)
            tail = (out4 or err4 or "").strip()[-3000:]
            fail("rendering", f"render GHA gagal (conclusion={info.get('conclusion') if info else '?'}): {tail}")
            return

        # ---- Tahap 3: downloading_artifact ----
        status.update(state="downloading_artifact", message="Render selesai, mengunduh video...")
        _write_status(nid, status)

        rc5, out5, err5 = _gh(["api", f"repos/{GH_REPO}/actions/runs/{run_id}/artifacts"], timeout=30)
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
        rc6, out6, err6 = _gh(["run", "download", str(run_id), "--repo", GH_REPO,
                                "--name", ARTIFACT_NAME, "-D", _job_dir(nid)], timeout=dl_timeout)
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
        _push_to_rn7(nid, status)

    except Exception as e:
        fail("unknown", f"exception tak terduga: {e!r}"[:500])
    finally:
        with _lock:
            _busy["job_id"] = None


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

    with _lock:
        if _busy["job_id"] is not None:
            return 409, {"ok": False, "error": f"job-{_busy['job_id']} sedang render, tunggu selesai."}
        _busy["job_id"] = nid

    if has_local_mp4:
        # paused_rn7_offline ATAU error di tahap pushing_rn7 -- ulang cuma Tahap 4.
        def _retry_push():
            try:
                _push_to_rn7(nid, status)
            finally:
                with _lock:
                    _busy["job_id"] = None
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
        def _resume():
            try:
                _resume_from_run(nid, status)
            finally:
                with _lock:
                    _busy["job_id"] = None
        t = threading.Thread(target=_resume, daemon=True)
        t.start()
        return 202, {"ok": True, "message": "Melanjutkan dari run GitHub Actions sebelumnya (tanpa render ulang)."}

    with _lock:
        _busy["job_id"] = None
    return 409, {"ok": False, "error": "Gagal sebelum file video siap -- tak ada yang bisa di-retry, submit render baru."}


def _resume_from_run(nid, status):
    jid = f"job-{nid}"
    run_id = status["run_id"]
    run_url = status.get("run_url", f"https://github.com/{GH_REPO}/actions/runs/{run_id}")
    status.update(state="rendering", message=f"Melanjutkan pemantauan run {run_url}...")
    _write_status(nid, status)

    def fail(stage, message):
        status.update(state="error", error_stage=stage, message=message)
        _write_status(nid, status)
        log(f"[{jid}] ERROR @ {stage}: {message}")

    deadline = time.time() + RENDER_POLL_TIMEOUT_SEC
    info = None
    while time.time() < deadline:
        rc, out, err = _gh(["run", "view", str(run_id), "--repo", GH_REPO,
                             "--json", "status,conclusion"], timeout=30)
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
    rc5, out5, err5 = _gh(["api", f"repos/{GH_REPO}/actions/runs/{run_id}/artifacts"], timeout=30)
    try:
        arts = json.loads(out5).get("artifacts", []) if rc5 == 0 else []
    except json.JSONDecodeError:
        arts = []
    art = next((a for a in arts if a.get("name") == ARTIFACT_NAME), None)
    if not art:
        fail("downloading_artifact", f"artifact '{ARTIFACT_NAME}' tak ditemukan di run {run_id}")
        return
    dl_timeout = max(300, int(art.get("size_in_bytes", 0) / 1024 / 1024 * 3))
    rc6, out6, err6 = _gh(["run", "download", str(run_id), "--repo", GH_REPO,
                            "--name", ARTIFACT_NAME, "-D", _job_dir(nid)], timeout=dl_timeout)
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
    cerdas, bukan cuma suruh submit ulang dari nol."""
    for sf in glob.glob(os.path.join(REPRO_DIR, "job-*", "remotion", "job-*.remotion-status.json")):
        st = _read_json(sf)
        if st and st.get("state") in ACTIVE_STATES:
            st["state"] = "interrupted"
            st["message"] = "Service remotion-api restart di tengah run -- klik Retry utk melanjutkan."
            json.dump(st, open(sf, "w"), ensure_ascii=False, indent=2)
            log("recover: tandai interrupted ->", sf)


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

        with _lock:
            if _busy["job_id"] is not None:
                self._send(409, {"ok": False, "error": f"job-{_busy['job_id']} sedang render, tunggu selesai."}); return
            _busy["job_id"] = nid

        avail = _disk_avail_mb()
        if avail < DISK_FLOOR_MB:
            with _lock:
                _busy["job_id"] = None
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
                   "local_mp4_path": None, "local_size_bytes": None, "rn7_path": None}
        _write_status(nid, status)

        t = threading.Thread(target=_run_render, args=(nid, compact, encoded_b64, props_meta, scenespec_b64), daemon=True)
        t.start()
        self._send(202, {"ok": True, "status_url": f"/api/remotion/jobs/{nid}/status"})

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
