#!/usr/bin/env python3
"""tts_api.py — backend inputsrt.html (pipeline.obc-crypto.com).

User tempel isi .srt (atau narasi teks biasa) -> POST /api/tts/preview
MEMBERSIHKAN teks SAJA (nol panggilan Gemini TTS, nol biaya) -> user
merevisi hasilnya bebas di textarea -> POST /api/tts/jobs/<id>/generate
mengirim TEKS YANG SUDAH DIREVISI itu -> servis ini: (1) pecah jadi
chunk per-KELOMPOK KALIMAT TETAP (bukan greedy character-packing --
lihat group_chunks(), alasan ada di situ), (2) tiap chunk di-cache via
hash(model+voice+teks) di ~/viral-pipeline/tts-cache/ PERSISTEN
lintas-job (edit kecil di satu kalimat cuma bayar ulang satu chunk,
bukan seluruh job -- dan kalimat yang PERSIS SAMA lintas job, mis.
intro/outro berulang, otomatis 0 biaya), (3) gabung via ffmpeg
concat, (4) verifikasi durasi via ffprobe (bukan cuma percaya HTTP 200),
(5) push ke RN7 /sdcard/Movies/voice-audio-recorder/job-<id>/ (folder
NYATA yang sudah ada, dipakai user simpan rekaman suara sendiri --
lihat memory project_elevenlabs_voice_clone_tts.md), reuse
push_raw_footage.resolve_udid/adb/adb_push, verifikasi ukuran byte.

Beda SENGAJA dari remotion_api.py: mp3 lokal TIDAK dihapus pasca-push
(video remotion dihapus krn besar, audio TTS kecil & user mau simpan
dua tempat sekaligus -- pola sama praktik manual job-3 sebelumnya).

Pola arsitektur SAMA PERSIS remotion_api.py/manual_fetch_api.py:
ThreadingHTTPServer, Bearer token dari
~/.config/viral-dashboard/credentials.env (SAMA token, jangan bikin
key baru), bind 172.19.0.1:<PORT> (gateway docker), POST trigger
threading.Thread background + _busy lock (1 job sekaligus), status
ditulis file JSON di-poll via GET, _recover_interrupted() saat startup.

Backend suara: Google Cloud Text-to-Speech + suara Gemini (BUKAN
ElevenLabs lagi, diganti 2026-12-10 -- lihat memory
project_pipeline_tts_api.md & project_gemini_tts_migration.md). Auth
via service-account JSON (~/.config/gcp-tts/service-account.json,
project GCP `gemini-tts-wbd1`) -- ditukar jadi access-token OAuth2
(JWT RS256 ditandatangani via `openssl` CLI, bukan lib pip, konsisten
dgn gaya stdlib-only modul ini) per job run, TAK PERNAH dikirim ke
frontend. ElevenLabs API key LAMA (~/.config/elevenlabs/) tak lagi
dipakai modul ini (biarkan di disk, tak dihapus -- riwayat job lama).

Env: TTS_API_PORT (default 8101), TTS_API_BIND (default 172.19.0.1).
"""
import base64
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import push_raw_footage as prf  # reuse resolve_udid/adb/adb_push -- jangan duplikasi

NARRATION_REALIGN_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "narration_realign.py")

REPRO_DIR = os.path.expanduser("~/viral-pipeline/reproductions")
CACHE_DIR = os.path.expanduser("~/viral-pipeline/tts-cache")  # PERSISTEN, lintas-job, bukan scratchpad
RN7_TARGET_BASE = "/sdcard/Movies/voice-audio-recorder"  # folder NYATA yg sudah ada (bukan Seal/)
RN7_CONTAINER = "tool-appium-appium-1"
RN7_IP = "10.66.66.6"

GCP_SA_FILE = os.path.expanduser("~/.config/gcp-tts/service-account.json")
GCP_PROJECT = "gemini-tts-wbd1"  # quota project (header x-goog-user-project), BUKAN jangihbot (pilihan eksplisit user)
GCP_OAUTH_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
ALLOWED_VOICES_GEMINI = ("Enceladus", "Leda", "Zephyr")  # 3 suara Gemini TTS -- Leda+Zephyr ditambah
# 13/12 (keputusan user, pilihan suara di inputsrt.html), SUDAH diverifikasi nyata (panggilan
# sungguhan + ffprobe) sebelum dirilis, konsisten pola verifikasi ALLOWED_MODELS di atas
DEFAULT_VOICE_GEMINI = "Enceladus"  # suara lama (keputusan user 10/12, ganti dari Achernar) -- tetap default
GCP_LANGUAGE_CODE = "id-ID"
# HANYA model yg SUDAH diverifikasi nyata (panggilan sungguhan + ffprobe) yg dimasukkan di sini --
# jangan tambah model lain tanpa tes ulang (voice/model Gemini TTS lain BELUM tentu kompatibel
# lewat endpoint Cloud TTS yg sama, lihat insiden aiplatform.endpoints.predict 10/12).
ALLOWED_MODELS_GEMINI = ("gemini-3.1-flash-tts-preview",)  # ganti dari gemini-2.5-flash-tts, keputusan user 10/12
DEFAULT_MODEL_GEMINI = "gemini-3.1-flash-tts-preview"  # WAJIB suffix "-preview" -- tanpa itu Cloud TTS 400 INVALID_ARGUMENT (diuji nyata)
# Instruksi gaya bicara (field `prompt` di SynthesisInput, TERPISAH dari `text`) --
# diuji nyata 10/12: teks IDENTIK durasi 6,43dtk (tanpa) vs 7,56dtk (dengan) -- diterima
# API & benar2 mengubah delivery, bukan diabaikan diam-diam. Bahasa Inggris utk instruksi
# gaya + teks Indonesia utk isi TERBUKTI jalan bareng (model paham lintas-bahasa).
STYLE_PROMPT = "Read aloud in a warm sweet, welcoming tone, professional."

