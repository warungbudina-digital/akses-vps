#!/usr/bin/env python3
"""meta_graph_api.py -- publish Reel ke FB Page + Instagram brand "Clipper
gogobud" LEWAT Meta Graph API langsung (TANPA browser/CDP sama sekali) --
ARSITEKTUR BEDA dari fb_page_editor.py/ig_page_editor.py (itu browser-
automation gui61-live, dipakai utk EDIT bio/profil, bukan publish konten).
Modul ini dipakai utk PUBLISH VIDEO, jalur independen, TANPA gui61-live/
STB-proxy/Arkose-captcha sama sekali -- cuma HTTPS langsung ke
graph.facebook.com dari hub.

Kredensial: ~/.config/meta-clipper-gogobud/app.env (PAGE_ID, PAGE_ACCESS_TOKEN,
dkk). Diverifikasi live 2026-12-07: token is_valid=true, expires_at=0
(NON-EXPIRING, pola sama spt brand "Go Go Bud"), scope lengkap termasuk
instagram_content_publish+pages_manage_engagement. PAGE_ID di sini
(1479819838537107) BUKAN angka yg sama dgn URL profile.php?id=61595521889739
yg user sebut -- dikonfirmasi lewat instagram_business_account.username=
"clippergogobud" cocok PERSIS, jadi ini brand yg benar, cuma representasi ID
FB yg beda (profile-style id vs classic Graph page id, gotcha Meta Pages
unification, BUKAN akun lain).

FB Reels (video_reels, resumable, upload biner LANGSUNG -- TIDAK butuh
video_url publik): start -> upload_binary -> finish(video_state=DRAFT) utk
staged, lalu finish ULANG(video_state=PUBLISHED) tanpa upload ulang utk
approve -- pola ini BELUM pernah diuji live, finish-ulang-tanpa-reupload
adalah ASUMSI dari dokumentasi resmi (video_id persisten), SELALU cek
response error eksplisit, jangan percaya 200 OK mentah tanpa field "success".

IG Reels (media + media_publish) BUTUH video_url publik HTTPS yg bisa di-
fetch Meta -- job-10 videonya cuma ada lokal di hub, BELUM ada hosting
publik utk ini, jadi fungsi ig_* di sini SIAP PAKAI tapi caller (social_
publish_meta.py) belum punya cara kirim video_url nyata sampai ada
keputusan hosting."""
import json
import os
import urllib.parse
import urllib.request
import urllib.error

CFG_PATH = os.path.expanduser("~/.config/meta-clipper-gogobud/app.env")
GRAPH = "https://graph.facebook.com/v21.0"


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


def _page():
    env = _load_env()
    return env["PAGE_ID"], env["PAGE_ACCESS_TOKEN"]


def _get(url, params):
    qs = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{url}?{qs}", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return True, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return False, _safe_json(e.read())


def _post(url, params):
    body = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return True, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return False, _safe_json(e.read())


def _safe_json(raw):
    try:
        return json.loads(raw)
    except Exception:
        return {"raw": raw.decode(errors="replace")[:500]}


def ig_user_id():
    """Ambil instagram_business_account.id milik Page ini (dicek live 7/12 =
    17841431702819789, username clippergogobud) -- query ulang tiap panggil
    drpd hardcode, biar aman kalau IG dilepas/dipasang ulang."""
    page_id, token = _page()
    ok, data = _get(f"{GRAPH}/{page_id}", {
        "fields": "instagram_business_account{id,username}",
        "access_token": token,
    })
    if not ok:
        return None, f"gagal ambil IG account: {data}"
    iba = data.get("instagram_business_account")
    if not iba:
        return None, "Page ini TAK punya instagram_business_account terhubung"
    return iba["id"], None


# ---------------------------------------------------------------- FB Reels --

