#!/usr/bin/env python3
"""tiktok_api_clipper.py -- TikTok Content Posting API (Direct Post), app
"Clipper gogobud Publisher". Reuse access_token dari reauth_tiktok_clipper.py
(~/.config/tiktok-dev-clipper/token.json) -- jalankan reauth dulu (authurl ->
login manual -> token <code>) sebelum modul ini bisa dipakai.

Upload pakai FILE_UPLOAD (kirim biner langsung), BUKAN PULL_FROM_URL --
PULL_FROM_URL butuh verifikasi domain TERPISAH ("Verify domains" di tab
Content Posting API, beda dari verifikasi Terms/Privacy URL yang sudah
dikerjakan) yang belum kita lakukan.

SELAMA app masih Draft/belum lolos App Review ("unaudited client"): TikTok
TIDAK membatasi privacy_level API-nya sendiri (creator_info() tetap bisa
balikin PUBLIC_TO_EVERYONE sbg opsi) -- constraint sebenarnya di level
AKUN: init_direct_post gagal dgn error
"unaudited_client_can_only_post_to_private_accounts" KECUALI akun TikTok
target (di sini @clipper_gogobud) sendiri sudah diset "Akun privat" di
Setelan > Privasi > Visibilitas (dikonfirmasi live 2026-12-08, selector
input[name="private_account_item"]). privacy_level SELF_ONLY dipakai di
sini sbg pilihan aman tambahan, BUKAN satu-satunya yg diterima API.

Alur pemakaian:
  1. creator_info()                              -- cek privacy_level valid + batas durasi
  2. init_direct_post(video_path, title, ...)     -- balikin publish_id + upload_url
  3. upload_video(upload_url, video_path, ...)    -- PUT biner ke upload_url
  4. status_fetch(publish_id)                     -- poll sampai status PUBLISH_COMPLETE/FAILED
"""
import json
import os
import urllib.request
import urllib.error

CFG = os.path.expanduser("~/.config/tiktok-dev-clipper")
# TIKTOK_CLIPPER_SANDBOX=1 -- pakai token_sandbox.json (dari reauth_tiktok_clipper.py --sandbox),
# WAJIB selama app masih Draft/belum lolos App Review (lihat docstring modul ini).
TOK = os.path.join(CFG, "token_sandbox.json" if os.environ.get("TIKTOK_CLIPPER_SANDBOX") else "token.json")
API = "https://open.tiktokapis.com/v2"


def _token():
    return json.load(open(TOK))["access_token"]


def _post_json(path, body):
    req = urllib.request.Request(
        API + path, data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + _token(),
                 "Content-Type": "application/json; charset=UTF-8"},
        method="POST")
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


def creator_info():
    ok, data = _post_json("/post/publish/creator_info/query/", {})
    if not ok:
        return {"ok": False, "error": data}
    d = data.get("data", {})
    return {"ok": True, "privacy_options": d.get("privacy_level_options"),
            "max_duration_sec": d.get("max_video_post_duration_sec"),
            "nickname": d.get("creator_nickname")}


def init_direct_post(video_path, title, privacy_level="SELF_ONLY",
                      disable_comment=False, disable_duet=False, disable_stitch=False):
    """privacy_level default SELF_ONLY -- satu-satunya yang diizinkan selama
    app belum lolos App Review (Sandbox/Draft). Cek creator_info() dulu kalau
    ragu opsi mana yang valid utk akun ini saat ini."""
    size = os.path.getsize(video_path)
    chunk_size = size if size <= 64 * 1024 * 1024 else 10 * 1024 * 1024
    total_chunks = 1 if size <= 64 * 1024 * 1024 else -(-size // chunk_size)
    body = {
        "post_info": {
            "title": title[:2200],
            "privacy_level": privacy_level,
            "disable_comment": disable_comment,
            "disable_duet": disable_duet,
            "disable_stitch": disable_stitch,
        },
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": size,
            "chunk_size": chunk_size,
            "total_chunk_count": total_chunks,
        },
    }
    ok, data = _post_json("/post/publish/video/init/", body)
    if not ok or "data" not in data or not data["data"].get("publish_id"):
        return {"ok": False, "error": data}
    d = data["data"]
    return {"ok": True, "publish_id": d["publish_id"], "upload_url": d["upload_url"],
            "chunk_size": chunk_size, "total_chunks": total_chunks, "video_size": size}


def upload_video(upload_url, video_path, video_size, chunk_size, total_chunks):
    with open(video_path, "rb") as f:
        raw = f.read()
    for i in range(total_chunks):
        start = i * chunk_size
        end = min(start + chunk_size, video_size) - 1
        req = urllib.request.Request(
            upload_url, data=raw[start:end + 1], method="PUT",
            headers={"Content-Type": "video/mp4",
                     "Content-Range": f"bytes {start}-{end}/{video_size}"})
        try:
            with urllib.request.urlopen(req, timeout=120):
                pass
        except urllib.error.HTTPError as e:
            return {"ok": False, "error": f"chunk {i} gagal HTTP {e.code}: "
                                           f"{e.read()[:300].decode(errors='replace')}"}
    return {"ok": True}


def status_fetch(publish_id):
    ok, data = _post_json("/post/publish/status/fetch/", {"publish_id": publish_id})
    if not ok:
        return {"ok": False, "error": data}
    d = data.get("data", {})
    return {"ok": True, "status": d.get("status"), "fail_reason": d.get("fail_reason"),
            "publicaly_available_post_id": d.get("publicaly_available_post_id")}