# ── Provider ke-2: Voicebox (Kokoro TTS) jalan di GPU gratis Colab, dijangkau via
# tunnel WireGuard hub-only (peer "colab-voicebox" 10.66.66.8 -- lihat
# docs/12-wireguard-vpn.md & docs/20-voicebox-colab-audit.md). Hub INI SENDIRI pegang
# interface wg0, jadi reach peer langsung (bukan lewat socat forwarder punya .50).
# BEDA FUNDAMENTAL dari Gemini: sesi Colab EFEMERAL (nol selama notebook tak
# dijalankan user) -- gagal cepat+jelas kalau offline, jangan hang/retry diam-diam.
VOICEBOX_HOST = "10.66.66.8"
VOICEBOX_PORT = 17493
VOICEBOX_HOST_HEADER = "127.0.0.1:17493"  # backend validasi Host header, tolak literal 10.66.66.8
VOICEBOX_CONNECT_TIMEOUT = 8   # gagal CEPAT kalau sesi Colab mati -- jangan bikin user nunggu lama
VOICEBOX_POLL_TIMEOUT = 180    # generate+load-model dari cold bisa puluhan detik di GPU gratis
# Model_id SINTETIS (bukan nama model Google/Kokoro asli) -- penanda provider saja di
# tabel ALLOWED_MODELS gabungan, JANGAN dikirim harfiah ke API manapun.
ALLOWED_MODELS_VOICEBOX = ("voicebox-kokoro",)
DEFAULT_MODEL_VOICEBOX = "voicebox-kokoro"
# HANYA preset yg SUDAH diverifikasi nyata (panggilan sungguhan 20/12 dari .50 lewat
# jalur WG ini: /speak->SSE->download, WAV valid) -- pola sama persis ALLOWED_VOICES
# Gemini di atas, jangan tambah preset lain dari 54 preset Kokoro tanpa tes ulang.
ALLOWED_VOICES_VOICEBOX = ("af_heart",)
DEFAULT_VOICE_VOICEBOX = "af_heart"

ALLOWED_MODELS = ALLOWED_MODELS_GEMINI + ALLOWED_MODELS_VOICEBOX
DEFAULT_MODEL = DEFAULT_MODEL_GEMINI  # default keseluruhan tetap Gemini -- mundur-kompatibel


def _resolve_provider(model_id):
    return "voicebox" if model_id in ALLOWED_MODELS_VOICEBOX else "gemini"

MAX_TEXT_CHARS = 100_000       # sanity cap (bukan limit provider -- cegah salah-tempel/abuse)
GROUP_SIZE = 10                # kalimat/chunk -- lihat group_chunks()
HARD_CHAR_CAP = 3000           # jaring pengaman per chunk (kalimat ekstra panjang/tanpa titik)
DISK_FLOOR_MB = 300

BIND = os.getenv("TTS_API_BIND", "172.19.0.1")
PORT = int(os.getenv("TTS_API_PORT", "8101"))
TOKEN_FILE = os.path.expanduser("~/.config/viral-dashboard/credentials.env")  # SAMA token, jgn bikin baru

ACTIVE_STATES = {"validating", "generating_chunks", "concatenating", "verifying", "pushing_rn7"}

_lock = threading.Lock()
_busy = {"job_id": None}
# ✅2026-12-23 (insiden job-35, ASR .50 balik 0 subtitle_segments -- sebab
# pasti belum ketemu, tapi job-35-short.narration-realign TUMPANG TINDIH
# dgn window main yg gagal, lihat memory project_narration_timing_gate_incident):
# _run_narration_realign_bg() SENGAJA jalan di thread TERPISAH dari `_busy`
# (supaya job TTS BERIKUTNYA tak nunggu ASR .50 yg bisa makan menit) -- tapi
# itu jg bikin 2 subprocess narration_realign.py (mis. main+short job yg
# sama) BISA jalan BARENGAN, berebut .50 yg cuma 1 instance kecil. Lock
# TERPISAH ini cuma menyerialkan panggilan .50 itu sendiri, TAK menahan
# `_busy` TTS sama sekali.
_realign_lock = threading.Lock()
JOB_ID_RE = re.compile(r"^(?:job-)?([A-Za-z0-9_-]{1,40})$")
SENT_RE = re.compile(r"(?<=[.!?]) +")
TAG_RE = re.compile(r"<[^>]+>")
ASS_TAG_RE = re.compile(r"\{\\[^}]*\}")


def log(*a):
    print("[tts_api]", *a, file=sys.stderr, flush=True)


TELEGRAM_SCRIPT = os.path.expanduser("~/akses-vps/backup/send-telegram.sh")


