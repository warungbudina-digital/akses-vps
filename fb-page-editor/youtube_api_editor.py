#!/usr/bin/env python3
"""youtube_api_editor.py -- bagian YouTube utk dashboard. ARSITEKTUR BEDA dari
fb_page_editor.py/ig_page_editor.py: itu browser-automation lewat gui61-live,
ini panggilan LANGSUNG ke YouTube Data API pakai OAuth token tersimpan, TANPA
browser/CDP sama sekali. Dipakai sbg modul oleh dashboard_api.py.

Kredensial: ~/.config/clawapp810-youtube/{oauth-client.json,token.json} (dibuat
manual 22/11, scope https://www.googleapis.com/auth/youtube).

PENTING (dikonfirmasi live 22/11, lihat https://developers.google.com/youtube/v3/docs/channels/update):
brandingSettings.channel.title TIDAK BISA diubah lewat API sama sekali -- API
balas 200 OK tapi diam2 mengabaikan perubahan judul (bukan error eksplisit).
Jadi modul ini SENGAJA TIDAK PERNAH mengirim field title -- title cuma
ditampilkan di dashboard (read-only, perlu diganti manual di YouTube Studio).
"""
import json
import os
import urllib.parse
import urllib.request
import urllib.error

CFG_DIR = os.path.expanduser("~/.config/clawapp810-youtube")
CLIENT_PATH = os.path.join(CFG_DIR, "oauth-client.json")
TOKEN_PATH = os.path.join(CFG_DIR, "token.json")


def _load_client():
    with open(CLIENT_PATH) as f:
        return json.load(f)["installed"]


def _load_token():
    with open(TOKEN_PATH) as f:
        return json.load(f)


def _fresh_access_token():
    client = _load_client()
    tok = _load_token()
    body = urllib.parse.urlencode({
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "refresh_token": tok["refresh_token"],
        "grant_type": "refresh_token",
    }).encode()
    req = urllib.request.Request(client["token_uri"], data=body, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())["access_token"]


def _api(method, url, access_token, body=None, content_type=None):
    headers = {"Authorization": f"Bearer {access_token}"}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return True, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return False, {"status": e.code, "body": e.read().decode()}


def get_channel():
    """Ambil channel 'mine' (snippet+brandingSettings). None kalau tak ketemu/gagal."""
    try:
        access_token = _fresh_access_token()
    except Exception as e:
        return None, f"gagal refresh access_token: {e}"
    ok, data = _api(
        "GET",
        "https://www.googleapis.com/youtube/v3/channels?part=snippet,brandingSettings,statistics&mine=true",
        access_token,
    )
    if not ok:
        return None, f"API error: {data}"
    items = data.get("items", [])
    if not items:
        return None, "channel tidak ditemukan utk akun ini"
    return items[0], None


def update_branding(description=None, banner_path=None, keywords=None, country=None):
    """Terapkan perubahan nyata ke YouTube. Title TIDAK PERNAH dikirim (lihat
    docstring modul -- itu pembatasan permanen Google, bukan pilihan desain).
    keywords -> brandingSettings.channel.keywords (string, YouTube yg parse jadi tag).
    country -> brandingSettings.channel.country (kode ISO 3166-1 alpha-2, mis. "ID")."""
    access_token = _fresh_access_token()

    banner_url = None
    if banner_path:
        with open(banner_path, "rb") as f:
            img_bytes = f.read()
        ok, res = _api(
            "POST",
            "https://www.googleapis.com/upload/youtube/v3/channelBanners/insert?uploadType=media",
            access_token,
            body=img_bytes,
            content_type="image/png",
        )
        if not ok:
            return {"ok": False, "error": f"upload banner gagal: {res}"}
        banner_url = res.get("url")

    channel, err = get_channel()
    if channel is None:
        return {"ok": False, "error": err}
    channel_id = channel["id"]

    channel_branding = {}
    if description is not None:
        channel_branding["description"] = description
    if keywords is not None:
        channel_branding["keywords"] = keywords
    if country is not None:
        channel_branding["country"] = country
    branding = {}
    if channel_branding:
        branding["channel"] = channel_branding
    if banner_url:
        branding["image"] = {"bannerExternalUrl": banner_url}

    if not branding:
        return {"ok": False, "error": "tidak ada perubahan (description/banner) untuk diterapkan"}

    body = json.dumps({"id": channel_id, "brandingSettings": branding}).encode()
    ok, res = _api(
        "PUT",
        "https://www.googleapis.com/youtube/v3/channels?part=brandingSettings",
        access_token,
        body=body,
        content_type="application/json",
    )
    if not ok:
        return {"ok": False, "error": res}
    return {"ok": True, "result": res}
