#!/usr/bin/env python3
"""
reauth_youtube.py -- re-otorisasi OAuth YouTube utk channel "claw app2"
(clawapp810@gmail.com, brand Clipper gogobud), KARENA app Google Cloud ini
masih mode "Testing" -- refresh_token kedaluwarsa 7 hari (bukan bug, batasan
resmi Google utk app belum "In production"). Dikonfirmasi live 2026-12-07:
token lama (dibuat 22/11) mati dgn invalid_grant persis di hari ke-15.

WAJIB dijalankan USER SENDIRI lewat `!` (gerbang kredensial/live-auth) --
JANGAN minta Claude menjalankan ini untuk Anda.

ALUR (redirect_uri http://localhost:8765/ di oauth-client.json TAK bisa
dipakai langsung -- skrip ini jalan di hub, browser Anda jalan di laptop):
  1. Skrip cetak URL otorisasi Google.
  2. BUKA URL itu di browser Anda, login clawapp810@gmail.com, klik "Lanjutkan"
     / "Izinkan".
  3. Browser akan mencoba redirect ke http://localhost:8765/?code=...&scope=...
     dan GAGAL konek -- itu NORMAL (port itu kosong di laptop Anda). Kode-nya
     tetap ada di address bar.
  4. SALIN nilai setelah "code=" sampai sebelum "&" berikutnya (atau sampai
     akhir URL kalau tak ada "&" lagi), TEMPEL saat skrip minta.

Kode otorisasi SEKALI-PAKAI -- kalau exchange gagal, ulangi dari langkah 1
(kode lama sudah mati, jangan dicoba ulang).
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

CFG_DIR = os.path.expanduser("~/.config/clawapp810-youtube")
CLIENT_PATH = os.path.join(CFG_DIR, "oauth-client.json")
TOKEN_PATH = os.path.join(CFG_DIR, "token.json")
SCOPE = "https://www.googleapis.com/auth/youtube"


def main():
    client = json.load(open(CLIENT_PATH))["installed"]
    redirect_uri = client["redirect_uris"][0]
    params = {
        "client_id": client["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
    }
    url = client["auth_uri"] + "?" + urllib.parse.urlencode(params)
    print("1. Buka URL ini di BROWSER ANDA (login clawapp810@gmail.com):\n")
    print(url)
    print("\n2. Klik Lanjutkan/Izinkan.")
    print("3. Browser gagal konek ke localhost:8765 -- itu NORMAL, abaikan.")
    print("4. Salin nilai parameter 'code=' dari address bar.\n")
    raw = input("Tempel code di sini (boleh tempel URL redirect lengkap): ").strip()
    if not raw:
        sys.exit("Kosong, batal -- token.json TIDAK diubah.")
    # (2026-12-07, fix setelah insiden nyata) user wajar menempel URL REDIRECT
    # LENGKAP (address bar) bukan cuma nilai code= -- deteksi & parse kalau
    # begitu, drpd kirim string mentah yg pasti ditolak Google "Malformed auth code".
    if "code=" in raw:
        qs = urllib.parse.urlparse(raw).query or raw.split("?", 1)[-1]
        parsed = urllib.parse.parse_qs(qs)
        code = parsed.get("code", [raw])[0]
    else:
        code = raw

    body = urllib.parse.urlencode({
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "code": code,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode()
    req = urllib.request.Request(client["token_uri"], data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            tok = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"Gagal tukar code (rc={e.code}): {e.read().decode()[:500]}")

    if "refresh_token" not in tok:
        old = json.load(open(TOKEN_PATH)) if os.path.isfile(TOKEN_PATH) else {}
        tok["refresh_token"] = old.get("refresh_token")
        if not tok.get("refresh_token"):
            sys.exit("Respons tak punya refresh_token & tak ada token lama -- batal, "
                      "token.json TIDAK ditulis. Coba lagi dari awal (prompt=consent "
                      "harusnya selalu kirim refresh_token; laporkan kalau ini terjadi lagi).")
        print("PERINGATAN: respons baru tak sertakan refresh_token baru -- refresh_token LAMA dipertahankan.")

    with open(TOKEN_PATH, "w") as f:
        json.dump(tok, f, indent=2)
    os.chmod(TOKEN_PATH, 0o600)
    print(f"\nOK -- token baru tersimpan di {TOKEN_PATH}. Berlaku lagi ~7 hari (mode Testing).")


if __name__ == "__main__":
    main()
