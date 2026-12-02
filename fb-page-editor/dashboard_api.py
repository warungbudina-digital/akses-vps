#!/usr/bin/env python3
"""dashboard_api.py -- backend MINIMAL utk browser-gui.obc-crypto.com/input{fb,ig,yt}.html.

Jembatan web -> values*.json dipakai fb_page_editor.py/ig_page_editor.py (isi kolom
Page/profil Clipper gogobud lewat gui61-live) + youtube_api_editor.py (panggilan
LANGSUNG ke YouTube Data API, tanpa browser). Pola file ini SENGAJA disalin dari
~/akses-vps/viral-pipeline/dashboard_api.py (http.server polos, bind ke gateway
docker 172.19.0.1, token Bearer dari ~/.config/<nama>/credentials.env) --
jangan duplikasi pola baru, ikuti yang sudah ada.

(22/11) Diperluas dari fb-only jadi 3 editor:
  - /api/fb-editor/*  -> fields_map.json    + values.json    + fb_page_editor.py
  - /api/ig-editor/*  -> fields_map_ig.json + values_ig.json + ig_page_editor.py
    (keduanya browser-automation gui61-live, bentuknya SAMA persis -- schema/
    dry-run/run di-generalize lewat EDITORS dict + dict param, bukan 2x salin logic)
  - /api/yt-editor/*  -> youtube_api_editor.py (ARSITEKTUR BEDA: panggilan API
    langsung pakai OAuth token tersimpan, TANPA browser/screenshot sama sekali --
    title channel read-only, lihat docstring youtube_api_editor.py kenapa)

(27/11) Diperluas lagi +1 editor browser-automation, platform/akun BEDA dari
Clipper gogobud (ini akun TikTok Yuni, warungbudina@gmail.com):
  - /api/tiktok-editor/* -> fields_map_tiktok.json + values_tiktok.json +
    tiktok_page_editor.py (sama pola dgn fb/ig). Scope SENGAJA cuma field 'bio'
    (bukan foto/username/nama) -- lihat fields_map_tiktok.json._tentang.

Schema-driven (fb/ig): GET /api/<platform>-editor/schema baca fields_map[_ig].json
(form_type, form_order, label per field) -- jadi field baru yg ditambah ke file itu
OTOMATIS muncul di dashboard, tanpa ubah HTML/JS.

(2026-11-21) Selain /values dan /dry-run, ada /run yang BENAR-BENAR menjalankan
--yes (tulis sungguhan). Ini sengaja dibuat SETELAH user melihat dry-run jalan &
memutuskan sendiri mau tombol eksekusi juga di web -- bukan keputusan sepihak
Claude. Pengaman yang tetap ada: token Bearer wajib (sama seperti endpoint lain),
tiap panggilan /run dicatat ke journal dgn field yg diminta, dan frontend
(input*.html) WAJIB tampilkan confirm() dialog berisi field+isi yg akan disimpan
sebelum kirim request -- jangan hapus confirm() itu kalau ubah HTML.

Jalan di 172.19.0.1:<PORT> (gateway docker akses-vps_app-net), TIDAK
reachable dari luar host sama sekali -- nginx (37-browser-gui.conf) yang
reverse-proxy /api/{fb,ig,yt}-editor/ ke sini.

Env: FB_DASHBOARD_API_BIND (default 172.19.0.1), FB_DASHBOARD_API_PORT (default 8099).
"""
import base64
import json
import os
import re
import subprocess
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import youtube_api_editor

HERE = os.path.dirname(os.path.abspath(__file__))
UPLOADS_DIR = os.path.join(HERE, "uploads")
SCREENSHOT_DIR = os.path.join(HERE, "screenshots")

# EDITORS: satu-satunya tempat menambah platform baru bertipe browser-automation
# (schema/dry-run/run SAMA bentuknya, cuma beda file peta/isi/runner).
EDITORS = {
    "fb": {
        "fields_map": os.path.join(HERE, "fields_map.json"),
        "values": os.path.join(HERE, "values.json"),
        "runner": os.path.join(HERE, "fb_page_editor.py"),
    },
    "ig": {
        "fields_map": os.path.join(HERE, "fields_map_ig.json"),
        "values": os.path.join(HERE, "values_ig.json"),
        "runner": os.path.join(HERE, "ig_page_editor.py"),
    },
    "tiktok": {
        "fields_map": os.path.join(HERE, "fields_map_tiktok.json"),
        "values": os.path.join(HERE, "values_tiktok.json"),
        "runner": os.path.join(HERE, "tiktok_page_editor.py"),
    },
}
VALUES_PATH_YT = os.path.join(HERE, "values_yt.json")