def notify(msg):
    # (2026-12-26, akar insiden job-41/42: _run_generate() jalan di daemon
    # thread, dulu kegagalannya -- mis. chunk TTS timeout abis retry -- cuma
    # nyangkut diam2 di status.json lokal, nol alert ke mana pun, beda dari
    # orchestrator.py/narration_realign.py yg sudah dapat notify() di insiden
    # 23-24/12. Pola SAMA PERSIS notify() orchestrator.py -- best-effort, TAK
    # PERNAH boleh gagalkan generate TTS kalau Telegram/jaringan bermasalah.
    try:
        r = subprocess.run([TELEGRAM_SCRIPT, msg], capture_output=True, text=True, timeout=15)
        if r.returncode == 0:
            log("  notify Telegram terkirim.")
        else:
            log("  (notify Telegram gagal, rc=%s):" % r.returncode, (r.stderr or r.stdout or "").strip()[:150])
    except Exception as e:
        log("  (notify Telegram gagal, exception):", repr(e)[:150])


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


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def load_gcp_access_token():
    """Tukar service-account JSON -> access token OAuth2 (JWT RS256, ditandatangani
    via `openssl` CLI -- stdlib-only, konsisten gaya modul ini, nol lib pip tambahan).
    Dipanggil sekali per job run (token hidup ~1 jam, cukup utk 1 job), TAK PERNAH
    dikirim ke frontend."""
    try:
        with open(GCP_SA_FILE) as f:
            sa = json.load(f)
    except FileNotFoundError:
        return None
    header = {"alg": "RS256", "typ": "JWT"}
    now = int(time.time())
    claims = {
        "iss": sa["client_email"], "scope": GCP_OAUTH_SCOPE,
        "aud": sa["token_uri"], "iat": now, "exp": now + 3600,
    }
    signing_input = (_b64url(json.dumps(header).encode()) + "." +
                      _b64url(json.dumps(claims).encode())).encode()
    fd, keyfile = tempfile.mkstemp(suffix=".pem")
    try:
        os.write(fd, sa["private_key"].encode())
        os.close(fd)
        os.chmod(keyfile, 0o600)
        proc = subprocess.run(["openssl", "dgst", "-sha256", "-sign", keyfile],
                               input=signing_input, capture_output=True, check=True)
    finally:
        os.unlink(keyfile)
    jwt = signing_input.decode() + "." + _b64url(proc.stdout)
    body = ("grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer&assertion=" + jwt).encode()
    req = urllib.request.Request(sa["token_uri"], data=body, method="POST",
                                  headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        tok = json.loads(resp.read())
    return tok["access_token"]


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _disk_avail_mb(path="/"):
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize // (1024 * 1024)


def norm_id(raw):
    m = JOB_ID_RE.match((raw or "").strip())
    return m.group(1) if m else None


def _job_dir(nid):
    # ✅2026-12-21: sama persis fix remotion_api.py -- nid "<id>-short" nest ke
    # folder job UTAMA (reproductions/job-<id>/tts/), BUKAN folder top-level
    # terpisah job-<id>-short/ (yg tak pernah dibuat siapa pun).
    base = nid[:-len("-short")] if nid.endswith("-short") else nid
    return os.path.join(REPRO_DIR, f"job-{base}", "tts")


def _status_path(nid):
    return os.path.join(_job_dir(nid), f"job-{nid}.tts-status.json")


def _text_path(nid):
    return os.path.join(_job_dir(nid), f"job-{nid}.narration.txt")


def _final_path(nid):
    return os.path.join(_job_dir(nid), f"job-{nid}-narration-gemini.mp3")


def _read_json(path, default=None):
    if not os.path.isfile(path):
        return default
    try:
        return json.load(open(path))
    except Exception:
        return default


def _write_status(nid, status):
    """Atomic (tmp+os.replace) -- BEDA dari pola remotion_api.py/_write_status
    yg nulis langsung. Perlu di sini krn cache-hit bikin status ter-update
    BERKALI-KALI dlm hitungan milidetik (diuji nyata: job full-cache-hit
    selesai <0.1dtk) -- write langsung kena race nyata dgn GET /status
    bersamaan (baca file separuh-tertulis -> JSONDecodeError -> _read_json
    balikin None -> salah dikira 404 'job tak ada'). remotion_api.py aman
    krn jeda antar-update-nya detik/menit, race-window-nya jauh lebih kecil
    -- TAPI pola ini lebih benar scr umum, worth dipakai di sini."""
    os.makedirs(_job_dir(nid), exist_ok=True)
    status["updated_utc"] = _now()
    final = _status_path(nid)
    tmp = final + f".tmp{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(status, f, ensure_ascii=False, indent=2)
    os.replace(tmp, final)


# ---------------------------------------------------------------------------
# Pembersih teks (.srt ATAU narasi polos) -- lihat docstring modul utk kenapa
# tiap langkah ada. Dipakai BERSAMA oleh /preview (nol credit) & /generate
# (dipanggil ulang server-side thd teks yg sudah direvisi user, single source
# of truth -- JS frontend TAK menduplikasi logika ini).
# ---------------------------------------------------------------------------

def clean_text(raw_text):
    warnings = []
    text = raw_text.replace("﻿", "").replace("\r\n", "\n").replace("\r", "\n")

    if "-->" not in text:
        # Bukan .srt (sudah narasi polos) -- cuma rapikan tag+spasi, jangan
        # coba parse blok/timestamp yg memang tak ada.
        full = TAG_RE.sub("", text)
        full = ASS_TAG_RE.sub("", full)
        full = re.sub(r"\s+", " ", full).strip()
    else:
        blocks = re.split(r"\n\s*\n", text.strip())
        cues = []
        for block in blocks:
            lines = [l for l in block.split("\n") if l.strip() != ""]
            while lines and re.match(r"^\d+$", lines[0].strip()):
                lines = lines[1:]
            lines = [l for l in lines if "-->" not in l]
            if not lines:
                continue
            cue = " ".join(lines).strip()
            cue = TAG_RE.sub("", cue)
            cue = ASS_TAG_RE.sub("", cue)
            if cue and (not cues or cues[-1] != cue):  # dedupe cue duplikat berturutan (whisper repeat)
                cues.append(cue)
        full = re.sub(r"\s+", " ", " ".join(cues)).strip()

    if re.search(r"\b\d{1,2}:\d{2}:\d{2}[,.]?\d{0,3}\b", full):
        warnings.append("Pola mirip timestamp masih terdeteksi di hasil bersih -- cek manual sebelum generate.")
    if not full:
        warnings.append("Hasil bersih KOSONG -- cek input (mungkin bukan .srt valid & bukan teks biasa juga).")
    return full, warnings


def split_sentences(text):
    parts = SENT_RE.split(text)
    out = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if len(p) <= 600:
            out.append(p)
            continue
        # Fallback utk kalimat tanpa tanda baca terminal yg kepanjangan
        # (mis. transkrip whisper run-on) -- split di koma, lalu paksa per ~400 char.
        sub = re.split(r"(?<=,) +", p)
        buf = ""
        for s in sub:
            if buf and len(buf) + len(s) + 1 > 400:
                out.append(buf.strip())
                buf = s
            else:
                buf = (buf + " " + s).strip()
        if buf:
            out.append(buf.strip())
    return out


def group_chunks(sentences, group_size=GROUP_SIZE, hard_cap=HARD_CHAR_CAP):
    """Kelompok TETAP per jumlah-kalimat (BUKAN greedy character-packing).
    Alasan: dgn packing, 1 kata diedit di chunk-1 menggeser SEMUA batas
    chunk sesudahnya -> hash berubah semua -> bayar ulang SELURUH job.
    Dgn grouping tetap, revisi di DALAM satu grup (ganti kata/typo) tak
    menggeser grup lain sama sekali -- cuma grup itu yg bayar ulang.
    hard_cap tetap jadi jaring pengaman kalau 1 grup kebetulan sangat
    panjang (sub-split HANYA grup itu, grup lain tak kena dampak)."""
    chunks = []
    i = 0
    while i < len(sentences):
        group = sentences[i:i + group_size]
        text = " ".join(group)
        if len(text) <= hard_cap:
            chunks.append(text)
        else:
            buf, cur_len = [], 0
            for s in group:
                if buf and cur_len + len(s) + 1 > hard_cap:
                    chunks.append(" ".join(buf))
                    buf, cur_len = [s], len(s)
                else:
                    buf.append(s)
                    cur_len += len(s) + 1
            if buf:
                chunks.append(" ".join(buf))
        i += group_size
    return chunks


def est_cost_usd(char_count, model_id):
    """Estimasi KASAR biaya USD Gemini TTS (token teks $1.00/1M + token audio
    $20/1M, tier gemini-3.1-flash-tts-preview -- 2x tarif gemini-2.5-flash-tts
    lama, lihat memory project_gemini_tts_migration.md). token teks ~= char/4
    (rasio umum teks campuran); durasi audio ~= char/8dtk (observasi nyata
    10/12: ~8 char/dtk suara Enceladus id-ID); token audio = durasi*25
    (dokumentasi resmi Google: 25 token/dtk audio). Dibulatkan, BUKAN tagihan
    pasti -- hanya estimasi tampilan utk user."""
    if model_id in ALLOWED_MODELS_VOICEBOX:
        return 0.0  # GPU gratis Colab, nol biaya API (genuinely nol, bukan dibulatkan dari kecil)
    text_tokens = char_count / 4
    audio_sec = char_count / 8
    audio_tokens = audio_sec * 25
    return round(text_tokens / 1_000_000 * 1.00 + audio_tokens / 1_000_000 * 20.0, 4)


def _chunk_hash(model_id, voice_name, style_prompt, text):
    h = hashlib.sha256()
    h.update(model_id.encode())
    h.update(b"|")
    h.update(voice_name.encode())
    h.update(b"|")
    h.update(style_prompt.encode())
    h.update(b"|")
    h.update(text.encode("utf-8"))
    return h.hexdigest()


def _tts_call(text, model_id, voice_name, access_token):
    body = {
        "input": {"text": text, "prompt": STYLE_PROMPT},
        "voice": {"languageCode": GCP_LANGUAGE_CODE, "name": voice_name, "modelName": model_id},
        "audioConfig": {"audioEncoding": "MP3"},
    }
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        "https://texttospeech.googleapis.com/v1/text:synthesize",
        data=data, method="POST",
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json",
                 "x-goog-user-project": GCP_PROJECT})
    last_err = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read())
            return base64.b64decode(result["audioContent"]), None
        except urllib.error.HTTPError as e:
            err_body = e.read().decode(errors="replace")[:500]
            last_err = f"HTTP {e.code}: {err_body}"
            # 429 = rate limit, retry biasa. 400 TERBUKTI 10/12+21/12 bisa false-positive
            # SESAAT (job-10 chunk 17 "usage guidelines"; job-31 chunk 2 "Request contains
            # an invalid argument"/INVALID_ARGUMENT -- literal beda, SAMA transient, retry
            # manual teks identik langsung sukses) -- dulu cuma substring "usage guidelines"
            # yg di-retry, job-31 chunk 2 lolos filter itu & gagal final padahal cuma perlu
            # dicoba ulang. Perlebar ke SEMUA 400 (masih dibatasi 3x percobaan spt sebelumnya
            # -- kalau genuinely diblokir tetap nyerah, cuma lebih lambat 10-15dtk).
            if (e.code == 429 or e.code == 400) and attempt < 2:
                time.sleep(5)
                continue
            break
        except TimeoutError as e:
            # (2026-12-21, job-31 chunk 6) "The read operation timed out" -- chunk
            # lain di job SAMA (sebelum & sesudah retry) sukses normal, jadi ini 1
            # request yg kebetulan lambat/macet, bukan masalah struktural. Sama
            # spt 429/400 di atas: retry dulu, tetap dibatasi 3x percobaan.
            last_err = repr(e)[:300]
            if attempt < 2:
                time.sleep(5)
                continue
            break
        except Exception as e:
            last_err = repr(e)[:300]
            break
    return None, last_err


