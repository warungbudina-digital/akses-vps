#!/usr/bin/env python3
"""narration_realign.py -- "langkah 4b" (permintaan user 2026-12-13).

Setiap job TTS kelar (tts_api.py), narasi final (mp3) punya TEMPO BICARA yg
beda dari video sumber -- caption pertama job-<id>.remotion-props.json
(ditulis build_remotion_props() di orchestrator.py, SEBELUM narasi ada sama
sekali, timing dari scene-cut video sumber) jadi TAK match lagi. Skrip ini
re-ASR audio narasi FINAL itu sendiri (bukan video sumber) utk dapat caption
+ total_frames yg BENAR match tempo bicara narasi SEBENARNYA -- menggantikan
proses manual ad-hoc yg dipakai job-20/21/22/23 (12/12-13/12).

Dipicu BEST-EFFORT dari tts_api.py (_run_generate(), setelah _push_to_rn7()
sukses) -- kegagalan di sini TAK PERNAH menggagalkan job TTS itu sendiri.
Juga jalan manual dari CLI utk retry (mis. .50 waktu itu offline):
    python3 narration_realign.py job-20
    python3 narration_realign.py 20

Yang DIOTOMATISKAN di sini (mekanis, NOL judgment konten/kreatif):
  - wrap mp3 narasi -> video bisu (ffmpeg; analyzer .50 minta input video).
  - push ke .50, panggil /analyze (run_asr SAJA -- run_semantic dimatikan,
    video bisu nol isi visual, CLIP sia-sia dipanggil).
  - caption + total_frames dibangun ulang dari ASR BARU (timing match tempo
    bicara narasi sebenarnya, BUKAN tempo video sumber lama).
  - teks caption per segmen DIKOREKSI thd tts/job-<id>.narration.txt (teks
    PERSIS yg dikirim ke TTS -- lihat tts_api.py _text_path()) via pemetaan
    posisi kata proporsional; ASR cuma dipakai utk TIMING, BUKAN sumber teks
    akhir. Ini yg menghilangkan SELURUH KELAS bug mis-transkripsi ASR
    (contoh nyata job-20: "entropik"->Anthropic, "EI"->AI, "usus berstandar"
    -> khusus berstandar, dkk, 20/82 baris) -- dulu ditambal regex per-job
    SETELAH ketahuan manual, sekarang nol kemungkinan muncul dari awal.
  - phases[]/broll.json (kalau sudah ada) di-RESCALE PROPORSIONAL dari
    total_frames LAMA (video sumber) ke total_frames BARU (narasi) -- cuma
    geser POSISI frame entry yg SUDAH ada, urutan topik diasumsikan sama.

Yang SENGAJA TETAP MANUAL di sini (butuh judgment isi, nol auto-generate):
  - query/isi b-roll per fase (rescale CUMA posisi, TAK PERNAH bikin/ganti
    query baru -- insiden job-3 4/12, query 100% auto-generik 62% fase
    dapat 1 keyword sama, lihat broll_resolve.py n_reviewed guard & memory
    project_viral_analyzer.md). Kalau tempo bicara berubah JAUH dari video
    sumber, query hasil rescale bisa kurang pas -- review manual tetap
    direkomendasikan, BUKAN dipercaya buta.
  - phase boundary semantik (dulu, sblm skrip ini ada, dikerjakan manual
    baca isi transkrip tiap job -- job-20/21/22/23). Rescale linear di sini
    HANYA pendekatan mekanis (pertahankan urutan+proporsi lama), BUKAN
    re-judgment isi -- kalau mau phase boundary akurat isi, itu tetap kerja
    terpisah (lihat histori 1-off job-20..23 kalau perlu contoh).
  - job-<id>.scenespec.json (hasil "Claude lain"): kalau SUDAH ada saat
    skrip ini jalan, file itu PASTI mengacu ke total_frames LAMA (basi
    setelah rescale) -- TAK disentuh/direscale (struktur scenes/chapters/
    broll di dalamnya cukup beda dari broll.json biasa, bukan domain skrip
    ini), cuma DIPINDAHKAN ke backup supaya ZIP handoff baru benar2 minta
    Claude lain membangun ulang thd timing BARU, bukan "lanjutkan" dari
    frame yg sudah tak valid.

File lama (remotion-props.json/broll.json/scenespec.json kalau ada) SELALU
di-backup (rename bertimestamp, TAK PERNAH ditimpa diam-diam) sebelum
ditulis ulang -- job bisa lewat TTS regenerasi >1x (job-20 nyata: 3x), nol
alasan menghilangkan jejak versi sebelumnya.

.50 (Cloud Shell) ON-DEMAND, WAJIB diaktifkan manual oleh user (lihat
run-drain.sh) -- kalau tak terjangkau, skrip ini TULIS status "paused" +
keluar BERSIH (exit 0, bukan error), sama pola run-drain.sh/tts_api.py
paused_rn7_offline. Jalankan ulang manual setelah .50 aktif.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ir_to_remotion import build_captions, to_frame, FPS  # reuse -- jangan duplikasi logika caption

REPRO_DIR = os.path.expanduser("~/viral-pipeline/reproductions")
HANDOFF_SCRIPT = os.path.expanduser("~/akses-vps/viral-pipeline/package_remotion_handoff.py")
GFOOTAGE_TEMPLATE_ROOT = "gfootage:raw-template/"
TELEGRAM_SCRIPT = os.path.expanduser("~/akses-vps/backup/send-telegram.sh")  # duplikasi sengaja, sama pola orchestrator.py notify()

SSH_KEY = os.path.expanduser("~/.ssh/akses-vps-cloudshell-admin")
C50_HOST = "warungbudina@10.66.66.50"
C50_INPUT_REL = "tool-analisa-video/data/input"  # relatif $HOME di .50 (scp dest)
ANALYZER = "http://127.0.0.1:9021"
# IdentitiesOnly+UserKnownHostsFile=/dev/null WAJIB (Cloud Shell ephemeral ganti
# host-key tiap wake -- pola identik run-drain.sh/bring-up-analyzer.sh, lihat
# memory feedback_cloudshell_ssh_admin_key.md).
SSH_OPTS = ["-i", SSH_KEY, "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=10"]

WORD_COUNT_TOLERANCE = 0.15  # >15% beda jumlah kata ASR vs ground-truth -> jangan koreksi teks


def log(*a):
    print("[narration_realign]", *a, flush=True)


def notify(msg):
    """✅2026-12-23 (insiden job-35): dulu kegagalan di sini (mis. "ASR narasi
    balik 0 subtitle_segments") cuma nulis status JSON yg nol orang cek --
    ZIP handoff basi (sekarang ditandai DRAFT oleh package_remotion_handoff.py)
    bisa diam2 nyangkut tanpa siapa pun sadar sampai ketahuan lewat 409 render
    jauh di kemudian hari. Best-effort PENUH sama pola orchestrator.py --
    gagal kirim Telegram TAK PERNAH boleh menggagalkan alur realign sendiri."""
    try:
        r = subprocess.run([TELEGRAM_SCRIPT, msg], capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            log("  (notify Telegram gagal, rc=%s):" % r.returncode, (r.stderr or r.stdout or "").strip()[:150])
    except Exception as e:
        log("  (notify Telegram gagal, exception):", repr(e)[:150])


def _job_dir(nid):
    # ✅2026-12-21: sama persis fix remotion_api.py/tts_api.py -- nid "<id>-short"
    # nest ke folder job UTAMA (reproductions/job-<id>/), BUKAN top-level
    # terpisah job-<id>-short/. File di dalamnya (status/mp4/zip) TETAP pakai
    # nid PENUH (job-<id>-short.xxx) lewat fungsi path lain di bawah -- cuma
    # folder induknya yg digeneralisasi di sini.
    base = nid[:-len("-short")] if nid.endswith("-short") else nid
    return os.path.join(REPRO_DIR, f"job-{base}")


def _status_path(nid):
    return os.path.join(_job_dir(nid), "tts", f"job-{nid}.narration-realign-status.json")


def _write_status(nid, status):
    path = _status_path(nid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    status["updated_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp = path + f".tmp{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(status, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _backup(path):
    """Rename bertimestamp (BUKAN timpa/hapus) -- aman dipanggil berkali-kali,
    tiap regenerasi TTS job ini dapat nama backup unik sendiri."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bak = f"{path}.pre-narration-{ts}.bak"
    os.rename(path, bak)
    return bak


def c50_reachable():
    try:
        r = subprocess.run(["ssh"] + SSH_OPTS + [C50_HOST, f"curl -sf -m8 {ANALYZER}/healthz"],
                            capture_output=True, text=True, timeout=20)
        return r.returncode == 0 and '"ok":true' in r.stdout
    except Exception:
        return False


def wrap_mp3_to_video(mp3_path, out_mp4):
    """Analyzer .50 minta input VIDEO -- bungkus mp3 narasi jadi video bisu
    (1 frame hitam statis, 5fps, cukup murah) persis resep yg diuji nyata
    job-20/21/22/23 (12-13/12)."""
    r = subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x180:r=5", "-i", mp3_path,
         "-c:v", "libx264", "-tune", "stillimage", "-c:a", "aac", "-b:a", "128k",
         "-shortest", out_mp4],
        capture_output=True, text=True, timeout=180)
    return r.returncode == 0, (r.stderr or "")[-400:]


