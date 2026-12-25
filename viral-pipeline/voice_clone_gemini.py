#!/usr/bin/env python3
"""CLI stdlib-only: kloning suara via Gemini Developer API (generativelanguage.googleapis.com),
BUKAN Cloud TTS/Vertex AI (beda produk, beda billing -- lihat project_gemini_tts_migration.md).

Status terverifikasi 2026-12-16 (panggilan nyata, bukan baca dokumentasi doang):
- create-voice (POST /v1beta/voices) JALAN -- lolos sampai tahap validasi audio (dites pakai
  data dummy, dapat 400 "Failed to decode audio" bukan 403 tier, jadi project gemini-tts-bayar
  SUDAH lolos gate Free Quota Tier yg dulu (10/12) memblokir total).
- synth (POST /v1beta/interactions) endpoint & skema body BENAR (dites pakai voice prebuilt
  "Enceladus", dapat 402 payment_required -- bukan 400/404 -- artinya body diterima, cuma
  "prepayment credits" project ini kosong/belum di-top-up. Ini LEDGER TERPISAH dari kredit
  trial Cloud Billing Rp5,4jt yg sudah dipakai utk Cloud TTS di tts_api.py; top-up cuma lewat
  AI Studio (aistudio.google.com/billing), KEMUNGKINAN BESAR tagihan kartu asli, bukan potong
  kredit trial -- JANGAN top-up otomatis, user yang putuskan.
- Skema respons create-voice (field persis voice_.../voicekey_...) BELUM dikonfirmasi dari
  dokumentasi resmi -- makanya di sini respons mentah selalu di-print+disimpan apa adanya.
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

CRED_FILE = os.path.expanduser("~/.config/gemini-tts-dev/credentials.env")
VOICE_STORE = os.path.expanduser("~/.config/gemini-tts-dev/replicated_voices.json")
MODEL = "gemini-3.8-flash-tts"
API_BASE = "https://generativelanguage.googleapis.com/v1beta"
CONSENT_TEXT_ID = (
    "Saya pemilik suara ini dan saya menyetujui Google menggunakan suara ini "
    "untuk membuat model suara sintetis."
)


def load_api_key():
    with open(CRED_FILE) as f:
        for line in f:
            line = line.strip()
            if line.startswith("GEMINI_API_KEY="):
                return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit(f"GEMINI_API_KEY tak ketemu di {CRED_FILE}")


def _call(path, body, api_key, method="POST"):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{API_BASE}/{path}", data=data, method=method,
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode(errors="replace")
        raise SystemExit(f"HTTP {e.code} @ {path}:\n{err_body[:1000]}")


def _probe_duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        check=True, capture_output=True, text=True).stdout.strip()
    return float(out)


def _wav_b64_24k_mono(path, label):
    if not os.path.isfile(path):
        raise SystemExit(f"{label} tak ketemu: {path}")
    dur = _probe_duration(path)
    fd, tmp_path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", path, "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", tmp_path],
            check=True, capture_output=True)
        with open(tmp_path, "rb") as f:
            raw = f.read()
    finally:
        os.unlink(tmp_path)
    return base64.b64encode(raw).decode("ascii"), dur


def _read_json(path):
    if not os.path.isfile(path):
        return None
    with open(path) as f:
        return json.load(f)


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def cmd_create_voice(args):
    api_key = load_api_key()
    source_b64, source_dur = _wav_b64_24k_mono(args.source, "source_audio")
    if not (10 <= source_dur <= 30):
        print(f"PERINGATAN: source_audio {source_dur:.1f}dtk, di luar rentang resmi "
              f"10-30dtk. Lanjut saja, Google yang akan tolak kalau memang jadi masalah.",
              file=sys.stderr)
    consent_b64, consent_dur = _wav_b64_24k_mono(args.consent, "consent_audio")
    print(f"source_audio: {source_dur:.1f}dtk | consent_audio: {consent_dur:.1f}dtk")
    print(f"Kalimat consent yang HARUS persis dibacakan (id-ID):\n  \"{CONSENT_TEXT_ID}\"\n")

    body = {
        "store": not args.no_store,
        "voice": {
            "model": MODEL,
            "type": "replicated",
            "display_name": args.name,
            "replicated": {
                "source_audio": {"mime_type": "audio/wav", "data": source_b64},
                "consent_audio": {"mime_type": "audio/wav", "data": consent_b64},
            },
        },
    }
    result = _call("voices", body, api_key)
    print(json.dumps(result, indent=2, ensure_ascii=False))

    store = _read_json(VOICE_STORE) or {"voices": []}
    store["voices"].append({"display_name": args.name, "raw_response": result})
    _write_json(VOICE_STORE, store)
    print(f"\nDisimpan ke {VOICE_STORE}.")
    print("Cari field voice_... (permanen) atau voicekey_... (sementara, 7 hari) di atas "
          "-- itu yang dipakai di 'synth --voice'.")


def cmd_synth(args):
    api_key = load_api_key()
    content = [{"type": "text", "text": args.text}]
    if args.style:
        content[0]["annotations"] = [{"type": "speech_metadata", "style": args.style}]
    body = {
        "model": MODEL,
        "input": [{"type": "user_input", "content": content}],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": args.voice}]},
    }
    result = _call("interactions", body, api_key)

    audio_b64 = None
    for step in result.get("steps", []):
        if step.get("type") == "model_output":
            for item in step.get("content", []):
                if item.get("type") == "audio":
                    audio_b64 = item.get("data")
    if not audio_b64:
        raise SystemExit(f"Nggak nemu audio di respons, raw:\n"
                          f"{json.dumps(result, indent=2, ensure_ascii=False)[:1500]}")
    with open(args.out, "wb") as f:
        f.write(base64.b64decode(audio_b64))
    dur = _probe_duration(args.out)
    print(f"OK -> {args.out} ({dur:.1f}dtk, diverifikasi ffprobe)")


def cmd_list(args):
    result = _call("voices?type=replicated", None, load_api_key(), method="GET")
    print(json.dumps(result, indent=2, ensure_ascii=False))


def cmd_delete(args):
    result = _call(f"voices/{args.voice}", None, load_api_key(), method="DELETE")
    print(json.dumps(result, indent=2, ensure_ascii=False) if result else "OK, dihapus.")


def main():
    p = argparse.ArgumentParser(
        description="Voice cloning via Gemini Developer API (bukan Cloud TTS/Vertex AI).")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_create = sub.add_parser("create-voice", help="Clone suara dari 2 klip (source 10-30dtk + consent)")
    p_create.add_argument("--source", required=True, help="Path audio sample suara bersih 10-30dtk")
    p_create.add_argument("--consent", required=True,
                           help=f"Path audio baca kalimat consent persis (lihat CONSENT_TEXT_ID)")
    p_create.add_argument("--name", required=True, help="display_name voice (bebas, cuma label)")
    p_create.add_argument("--no-store", action="store_true",
                           help="store=false -> voicekey_ sementara (7 hari) bukan voice_ permanen (1 thn)")
    p_create.set_defaults(func=cmd_create_voice)

    p_synth = sub.add_parser("synth", help="Sintesis teks pakai voice (hasil clone atau prebuilt)")
    p_synth.add_argument("--voice", required=True,
                          help="voice_.../voicekey_... hasil create-voice, atau nama prebuilt spt Enceladus")
    p_synth.add_argument("--text", required=True)
    p_synth.add_argument("--style", help="Instruksi gaya bicara opsional, spt STYLE_PROMPT di tts_api.py")
    p_synth.add_argument("--out", required=True, help="Path output .wav")
    p_synth.set_defaults(func=cmd_synth)

    p_list = sub.add_parser("list", help="List voice replicated yang tersimpan di project ini")
    p_list.set_defaults(func=cmd_list)

    p_delete = sub.add_parser("delete", help="Hapus voice")
    p_delete.add_argument("--voice", required=True)
    p_delete.set_defaults(func=cmd_delete)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