def _voicebox_request(method, path, body=None, timeout=VOICEBOX_CONNECT_TIMEOUT):
    """Panggilan mentah ke backend Voicebox lewat tunnel WG (urllib stdlib, konsisten
    gaya modul ini). Host header di-override ke 127.0.0.1:17493 krn backend FastAPI
    validasi Host dan tolak IP WG literal -- lihat docs/12-wireguard-vpn.md."""
    url = f"http://{VOICEBOX_HOST}:{VOICEBOX_PORT}{path}"
    headers = {"Host": VOICEBOX_HOST_HEADER}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    return urllib.request.urlopen(req, timeout=timeout)


def _voicebox_offline_msg(e):
    return (f"Voicebox (Colab GPU) tak terjangkau lewat tunnel WG -- sesi Colab "
            f"kemungkinan sedang tidak aktif/notebook tak dijalankan user. Detail: {e!r}")


def _voicebox_ensure_profile(preset_voice_id):
    """Get-or-create: profil voice Voicebox hidup DI MEMORI/DISK VM Colab yg efemeral
    (hilang tiap sesi baru), TAPI `/profiles` POST menolak nama yg sudah ada (400,
    diuji nyata 20/12 -- panggilan ke-2 dlm sesi Colab yg sama gagal kalau asal
    create-fresh). Jadi: cek dulu via GET /profiles (list), pakai yg sudah ada kalau
    nama cocok, baru create kalau belum ada sama sekali. Nama dibuat deterministik
    dari preset_voice_id supaya get-or-create ini idempotent lintas job/chunk."""
    name = f"tts_api_{preset_voice_id}"
    try:
        with _voicebox_request("GET", "/profiles", timeout=VOICEBOX_CONNECT_TIMEOUT) as resp:
            existing = json.loads(resp.read())
        for p in existing:
            if p.get("name") == name:
                return p["id"], None
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code} saat list profile: {e.read().decode(errors='replace')[:300]}"
    except Exception as e:
        return None, _voicebox_offline_msg(e)

    body = {"name": name, "voice_type": "preset",
            "preset_engine": "kokoro", "preset_voice_id": preset_voice_id, "language": "en"}
    try:
        with _voicebox_request("POST", "/profiles", body, timeout=VOICEBOX_CONNECT_TIMEOUT) as resp:
            return json.loads(resp.read())["id"], None
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code} saat buat profile: {e.read().decode(errors='replace')[:300]}"
    except Exception as e:
        return None, _voicebox_offline_msg(e)