def fb_reel_upload(video_path, description, video_state="DRAFT"):
    """Upload video sbg FB Page Reel. video_state DRAFT=staged (default, cocok
    pola staged+approve), PUBLISHED=langsung publik (jangan dipakai kecuali
    approve() tak bisa flip-tanpa-reupload -- lihat docstring modul)."""
    page_id, token = _page()
    size = os.path.getsize(video_path)

    ok, data = _post(f"{GRAPH}/{page_id}/video_reels", {
        "upload_phase": "start",
        "access_token": token,
    })
    if not ok or "video_id" not in data or "upload_url" not in data:
        return {"ok": False, "error": f"start gagal: {data}"}
    video_id = data["video_id"]
    upload_url = data["upload_url"]

    with open(video_path, "rb") as f:
        video_bytes = f.read()
    put_req = urllib.request.Request(
        upload_url, data=video_bytes, method="POST",
        headers={
            "Authorization": f"OAuth {token}",
            "offset": "0",
            "file_size": str(size),
        },
    )
    try:
        with urllib.request.urlopen(put_req, timeout=1800) as resp:
            up_result = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"upload byte gagal (rc={e.code}): {e.read().decode()[:500]}",
                "video_id": video_id}
    if not up_result.get("success"):
        return {"ok": False, "error": f"upload byte balas tanpa success: {up_result}", "video_id": video_id}

    ok2, fin = _post(f"{GRAPH}/{page_id}/video_reels", {
        "upload_phase": "finish",
        "video_id": video_id,
        "video_state": video_state,
        "description": description,
        "access_token": token,
    })
    if not ok2 or not fin.get("success"):
        return {"ok": False, "error": f"finish gagal: {fin}", "video_id": video_id}
    return {"ok": True, "video_id": video_id, "video_state": video_state}