def push_and_analyze(nid, local_mp4):
    """scp video bisu -> .50, panggil /analyze (ASR saja) via ssh+curl -- pola
    SAMA PERSIS orchestrator.py stream_to_c50()+analyze(), beda cuma transport
    (scp, bukan pipe cat, krn skrip ini jalan lepas dari ControlMaster socket
    orchestrator.py)."""
    import shlex
    remote_name = f"job-{nid}-narration-for-asr.mp4"
    remote_path = f"{C50_INPUT_REL}/{remote_name}"
    # link WG -> Cloud Shell .50 teramati cuma ~190KB/s efektif (16/12, job-30);
    # 120s tetap sering timeout tepat setelah transfer selesai (hang penutupan SFTP)
    push_timeout = max(180, int(os.path.getsize(local_mp4) / (150 * 1024)) + 60)
    r = subprocess.run(["scp"] + SSH_OPTS + [local_mp4, f"{C50_HOST}:{remote_path}"],
                        capture_output=True, text=True, timeout=push_timeout)
    if r.returncode != 0:
        return None, f"scp ke .50 gagal: {(r.stderr or '').strip()[-300:]}"
    body = json.dumps({"video_path": f"/data/input/{remote_name}", "run_asr": True,
                        "run_semantic": False, "language": "id"})
    # ASR_MODEL=small di .50 (Cloud Shell, 4 vCPU berbagi) bisa jauh lebih lambat
    # drpd realtime utk narasi panjang (job-30: 30,8mnt) -- timeout 300s tetap/300s
    # curl cuma cukup utk klip pendek (job-20/21/22/23, semua <10mnt). Skalakan thd
    # durasi audio (ffprobe) alih-alih angka tetap.
    dur_probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", local_mp4],
        capture_output=True, text=True, timeout=20)
    try:
        audio_dur = float((dur_probe.stdout or "0").strip())
    except ValueError:
        audio_dur = 0.0
    analyze_timeout = max(330, int(audio_dur * 3) + 120)
    cmd = (f"curl -sS -m {analyze_timeout - 20} -X POST {ANALYZER}/analyze -H 'Content-Type: application/json' "
           f"-d {shlex.quote(body)}")
    try:
        r = subprocess.run(["ssh"] + SSH_OPTS + [C50_HOST, cmd], capture_output=True, text=True,
                            timeout=analyze_timeout)
    finally:
        subprocess.run(["ssh"] + SSH_OPTS + [C50_HOST, f"rm -f {remote_path}"],
                        capture_output=True, text=True, timeout=20)  # best-effort cleanup, nol dampak kalau gagal
    if r.returncode != 0:
        return None, f"curl /analyze gagal (rc={r.returncode}): {(r.stderr or r.stdout or '').strip()[:300]}"
    try:
        data = json.loads(r.stdout)
    except Exception:
        return None, f"respons /analyze bukan JSON: {r.stdout[:300]}"
    if "analysis" not in data or data.get("status") not in ("ok", "deterministic_only"):
        return None, f"analisa gagal: {json.dumps(data)[:300]}"
    return data["analysis"], None