def _tts_call_voicebox(text, profile_id):
    """Satu chunk teks -> WAV (via /speak + poll SSE /generate/{id}/status + unduh
    /audio/{id}), lalu dikonversi ke MP3 di sini SAJA supaya cache/concat/ffprobe
    di bawah tetap seragam, nol perubahan ke alur Gemini yang sudah ada."""
    try:
        with _voicebox_request("POST", "/speak", {"text": text, "profile": profile_id, "engine": "kokoro"},
                                timeout=15) as resp:
            gen = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code} saat /speak: {e.read().decode(errors='replace')[:300]}"
    except Exception as e:
        return None, _voicebox_offline_msg(e)

    gen_id = gen.get("id")
    if not gen_id:
        return None, f"respons /speak tak ada field 'id': {gen}"[:300]

    final_status = None
    try:
        with _voicebox_request("GET", f"/generate/{gen_id}/status", timeout=VOICEBOX_POLL_TIMEOUT) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = json.loads(line[len("data:"):].strip())
                if payload.get("status") in ("completed", "failed", "error"):
                    final_status = payload
                    break
    except Exception as e:
        return None, f"polling status SSE gagal: {e!r}"[:300]

    if final_status is None or final_status.get("status") != "completed":
        return None, f"generate Voicebox gagal/tak selesai: {final_status}"[:300]

    try:
        with _voicebox_request("GET", f"/audio/{gen_id}", timeout=30) as resp:
            wav_bytes = resp.read()
    except Exception as e:
        return None, f"unduh audio Voicebox gagal: {e!r}"[:300]

    if len(wav_bytes) < 1000:
        return None, f"audio Voicebox cuma {len(wav_bytes)} byte -- kemungkinan kosong/gagal diam-diam."

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp_wav:
        tmp_wav.write(wav_bytes)
        tmp_wav_path = tmp_wav.name
    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-i", tmp_wav_path, "-codec:a", "libmp3lame", "-qscale:a", "2", "-f", "mp3", "pipe:1"],
            capture_output=True, timeout=30)
        if r.returncode != 0 or not r.stdout:
            return None, f"konversi wav->mp3 gagal (rc={r.returncode}): {(r.stderr or b'').decode(errors='replace')[-300:]}"
        return r.stdout, None
    finally:
        os.unlink(tmp_wav_path)


