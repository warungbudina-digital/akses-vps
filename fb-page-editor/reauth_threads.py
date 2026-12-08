#!/usr/bin/env python3
"""
reauth_threads.py -- otorisasi OAuth Threads API utk @clippergogobud (brand
Clipper gogobud). Threads API itu PRODUK TERPISAH dari Facebook/Instagram
Graph API (dikonfirmasi live 2026-12-07: token FB/IG yg ada SAMA SEKALI
ditolak oleh graph.threads.net, meski scope-nya kelihatan menyebut
"threads_business_basic") -- login OAuth-nya sendiri di threads.com, BUKAN
facebook.com, app Meta-nya perlu Use Case "Access the Threads API" aktif
(sudah ditambahkan user 2026-12-07 ke app "gogobud-clipper-uploader").

WAJIB dijalankan USER SENDIRI lewat `!` (gerbang kredensial/live-auth) --
JANGAN minta Claude menjalankan ini untuk Anda.

⚠️ PRASYARAT DASHBOARD (WAJIB dicek dulu, kalau belum -- OAuth di bawah
akan gagal, 3 hal ini TIDAK bisa diotomasi via API):
  1. Threads Use Case punya App ID/Secret SENDIRI (BUKAN META_APP_ID/
     SECRET yg dipakai FB/IG Graph API) -- buka tab Settings di Use Case
     "Access the Threads API", catat "Threads app ID" + "Threads app
     secret"-nya. Skrip ini akan minta keduanya kalau belum tersimpan.
  2. Di Settings yg sama, field "Redirect Callback URLs" (dan Uninstall/
     Delete callback, kadang wajib diisi juga) WAJIB didaftarkan exact-
     match: https://media.obc-crypto.com/threads-callback.html
  3. App masih dev-mode -- tambahkan @clippergogobud sbg **Threads
     Tester** di App Roles, LALU akun itu wajib accept invite-nya sendiri
     (di app Threads: Settings > Account > Website permissions > Invites).

redirect_uri reuse halaman statis yg SUDAH LIVE (dibangun utk brand lain,
Yuni Sahabat Nutrilite, tapi fungsinya generik -- cuma menampilkan
parameter 'code' dari URL, nggak peduli app/brand mana yg mengirim).

ALUR:
  1. Skrip cetak URL otorisasi threads.com.
  2. BUKA di browser Anda, login akun Threads @clippergogobud, klik Izinkan.
  3. Redirect ke halaman callback (live, aman) -- salin kode yg ditampilkan
     di sana (atau tempel URL lengkap, skrip ini toleran thd itu).
  4. Skrip tukar code -> access_token short-lived (1 jam) -> exchange lagi
     jadi long-lived (60 hari) -> verifikasi username via /me -> simpan ke
     app.env (field baru, field Graph API FB/IG yg sudah ada TAK disentuh).

Kode otorisasi SEKALI-PAKAI -- kalau exchange gagal krn kode salah
(BUKAN kode expired), skrip ini toleran: boleh coba lagi dgn kode yg
BENAR tanpa perlu ulang dari langkah 1 (mirip insiden nyata reauth_
youtube.py 7/12 -- kode asli baru dianggap 'terpakai' kalau benar2 sampai
ke Meta dgn format benar).
"""
import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

CFG_PATH = os.path.expanduser("~/.config/meta-clipper-gogobud/app.env")
REDIRECT_URI = "https://media.obc-crypto.com/threads-callback.html"
SCOPE = "threads_basic,threads_content_publish"