def correct_caption_text(segments, truth_text):
    """Ganti teks tiap segmen ASR dgn teks GROUND TRUTH (persis yg dikirim ke
    TTS), timing (start/end) TETAP dari ASR -- lihat docstring modul utk
    alasan (ASR Whisper nyata salah-transkripsi nama/istilah, ground truth
    SELALU benar krn itu teks yg SAMA PERSIS dibacakan). Pemetaan posisi kata
    PROPORSIONAL (bukan difflib edit-distance): job nyata yg sudah diuji
    (20/21/22/23) mayoritas selisihnya substitusi 1 kata jadi 1 kata, nol
    kalimat hilang/tambah -- proporsional cukup akurat & jauh lebih sederhana/
    robust drpd alignment penuh. Balikkan (segments_baru, berhasil_dikoreksi)."""
    truth_words = truth_text.split()
    asr_words = []
    seg_spans = []
    for seg in segments:
        words = (seg.get("text") or "").split()
        start = len(asr_words)
        asr_words.extend(words)
        seg_spans.append((start, len(asr_words)))

    n_asr, n_truth = len(asr_words), len(truth_words)
    if n_asr == 0 or n_truth == 0:
        return segments, False
    if abs(n_asr - n_truth) / max(n_asr, n_truth) > WORD_COUNT_TOLERANCE:
        log(f"  (correct_caption_text: beda jumlah kata ASR={n_asr} vs ground-truth={n_truth} "
            f">{int(WORD_COUNT_TOLERANCE*100)}% -- teks ASR mentah dipakai, PERLU REVIEW manual)")
        return segments, False

    out = []
    for (w0, w1), seg in zip(seg_spans, segments):
        t0 = round(w0 / n_asr * n_truth)
        t1 = round(w1 / n_asr * n_truth) if w1 > w0 else t0
        t1 = max(t1, t0 + 1)
        new_text = " ".join(truth_words[t0:t1]).strip()
        seg2 = dict(seg)
        if new_text:
            seg2["text"] = new_text
        out.append(seg2)
    return out, True