def _run_generate(nid, text, model_id, voice_name):
    jid = f"job-{nid}"
    status = _read_json(_status_path(nid)) or {}

    def fail(stage, message):
        status.update(state="error", error_stage=stage, message=message)
        _write_status(nid, status)
        log(f"[{jid}] ERROR @ {stage}: {message}")
        notify(f"⚠️ TTS {jid} gagal @ {stage}: {message}"[:300])

    provider = _resolve_provider(model_id)
    try:
        access_token = None
        voicebox_profile_id = None
        if provider == "voicebox":
            voicebox_profile_id, perr = _voicebox_ensure_profile(voice_name)
            if voicebox_profile_id is None:
                fail("validating", f"Voicebox belum siap -- {perr}")
                return
        else:
            access_token = load_gcp_access_token()
            if not access_token:
                fail("validating", f"Service-account GCP tak ketemu/gagal ditukar token di {GCP_SA_FILE}.")
                return

        sentences = split_sentences(text)
        chunks = group_chunks(sentences)
        if not chunks:
            access_token = None
            fail("validating", "Teks kosong setelah dipecah kalimat -- tak ada yg bisa digenerate.")
            return

        status.update(state="generating_chunks", error_stage=None, chunks_total=len(chunks),
                       chunks_done=0, chunks_from_cache=0,
                       message=f"Menghasilkan suara (0/{len(chunks)})...")
        _write_status(nid, status)

        os.makedirs(CACHE_DIR, exist_ok=True)
        job_dir = _job_dir(nid)
        os.makedirs(job_dir, exist_ok=True)

        chunk_paths = []
        from_cache = 0
        for i, chunk_text in enumerate(chunks):
            h = _chunk_hash(model_id, voice_name, STYLE_PROMPT, chunk_text)
            cache_path = os.path.join(CACHE_DIR, h + ".mp3")
            if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 500:
                from_cache += 1
            else:
                if provider == "voicebox":
                    audio, err = _tts_call_voicebox(chunk_text, voicebox_profile_id)
                else:
                    audio, err = _tts_call(chunk_text, model_id, voice_name, access_token)
                if audio is None:
                    access_token = None
                    fail("generating_chunks", f"chunk {i + 1}/{len(chunks)} gagal: {err}")
                    return
                with open(cache_path, "wb") as f:
                    f.write(audio)
                time.sleep(0.3)  # jeda ringan antar panggilan API nyata saja, bukan cache-hit
            chunk_paths.append(cache_path)
            status["chunks_done"] = i + 1
            status["chunks_from_cache"] = from_cache
            status["message"] = f"Menghasilkan suara ({i + 1}/{len(chunks)}, {from_cache} dari cache)..."
            _write_status(nid, status)
        access_token = None

        status.update(state="concatenating", message="Menggabungkan audio...")
        _write_status(nid, status)
        list_path = os.path.join(job_dir, f"{jid}.concat_list.txt")
        with open(list_path, "w") as f:
            for p in chunk_paths:
                f.write(f"file '{p}'\n")
        final_path = _final_path(nid)
        r = subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_path,
                             "-c", "copy", final_path], capture_output=True, text=True, timeout=120)
        if r.returncode != 0 or not os.path.isfile(final_path) or os.path.getsize(final_path) == 0:
            fail("concatenating", f"ffmpeg gagal (rc={r.returncode}): {(r.stderr or '').strip()[-500:]}")
            return

        status.update(state="verifying", message="Memeriksa hasil audio...")
        _write_status(nid, status)
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                 "-of", "default=noprint_wrappers=1:nokey=1", final_path],
                                capture_output=True, text=True, timeout=30)
        try:
            duration = float((probe.stdout or "0").strip())
        except ValueError:
            duration = 0.0
        if duration <= 1.0:
            fail("verifying", f"durasi audio final {duration:.1f}dtk -- tampak rusak/kosong, cek chunk mp3 satu-satu.")
            return

        local_size = os.path.getsize(final_path)
        status.update(local_mp3_path=final_path, local_size_bytes=local_size, duration_sec=round(duration, 1))
        status["est_cost_usd"] = est_cost_usd(len(text), model_id)
        _write_status(nid, status)
        log(f"[{jid}] audio final: {local_size} bytes, {duration:.1f}dtk, cache {from_cache}/{len(chunks)} chunk")

        _push_to_rn7(nid, status)
        # "langkah 4b" (permintaan user 2026-12-13): re-ASR audio narasi final
        # utk realign caption+broll timing, lihat narration_realign.py.
        # Thread TERPISAH (fire-and-forget, bukan inline) -- scp+/analyze ke
        # .50 bisa makan beberapa menit (kadang .50 offline total, ON-DEMAND)
        # TAK BOLEH menahan _busy["job_id"] dari job TTS LAIN yg mau mulai.
        threading.Thread(target=_run_narration_realign_bg, args=(nid, duration), daemon=True).start()
    except Exception as e:
        fail("unknown", f"exception tak terduga: {e!r}"[:500])
    finally:
        with _lock:
            _busy["job_id"] = None


