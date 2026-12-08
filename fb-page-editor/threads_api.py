#!/usr/bin/env python3
"""threads_api.py -- publish ke Threads @clippergogobud lewat Threads API
resmi (graph.threads.net), TERPISAH TOTAL dari meta_graph_api.py (itu
graph.facebook.com, token beda, OAuth beda -- dikonfirmasi live 2026-12-07
token FB/IG DITOLAK MENTAH oleh graph.threads.net).

Kredensial: ~/.config/meta-clipper-gogobud/app.env, field THREADS_ACCESS_
TOKEN/THREADS_USER_ID (dibuat via reauth_threads.py, token long-lived
60 hari). Pola staged+approve SAMA (container dibuat dulu -- otomatis
belum publik -- publish terpisah via threads_publish), identik pola
ig_create_container/ig_publish di meta_graph_api.py.

Video spec (dikonfirmasi 2026-12-07 via dokumentasi resmi): maks 300
detik (5 menit) & 1GB -- job-10 full (34 menit) TAK muat, WAJIB pakai
klip pendek yg sudah dipotong utk IG (job-10-clip1/2.mp4, sudah < 106s)."""
import json
import os
import urllib.parse
import urllib.request
import urllib.error

CFG_PATH = os.path.expanduser("~/.config/meta-clipper-gogobud/app.env")
GRAPH = "https://graph.threads.net/v1.0"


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


def _creds():
    env = _load_env()
    return env["THREADS_USER_ID"], env["THREADS_ACCESS_TOKEN"]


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


def create_container(text, video_url=None, media_type="TEXT"):
    """media_type TEXT (caption saja) atau VIDEO (video_url WAJIB, publik
    HTTPS, Threads nge-curl sendiri -- reuse stage_for_ig() punya
    social_publish_meta.py, fungsinya generik bukan khusus IG). Container
    BELUM publik sampai publish() dipanggil terpisah."""
    user_id, token = _creds()
    params = {"text": text, "access_token": token}
    if media_type == "VIDEO":
        if not video_url:
            return {"ok": False, "error": "media_type=VIDEO butuh video_url"}
        params["media_type"] = "VIDEO"
        params["video_url"] = video_url
    else:
        params["media_type"] = "TEXT"
    ok, data = _post(f"{GRAPH}/{user_id}/threads", params)
    if not ok or "id" not in data:
        return {"ok": False, "error": f"create gagal: {data}"}
    return {"ok": True, "creation_id": data["id"]}


def container_status(creation_id):
    _, token = _creds()
    ok, data = _get(f"{GRAPH}/{creation_id}", {
        "fields": "status,error_message",
        "access_token": token,
    })
    if not ok:
        return {"ok": False, "error": data}
    return {"ok": True, "status": data.get("status"), "error_message": data.get("error_message")}


def publish(creation_id):
    """Publish NYATA -- panggil hanya setelah status container FINISHED."""
    user_id, token = _creds()
    ok, data = _post(f"{GRAPH}/{user_id}/threads_publish", {
        "creation_id": creation_id,
        "access_token": token,
    })
    if not ok or "id" not in data:
        return {"ok": False, "error": f"publish gagal: {data}"}
    return {"ok": True, "media_id": data["id"]}


def get_permalink(media_id):
    _, token = _creds()
    ok, data = _get(f"{GRAPH}/{media_id}", {
        "fields": "permalink",
        "access_token": token,
    })
    if not ok:
        return {"ok": False, "error": data}
    return {"ok": True, "permalink": data.get("permalink")}