def rescale_entries(entries, ratio, total_frames_new):
    """Geser from_frame/duration_frames tiap entri (phases ATAU broll) scr
    PROPORSIONAL dari timeline lama ke timeline baru -- query/semantic/src/
    kind/dll TAK disentuh (lihat §"SENGAJA TETAP MANUAL" di docstring modul).
    Entri TERAKHIR dipaksa tutup pas di total_frames_new (bersihkan sisa
    rounding proporsional, hindari gap/overflow 1-2 frame)."""
    out = []
    for e in entries:
        f0 = e.get("from_frame", 0) or 0
        dur = e.get("duration_frames", 0) or 0
        nf0 = round(f0 * ratio)
        nf1 = max(nf0 + 1, round((f0 + dur) * ratio))
        e2 = dict(e)
        e2["from_frame"] = nf0
        e2["duration_frames"] = nf1 - nf0
        out.append(e2)
    if out:
        out[-1]["duration_frames"] = max(1, total_frames_new - out[-1]["from_frame"])
    return out


def _cleanup_stale_remote_zips(nid, jdir, remote):
    """(2026-12-19, permintaan user) Hapus ZIP handoff LAMA di Gdrive raw-template/
    stlh rebuild di sini -- rclone copy di atas ADDITIVE ONLY, jadi ZIP basi numpuk
    selamanya (dan ikut ke RN7 via rn7-template-sync.sh) kalau tak dibersihkan
    eksplisit. SENGAJA tak pakai `rclone sync` utk seluruh folder (itu akan ikut
    menghapus PROMPT-UNTUK-CLAUDE-LAIN.txt yg diupload terpisah manual, bukan dari
    jdir ini) -- cuma file job-<id>-remotion-handoff-*.zip yg disentuh. `nid` di sini
    BARE id (mis. "19", BUKAN "job-19" spt variabel `jid` di fungsi lain modul ini) --
    cocok dgn pola nama ZIP dari package_remotion_handoff.py. Sibling persis
    _cleanup_stale_remote_zips() di orchestrator.py (duplikasi sengaja, dua proses
    terpisah, lihat docstring modul ini)."""
    try:
        local_zips = [n for n in os.listdir(jdir)
                      if n.startswith(f"job-{nid}-remotion-handoff-") and n.endswith(".zip")]
        if len(local_zips) != 1:
            return
        keep = local_zips[0]
        r = subprocess.run(["rclone", "lsf", remote, "--include", f"job-{nid}-remotion-handoff-*.zip"],
                           capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            return
        # (2026-12-19) JANGAN percaya `--include` rclone sendirian -- diuji NYATA
        # ikut meloloskan entry folder (mis. "tts/") yg sama sekali tak match pola
        # ke stdout. Filter ULANG di Python: tolak apa pun yg bukan PERSIS pola
        # nama file ZIP job ini (prefix+suffix exact, bukan cuma "beda dari keep"),
        # dan tolak apa pun yg berakhir "/" (penanda direktori rclone lsf).
        prefix, suffix = f"job-{nid}-remotion-handoff-", ".zip"
        for name in r.stdout.splitlines():
            name = name.strip()
            if not name or name == keep or name.endswith("/"):
                continue
            if not (name.startswith(prefix) and name.endswith(suffix)):
                continue
            dr = subprocess.run(["rclone", "deletefile", remote + name],
                               capture_output=True, text=True, timeout=60)
            if dr.returncode == 0:
                log(f"  raw-template: ZIP basi dihapus -> {remote}{name}")
            else:
                log(f"  (raw-template: gagal hapus ZIP basi {name}): {(dr.stderr or dr.stdout or '').strip()[:150]}")
    except Exception as e:
        log(f"  (raw-template: cleanup ZIP lama gagal, dilewati): {e!r}"[:250])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("job_id", help="mis. 'job-20' atau '20'")
    a = ap.parse_args()
    nid = re.sub(r"^job-", "", a.job_id)
    jid = f"job-{nid}"
    jdir = _job_dir(nid)
    # dipakai cuma utk tujuan rclone raw-template/ di bawah -- lihat komentar di situ.
    repro_base_id = nid[:-len("-short")] if nid.endswith("-short") else nid

    mp3_path = os.path.join(jdir, "tts", f"{jid}-narration-gemini.mp3")
    truth_path = os.path.join(jdir, "tts", f"{jid}.narration.txt")
    props_path = os.path.join(jdir, f"{jid}.remotion-props.json")
    broll_path = os.path.join(jdir, f"{jid}.broll.json")
    scenespec_path = os.path.join(jdir, f"{jid}.scenespec.json")

    if not os.path.isfile(mp3_path):
        log(f"GAGAL: mp3 narasi tak ketemu: {mp3_path} (tts_api.py belum pernah generate utk job ini?)")
        return 2
    if not os.path.isfile(props_path):
        log(f"GAGAL: {props_path} tak ketemu (build_remotion_props() blm pernah jalan utk job ini?)")
        return 2

    status = {"job_id": jid, "state": "checking_c50",
              "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _write_status(nid, status)

    if not c50_reachable():
        status.update(state="paused_c50_offline",
                       message=f"Analyzer .50 tak terjangkau (Cloud Shell ON-DEMAND, aktifkan manual) -- "
                               f"jalankan ulang 'python3 narration_realign.py {jid}' setelah .50 aktif.")
        _write_status(nid, status)
        log(f"  {status['message']}")
        notify(f"⏸️ narration_realign {jid}: {status['message']} -- ZIP handoff tetap DRAFT sampai ini jalan.")
        return 0  # no-op BERSIH, bukan error -- caller (tts_api.py) tak boleh anggap job TTS gagal

    tmpdir = tempfile.mkdtemp(prefix=f"narration-realign-{jid}-")
    local_mp4 = os.path.join(tmpdir, f"{jid}-narration-for-asr.mp4")

    status.update(state="wrapping_video", message="Membungkus mp3 narasi jadi video bisu...")
    _write_status(nid, status)
    ok, err = wrap_mp3_to_video(mp3_path, local_mp4)
    if not ok:
        status.update(state="error", message=f"ffmpeg wrap gagal: {err}")
        _write_status(nid, status); log(f"  ERROR: {err}")
        notify(f"🔴 narration_realign {jid} GAGAL: ffmpeg wrap gagal -- ZIP handoff tetap DRAFT/basi. {err}"[:300])
        return 1

    status.update(state="asr_on_narration", message="Push ke .50 + /analyze (ASR ulang thd audio narasi final)...")
    _write_status(nid, status)
    analysis, err = push_and_analyze(nid, local_mp4)
    try:
        os.remove(local_mp4); os.rmdir(tmpdir)
    except OSError:
        pass
    if err:
        status.update(state="error", message=f"ASR narasi gagal: {err}")
        _write_status(nid, status); log(f"  ERROR: {err}")
        notify(f"🔴 narration_realign {jid} GAGAL: ASR narasi gagal -- ZIP handoff tetap DRAFT/basi. {err}"[:300])
        return 1

    subs = analysis.get("subtitle_segments") or []
    if not subs:
        status.update(state="error", message="ASR narasi balik 0 subtitle_segments -- cek log .50.")
        _write_status(nid, status); log("  ERROR: 0 subtitle_segments")
        notify(f"🔴 narration_realign {jid} GAGAL: ASR balik 0 subtitle_segments (cek log .50) -- "
               f"ZIP handoff tetap DRAFT/basi, timing tak tersinkron ke narasi. Coba ulang manual: "
               f"'python3 narration_realign.py {jid}'.")
        return 1

    corrected_text = False
    if os.path.isfile(truth_path):
        truth = open(truth_path, encoding="utf-8").read().strip()
        subs, corrected_text = correct_caption_text(subs, truth)
    else:
        log(f"  (ground-truth {truth_path} tak ada -- caption pakai teks ASR mentah, TAK dikoreksi)")

    captions = build_captions(subs, 5)
    asr_end_sec = max((s.get("end", 0) or 0) for s in subs)
    dur_probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", mp3_path],
        capture_output=True, text=True, timeout=20)
    try:
        mp3_dur_sec = float((dur_probe.stdout or "0").strip())
    except ValueError:
        mp3_dur_sec = 0.0
    # ✅2026-12-26 (insiden job-41): durasi mp3 (ffprobe) = ground truth, BUKAN
    # max(asr_end, mp3_dur) -- itu fix 23/12 (job-37: ASR end 41.0dtk < mp3
    # 41.664dtk, max() dipasang biar total_frames tak < durasi mp3 asli) TAPI
    # overshoot KE ARAH SEBALIKNYA jg nyata (job-41: ASR end 765.667dtk > mp3
    # 765.120dtk, whisper timestamp segmen terakhir overshoot ~0,5dtk lewat
    # akhir audio sungguhan) -- max() lolos di sini malah MELEBIHKAN
    # total_frames drpd mp3 asli, jadi berselisih >0,5dtk thd gate 409 &
    # _timing_mismatch(), ZIP nyangkut DRAFT selamanya walau narasi sudah ada.
    # mp3_dur_sec (ffprobe, akurat) SELALU menang kalau terbaca -- asr_end_sec
    # cuma fallback kalau ffprobe gagal total (mp3_dur_sec==0.0).
    duration_sec = mp3_dur_sec if mp3_dur_sec > 0 else asr_end_sec
    total_frames_new = max(1, to_frame(duration_sec))
    for c in captions:  # clamp jaga2 rounding ASR end > durasi audio
        if c["from_frame"] >= total_frames_new:
            c["from_frame"] = total_frames_new - 1
        if c["from_frame"] + c["duration_frames"] > total_frames_new:
            c["duration_frames"] = max(1, total_frames_new - c["from_frame"])

    old_props = json.load(open(props_path))
    total_frames_old = old_props.get("total_frames") or total_frames_new
    ratio = (total_frames_new / total_frames_old) if total_frames_old else 1.0

    new_phases = rescale_entries(old_props.get("phases") or [], ratio, total_frames_new)
    new_props = {
        "fps": old_props.get("fps", FPS),
        "width": old_props.get("width", 1080),
        "height": old_props.get("height", 1920),
        "total_frames": total_frames_new,
        "captions": captions,
        "phases": new_phases,
        "cuts": [p["from_frame"] for p in new_phases],
        "strong_hook_timestamps_sec": [],
    }

    status.update(state="rewriting_props", message="Menulis ulang remotion-props.json + broll.json...")
    _write_status(nid, status)

    props_bak = _backup(props_path)
    json.dump(new_props, open(props_path, "w"), ensure_ascii=False, indent=2)
    log(f"  remotion-props.json ditulis ulang (backup: {os.path.basename(props_bak)}), "
        f"total_frames {total_frames_old}->{total_frames_new}, {len(captions)} caption"
        f"{' (teks dikoreksi thd ground-truth)' if corrected_text else ' (teks ASR mentah, TAK dikoreksi)'}")

    broll_rescaled = False
    if os.path.isfile(broll_path):
        broll_doc = json.load(open(broll_path))
        is_dict = isinstance(broll_doc, dict)
        entries = broll_doc.get("broll", []) if is_dict else (broll_doc or [])
        if entries:
            new_entries = rescale_entries(entries, ratio, total_frames_new)
            broll_bak = _backup(broll_path)
            if is_dict:
                broll_doc["broll"] = new_entries
                json.dump(broll_doc, open(broll_path, "w"), ensure_ascii=False, indent=2)
            else:
                json.dump(new_entries, open(broll_path, "w"), ensure_ascii=False, indent=2)
            broll_rescaled = True
            log(f"  broll.json di-rescale proporsional ({len(new_entries)} entri, backup: "
                f"{os.path.basename(broll_bak)}) -- query/src TAK diubah, review manual tetap disarankan.")

    scenespec_stale = False
    if os.path.isfile(scenespec_path):
        scenespec_bak = _backup(scenespec_path)
        scenespec_stale = True
        log(f"  PERINGATAN: {jid}.scenespec.json SUDAH ADA dari timing LAMA (total_frames={total_frames_old}) "
            f"-- dipindah ke backup ({os.path.basename(scenespec_bak)}), BUKAN direscale (struktur scenes/"
            "chapters beda domain skrip ini). Minta Claude lain bangun ULANG scenespec thd timing BARU.")

    status.update(state="rebuilding_handoff", message="Membangun ulang ZIP handoff + sync raw-template...")
    _write_status(nid, status)
    r = subprocess.run(["python3", HANDOFF_SCRIPT, nid, "--dest", jdir], capture_output=True, text=True, timeout=180)
    zip_still_draft = True  # default aman kalau rebuild gagal -- jangan klaim final tanpa bukti
    rebuild_failed = r.returncode != 0
    if rebuild_failed:
        log(f"  (handoff rebuild gagal, dilewati): {(r.stderr or r.stdout or '').strip()[:250]}")
        notify(f"🔴 narration_realign {jid}: timing selesai disamakan TAPI rebuild ZIP handoff GAGAL -- "
               f"ZIP lama di RN7/Gdrive basi. {(r.stderr or r.stdout or '').strip()[:200]}")
    else:
        log(f"  handoff ZIP: {(r.stdout or '').strip().splitlines()[-1][:150] if r.stdout else '(ok)'}")
        # ✅2026-12-23: realign "{jid}" ini BISA selesai "done" tapi ZIP gabungan
        # TETAP DRAFT -- mis. short-nya baru beres di sini, main-nya belum
        # (atau sebaliknya), package_remotion_handoff.py mengecek KEDUANYA.
        # Jangan klaim "selesai/final" di notify kalau ini masih terjadi.
        zip_still_draft = "DRAFT:" in (r.stdout or "")

    # ✅2026-12-21: utk nid "<id>-short", jdir SUDAH folder job UTAMA (lihat fix
    # _job_dir() di atas) -- remote raw-template/ TUJUAN harus folder UTAMA yg
    # SAMA (push_reproduction_template() orchestrator.py sudah pakai nama ini),
    # BUKAN "job-<id>-short/" (itu bikin isi job-<id>/ ter-duplikat ke folder
    # Gdrive baru yg salah nama tiap kali narasi short di-realign).
    remote = f"{GFOOTAGE_TEMPLATE_ROOT}job-{repro_base_id}/"
    gdrive_push_ok = False
    try:
        rr = subprocess.run(["rclone", "copy", jdir, remote],
                            capture_output=True, text=True, timeout=180)
        if rr.returncode == 0:
            log(f"  raw-template -> {remote}")
            gdrive_push_ok = True
            # ✅2026-12-23: package_remotion_handoff.py kini SELALU menormalisasi
            # "<id>-short" ke id dasar (1 ZIP gabungan, lihat fix di sana) --
            # nama ZIP lokal di jdir jadi job-{repro_base_id}-..., bukan
            # job-{nid}-... lagi. Pakai repro_base_id di sini juga, else glob
            # di _cleanup_stale_remote_zips cocok nol file & ZIP basi menumpuk.
            _cleanup_stale_remote_zips(repro_base_id, jdir, remote)
        else:
            log(f"  (raw-template sync gagal): {(rr.stderr or rr.stdout or '').strip()[:200]}")
            notify(f"🔴 narration_realign {jid}: timing selesai disamakan TAPI push Gdrive GAGAL -- "
                   f"ZIP baru cuma ada di hub, raw-template/job-{repro_base_id}/ masih versi lama. "
                   f"{(rr.stderr or rr.stdout or '').strip()[:200]}")
    except Exception as e:
        log(f"  (raw-template sync exception, dilewati): {e!r}")
        notify(f"🔴 narration_realign {jid}: timing selesai disamakan TAPI push Gdrive GAGAL (exception) -- "
               f"ZIP baru cuma ada di hub. {e!r}"[:300])

    status.update(
        state="done",
        message=(f"Selesai: total_frames {total_frames_old}->{total_frames_new}, {len(captions)} caption"
                  f"{' (dikoreksi thd ground-truth)' if corrected_text else ' (teks ASR mentah)'}, "
                  f"broll {'di-rescale' if broll_rescaled else 'tak ada/dilewati'}"
                  + (", scenespec LAMA dipindah ke backup -- minta Claude lain bangun ulang" if scenespec_stale else ""))
    )
    _write_status(nid, status)
    log(f"  DONE: {status['message']}")
    if rebuild_failed or not gdrive_push_ok:
        pass  # sudah dinotify di atas -- jangan kirim 2 pesan utk 1 penyebab
    elif zip_still_draft:
        notify(f"⚠️ narration_realign {jid} selesai, TAPI ZIP handoff job-{repro_base_id} MASIH DRAFT -- "
               "sibling (main/short) satunya belum/gagal direalign. Jangan kirim ke Claude lain dulu.")
    else:
        notify(f"✅ narration_realign {jid} selesai, ZIP handoff job-{repro_base_id} FINAL -- Gdrive "
               f"raw-template/ sudah dapat yg baru, RN7 menyusul lewat cron (s.d. ~30mnt). "
               f"{status['message']}"[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