def _run_narration_realign_bg(nid, duration=0.0):
    """Best-effort, FIRE-AND-FORGET. Kegagalan di sini (termasuk .50 offline)
    TAK PERNAH mempengaruhi status job TTS itu sendiri -- status langkah ini
    ditulis narration_realign.py ke file terpisah
    (tts/job-<id>.narration-realign-status.json), cek log servis kalau mau
    debug (log() di bawah cuma ringkasan 1 baris).

    Timeout subprocess diskalakan thd durasi narasi (16/12, job-30: 900s tetap
    membunuh proses TEPAT saat ASR .50 asli (small model, CPU) utk narasi
    30,8mnt baru lewat ~15mnt -- status narration_realign.py sendiri lalu
    macet permanen di 'asr_on_narration' krn proses dibunuh sblm sempat tulis
    status akhir). Angka generus krn ini cuma pagar pengaman -- skrip dalam
    sudah punya timeout per-tahap sendiri yg lebih presisi."""
    bg_timeout = max(1200, int(duration * 4) + 600)
    with _realign_lock:  # serialkan thd .50 -- lihat catatan _realign_lock di atas
        try:
            r = subprocess.run(["python3", NARRATION_REALIGN_SCRIPT, nid],
                                capture_output=True, text=True, timeout=bg_timeout)
            tail = (r.stdout or r.stderr or "").strip().splitlines()
            log(f"[job-{nid}] narration_realign rc={r.returncode}: {tail[-1][:200] if tail else '(nol output)'}")
        except Exception as e:
            log(f"[job-{nid}] narration_realign exception (diabaikan, job TTS sendiri tak terdampak): {e!r}")


def _push_to_rn7(nid, status):
    jid = f"job-{nid}"
    local_path = status.get("local_mp3_path") or _final_path(nid)
    local_size = status.get("local_size_bytes") or (os.path.getsize(local_path) if os.path.isfile(local_path) else 0)

    status.update(state="pushing_rn7", message="Mengirim audio ke RN7 (adb push)...")
    _write_status(nid, status)

    udid = prf.resolve_udid(RN7_CONTAINER, RN7_IP)
    if not udid:
        status.update(state="paused_rn7_offline",
                       message=f"Audio sudah jadi & tersimpan di hub ({local_path}) -- RN7 tak terjangkau adb. "
                               "Klik Retry setelah RN7 online.")
        _write_status(nid, status)
        log(f"[{jid}] RN7 offline, mp3 lokal ditahan: {local_path}")
        return

    target_dir = f"{RN7_TARGET_BASE}/{jid}"
    prf.adb(RN7_CONTAINER, ["-s", udid, "shell", "mkdir", "-p", target_dir], timeout=15)

    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    dest_filename = f"{jid}-narration-{ts}.mp3"
    dest = f"{target_dir}/{dest_filename}"
    push_timeout = max(120, int(local_size / (256 * 1024)))

    rc, msg = prf.adb_push(RN7_CONTAINER, udid, local_path, dest, dry_run=False, timeout=push_timeout)
    if rc != 0:
        status.update(state="error", error_stage="pushing_rn7", message=f"adb push gagal (rc={rc}): {msg}")
        _write_status(nid, status)
        log(f"[{jid}] ERROR push: {msg}")
        notify(f"⚠️ TTS {jid} gagal push RN7 (rc={rc}): {msg}"[:300])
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
        notify(f"⚠️ TTS {jid} gagal verifikasi push RN7: remote {remote_size} byte != lokal {local_size} byte, "
               f"file korup sudah dihapus. Klik Retry.")
        return

    status.update(state="done", rn7_path=dest,
                  message=f"Selesai. {dest_filename} ({local_size // 1024}KB) terkirim ke RN7 "
                          f"{RN7_TARGET_BASE}/{jid}/. Salinan juga tersimpan di hub.")
    _write_status(nid, status)
    log(f"[{jid}] DONE -> {dest}")


def _retry(nid):
    jid = f"job-{nid}"
    status = _read_json(_status_path(nid))
    if status is None:
        return 404, {"ok": False, "error": "belum ada job ini"}
    text = None
    if os.path.isfile(_text_path(nid)):
        text = open(_text_path(nid), encoding="utf-8").read()
    if not text:
        return 409, {"ok": False, "error": "teks asli tak ditemukan di disk -- submit generate baru."}

    with _lock:
        if _busy["job_id"] is not None:
            return 409, {"ok": False, "error": f"job-{_busy['job_id']} sedang diproses, tunggu."}
        _busy["job_id"] = nid

    text_meta = status.get("text_meta") or {}
    model_id = text_meta.get("model_id") or DEFAULT_MODEL
    voice_name = text_meta.get("voice_name") or (
        DEFAULT_VOICE_VOICEBOX if _resolve_provider(model_id) == "voicebox" else DEFAULT_VOICE_GEMINI)

    def _run():
        try:
            _run_generate(nid, text, model_id, voice_name)
        finally:
            with _lock:
                _busy["job_id"] = None

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return 202, {"ok": True, "message": "Mengulang (chunk yg sudah ter-cache dilewati, tak dibayar ulang)."}