TOKEN_FILE = os.path.expanduser("~/.config/fb-dashboard/credentials.env")
BIND = os.getenv("FB_DASHBOARD_API_BIND", "172.19.0.1")
PORT = int(os.getenv("FB_DASHBOARD_API_PORT", "8099"))

EDITOR_PATH_RE = re.compile(r"^/api/(fb|ig|yt|tiktok)-editor/(.*)$")


def log(*a):
    print("[fb-dashboard-api]", *a, file=sys.stderr, flush=True)


def load_token():
    try:
        with open(TOKEN_FILE) as f:
            for line in f:
                line = line.strip()
                if line.startswith("DASHBOARD_TOKEN="):
                    return line.split("=", 1)[1].strip()
    except FileNotFoundError:
        pass
    return None


TOKEN = load_token()


def load_fields_map(editor):
    with open(EDITORS[editor]["fields_map"]) as f:
        return json.load(f)


def load_values(path):
    if not os.path.isfile(path):
        return {}
    with open(path) as f:
        return json.load(f)


def save_values(path, values):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(values, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def build_schema(editor):
    fmap = load_fields_map(editor)
    values = load_values(EDITORS[editor]["values"])
    items = []
    for key, spec in fmap.get("fields", {}).items():
        current = values.get(key, "")
        # untuk field file, jangan kirim path lokal server sbg "current" ke browser
        # (bukan rahasia, tapi tak berguna buat ditampilkan) -- kirim basename saja.
        if spec.get("form_type") == "file" and current:
            current = os.path.basename(current)
        items.append({
            "key": key,
            "label": spec.get("label", key),
            "type": spec.get("form_type", "text"),
            "order": spec.get("form_order", 99),
            "current": current,
        })
    items.sort(key=lambda x: x["order"])
    return items


def save_upload(key, filename, b64data):
    os.makedirs(UPLOADS_DIR, exist_ok=True)
    safe_name = f"{int(time.time())}-{uuid.uuid4().hex[:8]}-{os.path.basename(filename)}"
    path = os.path.join(UPLOADS_DIR, safe_name)
    with open(path, "wb") as f:
        f.write(base64.b64decode(b64data))
    return path


def run_field(editor, field, do_write=False):
    runner = EDITORS[editor]["runner"]
    before = set(os.listdir(SCREENSHOT_DIR)) if os.path.isdir(SCREENSHOT_DIR) else set()
    cmd = [sys.executable, runner, "--field", field]
    if do_write:
        cmd.append("--yes")
    proc = subprocess.run(
        cmd,
        cwd=HERE, capture_output=True, text=True, timeout=90,
    )
    after = set(os.listdir(SCREENSHOT_DIR)) if os.path.isdir(SCREENSHOT_DIR) else set()
    new_shots = sorted(after - before)
    shots = []
    for name in new_shots:
        p = os.path.join(SCREENSHOT_DIR, name)
        with open(p, "rb") as f:
            shots.append({"name": name, "b64": base64.b64encode(f.read()).decode()})
    return {
        "ok": proc.returncode == 0,
        "log": (proc.stdout + proc.stderr)[-4000:],
        "screenshots": shots,
    }


def build_schema_yt():
    channel, err = youtube_api_editor.get_channel()
    draft = load_values(VALUES_PATH_YT)
    title_current = channel["brandingSettings"]["channel"].get("title", "") if channel else ""
    live_desc = channel["brandingSettings"]["channel"].get("description", "") if channel else ""
    banner_current = os.path.basename(draft.get("banner", "")) if draft.get("banner") else ""
    return [
        {
            "key": "title",
            "label": "Judul channel (read-only -- ganti manual di YouTube Studio, API Google tidak mengizinkan ubah judul)",
            "type": "text",
            "order": 1,
            "current": title_current,
            "readonly": True,
        },
        {
            "key": "description",
            "label": "Deskripsi channel",
            "type": "textarea",
            "order": 2,
            "current": draft.get("description", live_desc),
        },
        {
            "key": "banner",
            "label": "Banner channel (2048x1152px disarankan)",
            "type": "file",
            "order": 3,
            "current": banner_current,
        },
    ], err


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log(self.address_string(), fmt % args)

    def _send_json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authed(self):
        if TOKEN is None:
            return False
        auth = self.headers.get("Authorization", "")
        return auth == f"Bearer {TOKEN}"

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/fb-editor/health":
            return self._send_json(200, {"ok": True})
        if not self._authed():
            return self._send_json(401, {"ok": False, "error": "token salah/belum diisi"})

        m = EDITOR_PATH_RE.match(path)
        if not m:
            return self._send_json(404, {"ok": False, "error": "not found"})
        editor, action = m.group(1), m.group(2)

        if action == "schema":
            try:
                if editor == "yt":
                    fields, err = build_schema_yt()
                    if err:
                        return self._send_json(200, {"ok": True, "fields": fields, "warning": err})
                    return self._send_json(200, {"ok": True, "fields": fields})
                return self._send_json(200, {"ok": True, "fields": build_schema(editor)})
            except Exception as e:
                return self._send_json(500, {"ok": False, "error": str(e)})
        return self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if not self._authed():
            return self._send_json(401, {"ok": False, "error": "token salah/belum diisi"})
        try:
            body = self._read_json_body()
        except Exception as e:
            return self._send_json(400, {"ok": False, "error": f"body JSON tak valid: {e}"})

        m = EDITOR_PATH_RE.match(path)
        if not m:
            return self._send_json(404, {"ok": False, "error": "not found"})
        editor, action = m.group(1), m.group(2)

        if editor == "yt":
            return self._handle_yt_post(action, body)
        if editor in EDITORS:
            return self._handle_browser_editor_post(editor, action, body)
        return self._send_json(404, {"ok": False, "error": "not found"})

    def _handle_browser_editor_post(self, editor, action, body):
        if action == "values":
            try:
                fmap = load_fields_map(editor)
                values_path = EDITORS[editor]["values"]
                values = load_values(values_path)
                for key, spec in fmap.get("fields", {}).items():
                    if spec.get("form_type") == "file":
                        b64key, namekey = f"{key}_b64", f"{key}_filename"
                        if body.get(b64key):
                            values[key] = save_upload(key, body.get(namekey, key), body[b64key])
                    elif key in body:
                        values[key] = body[key]
                save_values(values_path, values)
                return self._send_json(200, {"ok": True, "saved": list(values.keys())})
            except Exception as e:
                return self._send_json(500, {"ok": False, "error": str(e)})

        if action in ("dry-run", "run"):
            field = body.get("field")
            if not field:
                return self._send_json(400, {"ok": False, "error": "field wajib diisi"})
            do_write = action == "run"
            if do_write:
                log(f"EKSEKUSI NYATA diminta utk editor={editor!r} field={field!r} dari {self.address_string()}")
            try:
                return self._send_json(200, run_field(editor, field, do_write=do_write))
            except subprocess.TimeoutExpired:
                return self._send_json(504, {"ok": False, "error": "timeout menjalankan (>90s)"})
            except Exception as e:
                return self._send_json(500, {"ok": False, "error": str(e)})

        return self._send_json(404, {"ok": False, "error": "not found"})

    def _handle_yt_post(self, action, body):
        if action == "values":
            try:
                values = load_values(VALUES_PATH_YT)
                if "description" in body:
                    values["description"] = body["description"]
                if body.get("banner_b64"):
                    values["banner"] = save_upload("banner", body.get("banner_filename", "banner"), body["banner_b64"])
                save_values(VALUES_PATH_YT, values)
                return self._send_json(200, {"ok": True, "saved": list(values.keys())})
            except Exception as e:
                return self._send_json(500, {"ok": False, "error": str(e)})

        if action == "run":
            # TULIS NYATA ke YouTube (langsung panggil API, tanpa browser). Title
            # SENGAJA tak pernah dikirim -- lihat docstring youtube_api_editor.py.
            log(f"EKSEKUSI NYATA diminta utk editor='yt' dari {self.address_string()}")
            try:
                values = load_values(VALUES_PATH_YT)
                res = youtube_api_editor.update_branding(
                    description=values.get("description"),
                    banner_path=values.get("banner") or None,
                )
                return self._send_json(200, res)
            except Exception as e:
                return self._send_json(500, {"ok": False, "error": str(e)})

        return self._send_json(404, {"ok": False, "error": "not found"})


def main():
    if TOKEN is None:
        log(f"PERINGATAN: token tidak ada di {TOKEN_FILE} -- semua request tulis akan ditolak 401.")
    server = ThreadingHTTPServer((BIND, PORT), Handler)
    log(f"listening on {BIND}:{PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
