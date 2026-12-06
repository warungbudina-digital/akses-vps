#!/usr/bin/env python3
"""gemini_common.py -- pemanggil Gemini API (Google AI Studio) bersama,
dipakai ir_to_vn.py (rewrite subtitle) & premiere_pipeline.py (draft caption).
stdlib-only (urllib), pola sama semua kredensial lain di project ini.

Kredensial: ~/.config/gemini/credentials.env (chmod 600)
    GEMINI_API_KEY=...             wajib. Gratis: aistudio.google.com -> "Get API key".
    GEMINI_MODEL=gemini-2.5-flash  opsional. Cek model free-tier TERKINI di
                                    ai.google.dev/pricing sebelum pakai -- nama
                                    model Gemini berubah/dipensiunkan dari waktu
                                    ke waktu, jangan asumsikan default di sini
                                    selalu masih gratis.

Best-effort by design: load_key()/generate() di sini SELALU raise kalau gagal
(key absen, network, diblok safety filter, dst) -- TAK pernah fallback diam-
diam sendiri. Pemanggil (ir_to_vn.py dst) yang putuskan fallback-nya + catat
WARNING -- pola sama best-effort fetch_and_push_footage() di orchestrator.py.
"""
import json, os, urllib.request, urllib.error

CRED_FILE = os.path.expanduser("~/.config/gemini/credentials.env")
DEFAULT_MODEL = "gemini-3.5-flash-lite"  # DIBALIK ke -lite 2026-12-05 (sempat
# dicoba gemini-3.6-flash -- kualitas bagus+cepat, TAPI riset lanjutan nemu
# laporan konsisten dari beberapa sumber independen: Google memotong kuota
# GRATIS Flash non-Lite (3.6/3.8) jadi cuma ~20 RPD (request/hari), sedang
# varian -lite (3.5/3.1 Flash-Lite) TETAP ~500 RPD. Di volume pipeline ini
# (lihat project_gemini_rewrite_caption.md utk perhitungan), 20 RPD HABIS
# sblm 1 hari kerja selesai -- 500 RPD aman jauh. Throughput > kualitas-marjinal
# di free tier. KONFIRMASI RESMI 2026-12-05 via aistudio.google.com/rate-limit
# (login akun): Flash-Lite 3.x = 15 RPM/500 RPD, Flash biasa 3.x = 5 RPM/20
# RPD -- cocok persis. Cek halaman itu lagi kalau model ini pensiun/berubah.
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"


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


def load_key():
    """Balikkan (api_key, model). Raise kalau belum disetup -- caller tangkap
    utk fallback/skip, pesan errornya sendiri sudah cukup jelas utk user."""
    env = _parse_env(CRED_FILE)
    key = env.get("GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if not key:
        raise KeyError(f"GEMINI_API_KEY tak ada di {CRED_FILE} (atau env var)")
    model = env.get("GEMINI_MODEL") or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL
    return key, model


def generate(prompt, api_key, model=DEFAULT_MODEL, timeout=60, json_mode=False, temperature=0.7):
    """Panggil generateContent, balikkan teks jawaban. Raise RuntimeError kalau
    HTTP gagal atau respons tak punya kandidat teks (mis. diblok safety filter)."""
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature},
    }
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    url = ENDPOINT.format(model=model, key=api_key)
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json"},
    )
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