def _recover_interrupted():
    for sf in glob.glob(os.path.join(REPRO_DIR, "job-*", "tts", "job-*.tts-status.json")):
        st = _read_json(sf)
        if st and st.get("state") in ACTIVE_STATES:
            st["state"] = "interrupted"
            st["message"] = "Service tts-api restart di tengah proses -- klik Retry utk melanjutkan."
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

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b""
        return json.loads(raw or b"{}")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/tts/health":
            self._send(200, {"ok": True})
            return
        if not self._auth_ok():
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        m = re.match(r"^/api/tts/jobs/([^/]+)/status$", path)
        if m:
            nid = norm_id(m.group(1))
            if not nid:
                self._send(400, {"ok": False, "error": "Job ID tak valid"})
                return
            status = _read_json(_status_path(nid))
            if status is None:
                self._send(404, {"ok": False, "error": "belum ada job utk id ini"})
                return
            self._send(200, {"ok": True, "status": status})
            return
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if not self._auth_ok():
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        path = self.path.split("?")[0]

        if path == "/api/tts/preview":
            try:
                data = self._read_json_body()
            except Exception:
                self._send(400, {"ok": False, "error": "body bukan JSON valid"})
                return
            raw_text = data.get("raw_text")
            if not raw_text or not isinstance(raw_text, str):
                self._send(400, {"ok": False, "error": "field 'raw_text' kosong/hilang"})
                return
            if len(raw_text) > MAX_TEXT_CHARS * 3:  # mentah blm dibersihkan, longgarkan cap
                self._send(413, {"ok": False, "error": f"input mentah terlalu besar (>{MAX_TEXT_CHARS * 3} char)"})
                return
            preview_model_id = (data.get("model_id") or DEFAULT_MODEL).strip()
            if preview_model_id not in ALLOWED_MODELS:
                preview_model_id = DEFAULT_MODEL  # estimasi saja, jangan tolak preview gara2 ini
            cleaned, warnings = clean_text(raw_text)
            char_count = len(cleaned)
            chunk_count = len(group_chunks(split_sentences(cleaned))) if cleaned else 0
            self._send(200, {
                "ok": True, "cleaned_text": cleaned, "warnings": warnings,
                "char_count": char_count, "chunk_count": chunk_count,
                "est_cost_usd": est_cost_usd(char_count, preview_model_id),
            })
            return

        m = re.match(r"^/api/tts/jobs/([^/]+)/retry$", path)
        if m:
            nid = norm_id(m.group(1))
            if not nid:
                self._send(400, {"ok": False, "error": "Job ID tak valid"})
                return
            code, obj = _retry(nid)
            self._send(code, obj)
            return

        m = re.match(r"^/api/tts/jobs/([^/]+)/generate$", path)
        if not m:
            self._send(404, {"ok": False, "error": "not found"})
            return
        nid = norm_id(m.group(1))
        if not nid:
            self._send(400, {"ok": False, "error": "Job ID tak valid (alfanumerik/dash/underscore, maks 40 karakter)"})
            return

        try:
            data = self._read_json_body()
        except Exception:
            self._send(400, {"ok": False, "error": "body bukan JSON valid"})
            return

        text = data.get("text")
        if not text or not isinstance(text, str):
            self._send(400, {"ok": False, "error": "field 'text' kosong/hilang"})
            return
        text = text.strip()
        if not text:
            self._send(400, {"ok": False, "error": "teks kosong setelah di-strip"})
            return
        if len(text) > MAX_TEXT_CHARS:
            self._send(413, {"ok": False, "error": f"teks {len(text)} karakter, melebihi batas aman {MAX_TEXT_CHARS}"})
            return

        model_id = (data.get("model_id") or DEFAULT_MODEL).strip()
        if model_id not in ALLOWED_MODELS:
            self._send(400, {"ok": False, "error": f"model_id tak valid, harus salah satu: {ALLOWED_MODELS}"})
            return
        provider = _resolve_provider(model_id)
        allowed_voices = ALLOWED_VOICES_VOICEBOX if provider == "voicebox" else ALLOWED_VOICES_GEMINI
        default_voice = DEFAULT_VOICE_VOICEBOX if provider == "voicebox" else DEFAULT_VOICE_GEMINI

        voice_name = (data.get("voice_name") or default_voice).strip()
        if voice_name not in allowed_voices:
            self._send(400, {"ok": False, "error": f"voice_name tak valid utk provider '{provider}', harus salah satu: {allowed_voices}"})
            return

        with _lock:
            if _busy["job_id"] is not None:
                self._send(409, {"ok": False, "error": f"job-{_busy['job_id']} sedang diproses, tunggu."})
                return
            _busy["job_id"] = nid

        avail = _disk_avail_mb()
        if avail < DISK_FLOOR_MB:
            with _lock:
                _busy["job_id"] = None
            self._send(507, {"ok": False, "error": f"disk hub tersisa {avail}MB, di bawah floor {DISK_FLOOR_MB}MB"})
            return

        os.makedirs(_job_dir(nid), exist_ok=True)
        with open(_text_path(nid), "w", encoding="utf-8") as f:
            f.write(text)

        char_count = len(text)
        sentences = split_sentences(text)
        chunks = group_chunks(sentences)
        text_meta = {"char_count": char_count, "model_id": model_id, "voice_name": voice_name, "chunk_count": len(chunks)}
        status = {"job_id": f"job-{nid}", "state": "validating", "error_stage": None,
                   "message": "Memulai...", "started_utc": _now(), "text_meta": text_meta,
                   "est_cost_usd": est_cost_usd(char_count, model_id),
                   "chunks_total": len(chunks), "chunks_done": 0, "chunks_from_cache": 0,
                   "local_mp3_path": None, "local_size_bytes": None, "rn7_path": None}
        _write_status(nid, status)

        t = threading.Thread(target=_run_generate, args=(nid, text, model_id, voice_name), daemon=True)
        t.start()
        self._send(202, {"ok": True, "status_url": f"/api/tts/jobs/{nid}/status"})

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
