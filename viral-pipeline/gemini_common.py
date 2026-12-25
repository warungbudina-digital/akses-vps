#!/usr/bin/env python3
"""gemini_common.py -- pemanggil Gemini API bersama, dipakai ir_to_vn.py
(rewrite subtitle) & premiere_pipeline.py (draft caption). stdlib-only
(urllib), pola sama semua kredensial lain di project ini.

Kredensial: ~/.config/gemini/credentials.env (chmod 600)
    GEMINI_BACKEND=vertex          opsional, default "aistudio". "vertex" = reuse
                                    project GCP+service-account TTS (gemini-tts-wbd1,
                                    kredit trial ~$298 s.d. 11 Mar 2027) lewat Vertex
                                    AI, model berbayar penuh (nol limit RPD gratis).
                                    Keputusan user 24/12: tahap rewrite+terjemahan ini
                                    nilainya besar thd kualitas konten, worth upgrade
                                    dari flash-lite gratisan -- JANGAN bikin API key
                                    AI Studio baru utk ini (pernah kejadian nyata bikin
                                    project/key baru di AI Studio malah minta prepay $5
                                    UANG ASLI, bukan motong kredit trial -- lihat
                                    project_gemini_tts_migration.md). Vertex AI TERBUKTI
                                    motong kredit trial dgn normal (dipakai TTS tiap hari).
    GEMINI_API_KEY=...             wajib kalau backend=aistudio (default). Gratis:
                                    aistudio.google.com -> "Get API key".
    GEMINI_MODEL=gemini-2.5-flash  opsional. Cek model TERKINI (free-tier kalau
                                    aistudio, pricing kalau vertex) di ai.google.dev
                                    / cloud.google.com/vertex-ai sebelum pakai -- nama
                                    model Gemini berubah/dipensiunkan dari waktu
                                    ke waktu, jangan asumsikan default di sini
                                    selalu masih berlaku.

Best-effort by design: load_key()/generate() di sini SELALU raise kalau gagal
(key/service-account absen, network, diblok safety filter, dst) -- TAK pernah
fallback diam-diam sendiri. Pemanggil (ir_to_vn.py dst) yang putuskan fallback-nya
+ catat WARNING -- pola sama best-effort fetch_and_push_footage() di orchestrator.py.
"""
import base64, json, os, subprocess, tempfile, time, urllib.request, urllib.error

CRED_FILE = os.path.expanduser("~/.config/gemini/credentials.env")
DEFAULT_MODEL_AISTUDIO = "gemini-3.5-flash-lite"  # DIBALIK ke -lite 2026-12-05 (sempat
# dicoba gemini-3.6-flash -- kualitas bagus+cepat, TAPI riset lanjutan nemu
# laporan konsisten dari beberapa sumber independen: Google memotong kuota
# GRATIS Flash non-Lite (3.6/3.8) jadi cuma ~20 RPD (request/hari), sedang
# varian -lite (3.5/3.1 Flash-Lite) TETAP ~500 RPD. Di volume pipeline ini
# (lihat project_gemini_rewrite_caption.md utk perhitungan), 20 RPD HABIS
# sblm 1 hari kerja selesai -- 500 RPD aman jauh. Throughput > kualitas-marjinal
# di free tier. KONFIRMASI RESMI 2026-12-05 via aistudio.google.com/rate-limit
# (login akun): Flash-Lite 3.x = 15 RPM/500 RPD, Flash biasa 3.x = 5 RPM/20
# RPD -- cocok persis. Cek halaman itu lagi kalau model ini pensiun/berubah.
DEFAULT_MODEL_VERTEX = "gemini-3.5-flash"  # keputusan user 24/12 -- backend vertex
# nol limit RPD gratis (berbayar via kredit trial), jadi boleh model non-lite.
AISTUDIO_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"

