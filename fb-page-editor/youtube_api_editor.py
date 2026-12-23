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


def upload_video(video_path, title, description, tags=None, privacy_status="private",
                  category_id="22"):
    """(2026-12-07) Resumable upload videos.insert -- TANPA google-api-python-client
    (tak terpasang di hub, no pip), murni urllib spt sisa modul ini. Upload SATU PUT
    penuh, TAPI body di-stream langsung dari file (file object, bukan bytes) --
    (2026-12-23) fix WAJIB sebelum file VN export job-31 (1,28GB): hub cuma 1,9GB
    RAM/~900MB available, `f.read()` penuh dulu bisa OOM proses lain (servis remotion
    nol auto-restart). http.client native bisa kirim file-like object (baca+kirim per
    blok), TANPA perlu chunked upload resumable byte-range manual. Kalau network putus
    di tengah, --upload diulang dari nol (initiate baru), BUKAN resume byte-range (itu
    kompleksitas tak perlu utk skala ini).

    privacy_status DEFAULT 'private' (STAGED, cocok pola premiere_pipeline.py scan->
    stage->approve) -- caller (social_publish_youtube.py) yg naikkan ke 'public' lewat
    set_privacy() SETELAH approve manual, bukan modul ini yg putuskan kapan publik."""
    access_token = _fresh_access_token()
    size = os.path.getsize(video_path)

    snippet = {"title": title, "description": description, "categoryId": category_id}
    if tags:
        snippet["tags"] = tags
    meta = json.dumps({"snippet": snippet, "status": {"privacyStatus": privacy_status}}).encode()

    init_req = urllib.request.Request(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        data=meta, method="POST",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(size),
        },
    )
    try:
        with urllib.request.urlopen(init_req, timeout=30) as resp:
            upload_url = resp.headers.get("Location")
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"initiate gagal (rc={e.code}): {e.read().decode()[:500]}"}
    if not upload_url:
        return {"ok": False, "error": "initiate sukses tapi header Location kosong"}

    timeout = max(1800, size // (512 * 1024))  # asumsi floor 512KB/dtk, jgn putus prematur file besar
    with open(video_path, "rb") as f:
        put_req = urllib.request.Request(
            upload_url, data=f, method="PUT",
            headers={"Content-Type": "video/mp4", "Content-Length": str(size)},
        )
        try:
            with urllib.request.urlopen(put_req, timeout=timeout) as resp:
                result = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return {"ok": False, "error": f"upload byte gagal (rc={e.code}): {e.read().decode()[:500]}"}
    return {"ok": True, "video_id": result["id"], "result": result}


def set_thumbnail(video_id, image_path):
    """(2026-12-17) Upload thumbnail custom videoId (thumbnails.set) -- dipanggil
    premiere_pipeline.py SETELAH upload_video() sukses, pakai video_id yg baru
    didapat. Butuh channel berstatus 'verified phone' (YouTube Studio) atau
    thumbnail custom DITOLAK -- kalau gagal, cek dulu status verifikasi channel
    sebelum curiga bug kode ini. content_type ditebak dari ekstensi file
    (jpeg/png), bukan file lain -- YouTube cuma terima JPEG/PNG/GIF/BMP."""
    ext = os.path.splitext(image_path)[1].lower()
    content_type = {".png": "image/png", ".gif": "image/gif", ".bmp": "image/bmp"}.get(ext, "image/jpeg")
    access_token = _fresh_access_token()
    with open(image_path, "rb") as f:
        img_bytes = f.read()
    ok, res = _api(
        "POST",
        f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={video_id}",
        access_token, body=img_bytes, content_type=content_type,
    )
    if not ok:
        return {"ok": False, "error": res}
    return {"ok": True, "result": res}


def set_privacy(video_id, privacy_status):
    """Langkah 'approve' -- PATCH privacyStatus video yg SUDAH di-upload sbg
    'private' (lihat upload_video). Tak sentuh field lain (title/description
    tak dikirim ulang)."""
    access_token = _fresh_access_token()
    body = json.dumps({"id": video_id, "status": {"privacyStatus": privacy_status}}).encode()
    ok, res = _api(
        "PUT",
        "https://www.googleapis.com/youtube/v3/videos?part=status",
        access_token, body=body, content_type="application/json",
    )
    if not ok:
        return {"ok": False, "error": res}
    return {"ok": True, "result": res}


def delete_video(video_id):
    """Hapus video PERMANEN (DELETE /videos, balas 204 No Content kalau
    sukses -- beda dari _api() yg selalu json.loads(resp.read()), jadi tak
    reuse _api() di sini). Dipakai utk bersihkan video salah (bukan cuma
    privacy=private spt set_privacy -- itu reversibel, ini TIDAK)."""
    access_token = _fresh_access_token()
    req = urllib.request.Request(
        f"https://www.googleapis.com/youtube/v3/videos?id={video_id}",
        method="DELETE",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return {"ok": True, "status": resp.status}
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": {"status": e.code, "body": e.read().decode()}}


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