def fb_video_upload(video_path, title, description):
    """(2026-12-17) Post video BIASA ke Page (BUKAN Reel) -- endpoint
    /{page_id}/videos. Dipakai krn FB Reels API keras batas 3-90dtk (cek
    resmi developers.facebook.com/documentation/video-api/guides/reels-
    publishing), sementara video job-X ini 162-432dtk landscape 1920x1080 --
    produk yg benar utk ini ya video Page biasa, bukan Reel. Multipart/
    form-data (field 'source'), single-shot (bukan resumable chunked) --
    file kita <=157MB, pola sama spt fb_reel_upload yg sudah terbukti jalan
    di skala serupa (PUT 1x, timeout besar), JANGAN dianggap setara resumable
    upload resmi Meta (itu utk file >1GB/koneksi lambat, belum perlu di sini)."""
    page_id, token = _page()
    boundary = "----metaGraphBoundary" + os.urandom(8).hex()
    with open(video_path, "rb") as f:
        video_bytes = f.read()

    def _field(name, value):
        return (f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n").encode()

    body = b"".join([
        _field("access_token", token),
        _field("title", title or ""),
        _field("description", description),
        (f"--{boundary}\r\n"
         f'Content-Disposition: form-data; name="source"; filename="{os.path.basename(video_path)}"\r\n'
         f"Content-Type: video/mp4\r\n\r\n").encode(),
        video_bytes,
        f"\r\n--{boundary}--\r\n".encode(),
    ])

    req = urllib.request.Request(
        f"{GRAPH}/{page_id}/videos", data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=1800) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": _safe_json(e.read())}
    if "id" not in data:
        return {"ok": False, "error": f"upload balas tanpa id: {data}"}
    return {"ok": True, "video_id": data["id"]}


def fb_video_status(video_id):
    """Cek status processing video Page biasa -- field 'status' (struktur
    beda dari Reels' publishing_phase, JANGAN disamakan -- selalu print
    mentah dan baca manual, jangan asumsikan sub-field tanpa verifikasi)."""
    _, token = _page()
    ok, data = _get(f"{GRAPH}/{video_id}", {
        "fields": "status,permalink_url",
        "access_token": token,
    })
    if not ok:
        return {"ok": False, "error": data}
    return {"ok": True, "status": data.get("status"), "permalink_url": data.get("permalink_url")}


def fb_reel_delete(video_id):
    """Hapus video/Reel -- DELETE node standar Graph API (terdokumentasi utk
    SEMUA tipe video object, bukan asumsi spt fb_reel_set_state). Dipakai sbg
    satu-satunya cara 'batalkan' yg terpercaya krn flip DRAFT<->PUBLISHED
    terbukti tak bekerja -- ini permanen (video hilang, BUKAN kembali draft)."""
    _, token = _page()
    ok, data = _post(f"{GRAPH}/{video_id}", {
        "method": "delete",
        "access_token": token,
    })
    if not ok:
        return {"ok": False, "error": data}
    return {"ok": True, "result": data}


def fb_reel_status(video_id):
    page_id, token = _page()
    ok, data = _get(f"{GRAPH}/{video_id}", {
        "fields": "status",
        "access_token": token,
    })
    if not ok:
        return {"ok": False, "error": data}
    return {"ok": True, "status": data.get("status")}


def fb_reel_set_state(video_id, video_state):
    """⚠️ KONFIRMASI LIVE 2026-12-07: flip DRAFT->PUBLISHED video_id yg SUDAH
    di-finish TIDAK BEKERJA -- 2 cara dicoba, DUA-DUANYA fake-success:
    (1) panggil ULANG upload_phase=finish video_id sama -> Graph API balas
        ERROR eksplisit code 6000 "Video Upload Is Missing" (BUKAN success,
        setidaknya ini jujur).
    (2) POST langsung /{video_id} {video_state:PUBLISHED} -> balas
        {"success":true} TAPI status.publishing_phase.publish_status TETAP
        "draft" setelahnya (diverifikasi via GET ulang) -- pola PERSIS
        "kegagalan menyamar sukses" yg sudah dicatat proyek ini berkali-kali.
    Dokumentasi resmi Meta TIDAK menyebutkan cara publish ulang video DRAFT
    yg sudah di-finish. KESIMPULAN: video_state WAJIB diputuskan SAAT upload
    pertama (lihat fb_reel_upload video_state=PUBLISHED langsung utk video
    baru) -- fungsi ini DIPERTAHANKAN cuma utk referensi/kalau Meta
    memperbaiki ini nanti, JANGAN dipanggil dari alur normal."""
    page_id, token = _page()
    ok, fin = _post(f"{GRAPH}/{page_id}/video_reels", {
        "upload_phase": "finish",
        "video_id": video_id,
        "video_state": video_state,
        "access_token": token,
    })
    if not ok or not fin.get("success"):
        return {"ok": False, "error": fin}
    return {"ok": True, "video_state": video_state, "warning":
             "Meta balas success:true tapi TERBUKTI TAK mengubah state nyata -- "
             "WAJIB verifikasi ulang via fb_reel_status(), jangan percaya field ini."}


# ---------------------------------------------------------------- IG Reels --

def ig_create_container(video_url, caption):
    """BUTUH video_url publik HTTPS yg bisa di-fetch Meta -- BUKAN path lokal.
    Container ini otomatis 'staged' (belum publik) sampai ig_publish()
    dipanggil terpisah -- selaras pola staged+approve tanpa perlu status
    draft eksplisit spt FB."""
    ig_id, err = ig_user_id()
    if err:
        return {"ok": False, "error": err}
    _, token = _page()
    ok, data = _post(f"{GRAPH}/{ig_id}/media", {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "access_token": token,
    })
    if not ok or "id" not in data:
        return {"ok": False, "error": f"create container gagal: {data}"}
    return {"ok": True, "creation_id": data["id"]}


def ig_container_status(creation_id):
    _, token = _page()
    ok, data = _get(f"{GRAPH}/{creation_id}", {
        "fields": "status_code,status",
        "access_token": token,
    })
    if not ok:
        return {"ok": False, "error": data}
    return {"ok": True, "status_code": data.get("status_code"), "status": data.get("status")}


def ig_publish(creation_id):
    """Publish NYATA -- panggil ini hanya setelah status_code=FINISHED."""
    ig_id, err = ig_user_id()
    if err:
        return {"ok": False, "error": err}
    _, token = _page()
    ok, data = _post(f"{GRAPH}/{ig_id}/media_publish", {
        "creation_id": creation_id,
        "access_token": token,
    })
    if not ok or "id" not in data:
        return {"ok": False, "error": f"publish gagal: {data}"}
    return {"ok": True, "media_id": data["id"]}