# Vertex AI -- SAMA PERSIS service-account+project dgn tts_api.py (GCP_SA_FILE/
# GCP_PROJECT di situ), jangan bikin service-account/project baru.
GCP_SA_FILE = os.path.expanduser("~/.config/gcp-tts/service-account.json")
GCP_PROJECT = "gemini-tts-wbd1"
GCP_OAUTH_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
VERTEX_LOCATION = "global"  # tarif "Global" termurah utk Gemini 3.5 Flash ($1,50/$9
# per 1M token in/out, dicek cloud.google.com/vertex-ai/generative-ai/pricing 24/12 --
# non-global 10% lebih mahal, nol alasan pakai region spesifik di sini)
VERTEX_ENDPOINT = ("https://aiplatform.googleapis.com/v1/projects/{project}"
                    "/locations/{location}/publishers/google/models/{model}:generateContent")

_backend = "aistudio"  # diset ulang tiap load_key() dipanggil, dibaca generate() --
# supaya pemanggil (ir_to_vn.py dst) TAK perlu ubah pola "api_key, model =
# load_key()" lalu "generate(prompt, api_key, model)" yg sudah ada di 3 tempat
# (ir_to_vn.py x2, premiere_pipeline.py x1). load_key() HARUS dipanggil tepat
# sblm tiap generate() -- sudah pola yg dipakai semua call site yg ada.


def _parse_env(path):
    out = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _vertex_access_token():
    """Tukar service-account JSON (SAMA punya TTS) -> access token OAuth2, pola
    IDENTIK tts_api.py:load_gcp_access_token() (JWT RS256 via `openssl` CLI,
    stdlib-only). Token hidup ~1 jam, cukup utk 1 proses CLI pendek (ir_to_vn.py
    dst) -- tak di-cache lintas proses, beda dari tts_api.py yg server long-running."""
    with open(GCP_SA_FILE) as f:
        sa = json.load(f)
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
    with urllib.request.urlopen(req, timeout=30) as r:
        tok = json.loads(r.read())
    return tok["access_token"]


def load_key():
    """Balikkan (api_key, model). Raise kalau belum disetup -- caller tangkap
    utk fallback/skip, pesan errornya sendiri sudah cukup jelas utk user.
    Juga set backend global yg dibaca generate() -- lihat catatan di _backend."""
    global _backend
    env = _parse_env(CRED_FILE)
    backend = (env.get("GEMINI_BACKEND") or os.environ.get("GEMINI_BACKEND") or "aistudio").strip().lower()
    _backend = backend
    if backend == "vertex":
        model = env.get("GEMINI_MODEL") or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL_VERTEX
        return _vertex_access_token(), model
    key = env.get("GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if not key:
        raise KeyError(f"GEMINI_API_KEY tak ada di {CRED_FILE} (atau env var)")
    model = env.get("GEMINI_MODEL") or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL_AISTUDIO
    return key, model


def generate(prompt, api_key, model=DEFAULT_MODEL_AISTUDIO, timeout=60, json_mode=False, temperature=0.7):
    """Panggil generateContent, balikkan teks jawaban. Raise RuntimeError kalau
    HTTP gagal atau respons tak punya kandidat teks (mis. diblok safety filter).
    api_key = token OAuth2 Vertex kalau _backend=="vertex" (diset load_key()),
    kalau tidak API key AI Studio biasa."""
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature},
    }
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    if _backend == "vertex":
        url = VERTEX_ENDPOINT.format(project=GCP_PROJECT, location=VERTEX_LOCATION, model=model)
        headers = {"Content-Type": "application/json",
                   "Authorization": f"Bearer {api_key}",
                   "x-goog-user-project": GCP_PROJECT}
    else:
        url = AISTUDIO_ENDPOINT.format(model=model, key=api_key)
        headers = {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Gemini HTTP {e.code}: {e.read().decode(errors='replace')[:300]}")
    except Exception as e:
        raise RuntimeError(f"Gemini request gagal: {e}")
    try:
        cand = resp["candidates"][0]
        text = "".join(p.get("text", "") for p in cand["content"]["parts"])
    except (KeyError, IndexError):
        reason = (resp.get("promptFeedback", {}).get("blockReason")
                  or (resp.get("candidates") or [{}])[0].get("finishReason", "?"))
        raise RuntimeError(f"Gemini tak balas teks (kandidat kosong/diblok: {reason})")
    if not text.strip():
        raise RuntimeError("Gemini balas teks kosong")
    return text