def _load_env():
    env = {}
    with open(CFG_PATH) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def _save_fields(updates):
    lines = []
    seen = set()
    with open(CFG_PATH) as f:
        for raw in f:
            s = raw.rstrip("\n")
            key = s.split("=", 1)[0] if "=" in s else None
            if key in updates:
                lines.append(f"{key}={updates[key]}")
                seen.add(key)
            else:
                lines.append(s)
    for k, v in updates.items():
        if k not in seen:
            lines.append(f"{k}={v}")
    with open(CFG_PATH, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(CFG_PATH, 0o600)


def _get(url, params):
    qs = urllib.parse.urlencode(params)
    with urllib.request.urlopen(f"{url}?{qs}", timeout=20) as resp:
        return json.loads(resp.read())


def main():
    env = _load_env()
    app_id = env.get("THREADS_APP_ID", "").strip()
    app_secret = env.get("THREADS_APP_SECRET", "").strip()
    if not app_id or not app_secret:
        print("THREADS_APP_ID/THREADS_APP_SECRET belum tersimpan -- ambil dari tab Settings\n"
              "Use Case 'Access the Threads API' (BUKAN App ID utama FB/IG).\n")
        app_id = input("Threads App ID: ").strip()
        app_secret = getpass.getpass("Threads App Secret (tersembunyi): ").strip()
        if not app_id or not app_secret:
            sys.exit("Kosong, batal -- app.env TIDAK diubah.")
        _save_fields({"THREADS_APP_ID": app_id, "THREADS_APP_SECRET": app_secret})

    params = {
        "client_id": app_id,
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPE,
        "response_type": "code",
    }
    url = "https://threads.com/oauth/authorize?" + urllib.parse.urlencode(params)
    print("1. Buka URL ini di BROWSER ANDA (login akun Threads @clippergogobud):\n")
    print(url)
    print("\n2. Klik Izinkan.")
    print("3. Anda akan diarahkan ke halaman callback -- salin kode 'code' yg ditampilkan\n"
          "   (boleh tempel URL lengkap, akan diparse otomatis).\n")
    raw = input("Tempel code di sini: ").strip()
    if not raw:
        sys.exit("Kosong, batal -- app.env TIDAK diubah.")
    if "code=" in raw:
        qs = urllib.parse.urlparse(raw).query or raw.split("?", 1)[-1]
        code = urllib.parse.parse_qs(qs).get("code", [raw])[0]
    else:
        code = raw
    if code.endswith("#_"):
        code = code[:-2]

    body = urllib.parse.urlencode({
        "client_id": app_id,
        "client_secret": app_secret,
        "grant_type": "authorization_code",
        "redirect_uri": REDIRECT_URI,
        "code": code,
    }).encode()
    req = urllib.request.Request("https://graph.threads.net/oauth/access_token", data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            short = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"Gagal tukar code (rc={e.code}): {e.read().decode()[:500]}")

    short_token = short["access_token"]
    threads_user_id = short.get("user_id")
    print(f"OK -- short-lived token didapat (user_id={threads_user_id}). Exchange ke long-lived ...")

    try:
        long_resp = _get("https://graph.threads.net/access_token", {
            "grant_type": "th_exchange_token",
            "client_secret": app_secret,
            "access_token": short_token,
        })
    except urllib.error.HTTPError as e:
        sys.exit(f"Gagal exchange long-lived (rc={e.code}): {e.read().decode()[:500]}")

    long_token = long_resp["access_token"]
    expires_in = long_resp.get("expires_in", 60 * 24 * 3600)
    expires_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + expires_in))

    try:
        me = _get(f"https://graph.threads.net/v1.0/{threads_user_id}", {
            "fields": "id,username",
            "access_token": long_token,
        })
        username = me.get("username", "?")
    except Exception as e:
        username = f"(gagal verifikasi: {e})"

    _save_fields({
        "THREADS_ACCESS_TOKEN": long_token,
        "THREADS_USER_ID": str(threads_user_id) if threads_user_id else "",
        "THREADS_TOKEN_EXPIRES_UTC": expires_utc,
    })
    print(f"\nOK -- token Threads long-lived tersimpan di {CFG_PATH}.")
    print(f"Berlaku sampai ~{expires_utc} (60 hari) -- kalau lewat, jalankan skrip ini lagi.")
    print(f"\n*** AKUN YG TER-OTORISASI: @{username} *** -- WAJIB sama dgn @clippergogobud,\n"
          f"kalau browser kebetulan masih login akun Threads brand LAIN, token ini salah akun.")


if __name__ == "__main__":
    main()
