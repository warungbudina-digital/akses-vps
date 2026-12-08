#!/usr/bin/env python3
"""
reauth_tiktok_clipper.py -- TikTok Login + Content Posting API, app "Clipper gogobud Publisher".

Terpisah TOTAL dari app "Go Go Bud Publisher" (~/tiktok_oauth.py, ~/.config/tiktok-dev/) --
akun berbeda (@clippergogobud vs @go.go.bud), app TikTok Developer Portal berbeda, Client
Key/Secret berbeda. Kredensial app ini: ~/.config/tiktok-dev-clipper/app.env.

Prasyarat dashboard (developers.tiktok.com -> Manage apps -> app ini):
  - Produk "Login Kit" + "Content Posting API" sudah ditambahkan.
  - Redirect URI Login Kit: https://media.obc-crypto.com/tiktok-clipper-callback.html
  - URL Terms/Privacy/Web sudah diisi + domain media.obc-crypto.com di-verify (DNS TXT).
  - SELAMA app masih Draft/belum lolos App Review: hanya jalur SANDBOX yang bisa dites
    (Content Posting API utk video PUBLIK tidak tersedia di Sandbox -- hanya draft/privat),
    dan akun @clippergogobud WAJIB ditambahkan sebagai "Target user" di Sandbox settings
    (butuh login TikTok manual oleh pemilik akun, bukan oleh skrip ini).

Usage:
  python3 reauth_tiktok_clipper.py authurl        -> cetak URL otorisasi (user buka di browser)
  python3 reauth_tiktok_clipper.py token <code>    -> tukar authorization code jadi access/refresh token
  python3 reauth_tiktok_clipper.py refresh         -> perbarui access token dari refresh_token
  python3 reauth_tiktok_clipper.py whoami          -> cek user info (verifikasi token + akun benar)

Jalankan ini sendiri lewat prefix `!` kalau Anda yang memegang sesi login TikTok --
sesuai gerbang kredensial/live-auth yang sudah disepakati di proyek ini.
"""
import sys, os, json, time, secrets, urllib.parse, urllib.request, urllib.error

CFG = os.path.expanduser("~/.config/tiktok-dev-clipper")
ENV = os.path.join(CFG, "app.env")
REDIRECT = "https://media.obc-crypto.com/tiktok-clipper-callback.html"
SANDBOX = "--sandbox" in sys.argv
TOK = os.path.join(CFG, "token_sandbox.json" if SANDBOX else "token.json")
# Sandbox: Target user BOLEH otorisasi video.publish sebelum App Review (justru itu
# gunanya Sandbox). Production: video.publish TAK diminta sampai app lolos audit --
# TikTok sering tolak scope ini di OAuth kalau app belum lolos, di luar Sandbox.
SCOPES = "user.info.basic,video.upload,video.publish" if SANDBOX else "user.info.basic,video.upload"


def load_env():
    d = {}
    if os.path.exists(ENV):
        for line in open(ENV):
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                d[k.strip()] = v.strip()
    key_field, secret_field = ("SANDBOX_CLIENT_KEY", "SANDBOX_CLIENT_SECRET") if SANDBOX \
        else ("CLIENT_KEY", "CLIENT_SECRET")
    if not d.get(key_field) or not d.get(secret_field):
        import getpass
        print(f"{key_field}/{secret_field} belum ada di {ENV}.")
        d[key_field] = input(f"{key_field} (dari tab {'Sandbox' if SANDBOX else 'Production'} "
                              f"app Clipper gogobud Publisher): ").strip()
        d[secret_field] = getpass.getpass(f"{secret_field}: ").strip()
        save_fields(d)
    return {"CLIENT_KEY": d[key_field], "CLIENT_SECRET": d[secret_field]}


def save_fields(d):
    lines = [f"{k}={v}" for k, v in d.items()]
    with open(ENV, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(ENV, 0o600)


def post_form(url, fields):
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as e:
        return {"_http": e.code, "_body": e.read()[:400].decode("utf-8", "replace")}


def authurl():
    e = load_env()
    state = secrets.token_urlsafe(12)
    with open(os.path.join(CFG, "state.txt"), "w") as f:
        f.write(state)
    params = {"client_key": e["CLIENT_KEY"], "scope": SCOPES,
              "response_type": "code", "redirect_uri": REDIRECT, "state": state}
    print("https://www.tiktok.com/v2/auth/authorize/?" + urllib.parse.urlencode(params))
    print("\n(buka URL di atas di browser TEMPAT @clippergogobud sudah login TikTok)")


def save_token(r):
    r["_saved_at"] = int(time.time())
    json.dump(r, open(TOK, "w"), indent=2)
    os.chmod(TOK, 0o600)


def exchange(code):
    code = code.strip()
    if code.startswith("http"):
        q = urllib.parse.urlparse(code).query
        code = urllib.parse.parse_qs(q).get("code", [code])[0]
    code = code.split("#", 1)[0]
    e = load_env()
    r = post_form("https://open.tiktokapis.com/v2/oauth/token/", {
        "client_key": e["CLIENT_KEY"], "client_secret": e["CLIENT_SECRET"],
        "code": code, "grant_type": "authorization_code", "redirect_uri": REDIRECT})
    if r.get("access_token"):
        save_token(r)
        print("OK token tersimpan. open_id:", r.get("open_id"),
              "| scope:", r.get("scope"), "| expires_in:", r.get("expires_in"))
    else:
        print("ERR:", json.dumps(r))


def refresh():
    e = load_env()
    t = json.load(open(TOK))
    r = post_form("https://open.tiktokapis.com/v2/oauth/token/", {
        "client_key": e["CLIENT_KEY"], "client_secret": e["CLIENT_SECRET"],
        "grant_type": "refresh_token", "refresh_token": t["refresh_token"]})
    if r.get("access_token"):
        save_token(r)
        print("OK refreshed. expires_in:", r.get("expires_in"))
    else:
        print("ERR:", json.dumps(r))


def whoami():
    t = json.load(open(TOK))
    # Field lain (bio_description/follower_count/likes_count/video_count) butuh scope
    # user.info.profile/user.info.stats yang TIDAK kita minta -- field di bawah ini
    # satu-satunya yang valid utk scope user.info.basic (SCOPES di atas).
    url = "https://open.tiktokapis.com/v2/user/info/?fields=open_id,union_id,avatar_url,display_name"
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + t["access_token"]})
    try:
        print(json.dumps(json.load(urllib.request.urlopen(req, timeout=20)), indent=2))
    except urllib.error.HTTPError as e:
        print("ERR", e.code, e.read()[:300].decode("utf-8", "replace"))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "authurl"
    {"authurl": authurl, "token": lambda: exchange(sys.argv[2]),
     "refresh": refresh, "whoami": whoami}.get(cmd, lambda: print(__doc__))()
