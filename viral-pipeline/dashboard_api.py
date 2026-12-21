#!/usr/bin/env python3
"""dashboard_api.py — backend MINIMAL utk pipeline.obc-crypto.com.
Terima POST /api/enqueue {url, category, note} -> insert ke media.video_ingest,
pakai logika SAMA dgn enqueue.py (import langsung, bukan duplikasi regex deteksi
platform). Tujuan: kurasi pribadi (video hasil pilahan user) jadi gampang masuk
antrean lewat browser, tanpa buka SSH/CLI -- job baru memicu run-drain.sh SENDIRI
(fire-and-forget, lihat trigger_drain() di enqueue.py) begitu masuk, TAK lagi
menunggu cron 10mnt (analyzer-pipeline-trigger.sh kini cuma jaring-pengaman,
lihat audit+pemisahan permanen 3/11 di memory project_viral_analyzer.md).

(2026-10-30, permintaan user) GET /api/status -> JSON antrean+hasil TERKINI
(reuse fetch() dari dashboard.py, SQL sama persis -- jangan duplikasi query).
Dipakai index.html (dashboard root "/") utk poll tiap beberapa detik & render
client-side -- dashboard.py (generator HTML statis lama, sekali-jalan sejak
11/8 tak pernah di-regen ulang) KINI SUPERSEDED utk tampilan; fetch()-nya
sendiri masih dipakai live di sini. Cache ringan (TTL 2s) supaya poll
ber-tab-banyak/berbarengan tak membanjiri SSH ke DB-VPS tiap request.
Endpoint ini TAK pakai token (baca-saja, domain sudah di belakang Cloudflare
Access -- pola sama /api/health).

Auth: Bearer token (pola sama persis BROWSER_API_KEY punya browser_enqueue.py)
-- WAJIB utk /api/enqueue (tulis DB) krn domain publik (Cloudflare di depan
pipeline.obc-crypto.com). Token dibaca dari ~/.config/viral-dashboard/credentials.env (600).

Jalan di 172.19.0.1:<PORT> (gateway docker akses-vps_app-net -- SAMA pola dgn
systemd/chrome-vps-tunnel.service: nginx jalan di container, 127.0.0.1 di situ
BUKAN host, jadi backend host harus bind ke gateway bridge biar nginx bisa
reverse-proxy ke sini). TIDAK reachable dari luar host sama sekali.

Env: DASHBOARD_API_PORT (default 8097), DASHBOARD_API_BIND (default 172.19.0.1).
"""
import json, os, re, subprocess, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from enqueue import detect, esc, lit, DBVPS, CATS, LANGS, trigger_drain  # reuse, jangan duplikasi
from dashboard import fetch as fetch_status  # reuse SQL+parse, jangan duplikasi

_status_cache = {"t": 0.0, "data": None}
_STATUS_TTL = 2.0  # detik

BIND = os.getenv("DASHBOARD_API_BIND", "172.19.0.1")
PORT = int(os.getenv("DASHBOARD_API_PORT", "8097"))
TOKEN_FILE = os.path.expanduser("~/.config/viral-dashboard/credentials.env")

# ✅2026-12-21 (permintaan user): upload video lokal -> pipeline, tanpa yt-dlp.
# Cloudflare Free body-size cap proxied = 100MB (dicek API zona obc-crypto.com,
# plan Free) -- browser WAJIB kirim per-chunk, jauh di bawah itu. Tiap chunk
# DI-RELAY LANGSUNG via ssh ke DB-VPS (nol buffer di disk hub -- hub 96% penuh
# saat fitur ini ditulis, lihat memory project_akses_vps_host.md), BUKAN
# ditumpuk lalu di-assemble baru dikirim (itu jg bisa kena timeout nginx/
# Cloudflare utk file besar). orchestrator.py download() punya cabang
# platform=='upload' yg HARDLINK (bukan copy/move) file ini ke job-<id>.ext --
# lihat orchestrator.py utk alasan hardlink (retry-safety: cleanup() hapus
# job-<id>.* di tiap kegagalan, hardlink jaga file asli upload-<session>.*
# tetap utuh utk percobaan ulang).
DBVPS_TOOLS = "~/viral-pipeline"  # SAMA PERSIS orchestrator.py
UPLOAD_EXTS = {"mp4", "mov", "mkv", "webm", "avi", "m4v"}
UPLOAD_CHUNK_MAX_BYTES = 25 * 1024 * 1024  # 20MB dipilih frontend + marjin, bukan 64MB (client_max_body_size global)
SESSION_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")  # bentuk UUIDv4 persis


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


def log(*a):
    print("[dashboard_api]", *a, file=sys.stderr, flush=True)


def insert_url(category, url, note, language=None):
    if category not in CATS:
        return None, f"kategori tak valid (harus salah satu: {sorted(CATS)})"
    if not url.startswith(("http://", "https://")):
        return None, "url harus http/https"
    if language and language not in LANGS:
        return None, f"language tak valid (harus salah satu: {sorted(LANGS)}, atau kosongkan)"
    plat, eid = detect(url)
    note_lit = lit((note or "").strip()[:300])
    sql = ("INSERT INTO media.video_ingest (category,platform,source_url,external_id,enqueued_by,user_notes,language) "
           f"VALUES ('{esc(category)}',{lit(plat)},'{esc(url)}',{lit(eid)},'dashboard',{note_lit},{lit(language)}) "
           "ON CONFLICT (source_url) DO NOTHING RETURNING id;")
    r = subprocess.run(["ssh", DBVPS, "sudo -n -u postgres psql -d scraper -tAq"],
                        input=sql, capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        return None, "DB error: " + r.stderr.strip()[:300]
    ids = [x for x in r.stdout.split() if x.strip().isdigit()]
    if ids:
        jid = int(ids[0])
        trigger_drain()  # fire-and-forget, non-blocking -- lihat enqueue.py
        return jid, None
    return None, "duplikat -- URL ini sudah ada di antrean"


def insert_upload(category, session, note, language=None):
    """Sibling insert_url() utk upload lokal -- source_url = sentinel
    'upload://<session>' (UNIK per session, lolos UNIQUE(source_url) sama
    spt URL asli), platform='upload' (bebas, kolom TEXT nol CHECK constraint
    -- dicek langsung ke skema media.video_ingest). orchestrator.py download()
    baca sentinel ini balik dari job['url'] utk tahu session mana yg dicari
    di DB-VPS."""
    if category not in CATS:
        return None, f"kategori tak valid (harus salah satu: {sorted(CATS)})"
    if language and language not in LANGS:
        return None, f"language tak valid (harus salah satu: {sorted(LANGS)}, atau kosongkan)"
    url = f"upload://{session}"
    note_lit = lit((note or "").strip()[:300])
    sql = ("INSERT INTO media.video_ingest (category,platform,source_url,external_id,enqueued_by,user_notes,language) "
           f"VALUES ('{esc(category)}','upload','{esc(url)}',NULL,'dashboard-upload',{note_lit},{lit(language)}) "
           "ON CONFLICT (source_url) DO NOTHING RETURNING id;")
    r = subprocess.run(["ssh", DBVPS, "sudo -n -u postgres psql -d scraper -tAq"],
                        input=sql, capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        return None, "DB error: " + r.stderr.strip()[:300]
    ids = [x for x in r.stdout.split() if x.strip().isdigit()]
    if ids:
        jid = int(ids[0])
        trigger_drain()
        return jid, None
    return None, "duplikat -- session upload ini sudah pernah dipakai"


def _ssh_db_run(cmd, input_bytes=None, timeout=60):
    return subprocess.run(["ssh", DBVPS, cmd], input=input_bytes, capture_output=True, timeout=timeout)


def upload_chunk(session, index, data):
    """Relay 1 chunk LANGSUNG ke DB-VPS (work/upload-<session>.part, append),
    NOL buffer di disk hub (akses-vps 96% penuh saat ditulis -- lihat memory
    project_akses_vps_host.md). Idempoten: server lacak index BERIKUTNYA yg
    diharapkan (work/upload-<session>.meta, 1 angka) -- chunk yg SAMA dikirim
    ulang (retry jaringan) dibalas sukses TANPA nambah dobel; chunk MELOMPAT
    (keluar urutan, client bug) ditolak 409 spy client tahu harus kirim ulang
    dari yg diharapkan, bukan diam-diam korup file.

    1 panggilan ssh (bukan 2 terpisah: baca meta lalu append) -- shell remote
    sendiri yg bandingkan+append+update meta, atomic cukup utk kasus 1 upload
    1 arah berurutan (bukan multi-writer paralel)."""
    remote_cmd = (
        f"cd {DBVPS_TOOLS} && "
        f"exp=$(cat work/upload-{session}.meta 2>/dev/null || echo 0); "
        f"if [ \"$exp\" -gt {index} ] 2>/dev/null; then echo ALREADY; "
        f"elif [ \"$exp\" -lt {index} ] 2>/dev/null; then echo OUTOFORDER $exp; "
        f"else cat >> work/upload-{session}.part && echo $(({index} + 1)) > work/upload-{session}.meta && echo OK; fi"
    )
    try:
        r = _ssh_db_run(remote_cmd, input_bytes=data, timeout=60)
    except subprocess.TimeoutExpired:
        return None, "timeout relay ke DB-VPS"
    out = (r.stdout or b"").decode(errors="replace").strip()
    if r.returncode != 0 or not out:
        return None, "ssh gagal: " + (r.stderr or b"").decode(errors="replace").strip()[:300]
    if out == "ALREADY":
        return {"already_received": True}, None
    if out.startswith("OUTOFORDER"):
        return None, f"409:chunk tak berurutan -- server harap index {out.split()[-1]}"
    if out == "OK":
        return {"next_index": index + 1}, None
    return None, f"respons tak dikenal dari DB-VPS: {out[:200]}"


def finalize_upload(session, ext, category, note, language, title):
    """Rename work/upload-<session>.part -> .ext (persis nama+ekstensi final)
    + sidecar .info.json BENTUK SAMA PERSIS yt-dlp --write-info-json (title/
    channel) supaya fetch_title() di orchestrator.py nol perubahan -- lalu
    insert_upload() + trigger_drain(). Best-effort TAK diperlukan di sini
    (beda dari orchestrator.py) krn ini jalur SEKALI-PAKAI sinkron dipicu
    user sendiri, bukan loop otomatis -- gagal di sini WAJIB balik error
    jelas ke browser, bukan diam-diam dilewati."""
    part = f"work/upload-{session}.part"
    final = f"work/upload-{session}.{ext}"
    sidecar = f"work/upload-{session}.info.json"
    info_json = json.dumps({"title": (title or "").strip()[:200] or f"Upload {session[:8]}", "channel": ""})
    remote_cmd = (
        f"cd {DBVPS_TOOLS} && "
        f"[ -s {part} ] && mv {part} {final} && "
        f"cat > {sidecar} && "
        f"rm -f work/upload-{session}.meta; "
        f"echo DONE"
    )
    try:
        r = _ssh_db_run(remote_cmd, input_bytes=info_json.encode(), timeout=30)
    except subprocess.TimeoutExpired:
        return None, "timeout finalize di DB-VPS"
    out = (r.stdout or b"").decode(errors="replace").strip()
    if r.returncode != 0 or "DONE" not in out:
        return None, ("upload tak lengkap/kosong di DB-VPS, atau gagal rename: "
                       + (r.stderr or b"").decode(errors="replace").strip()[:300])
    jid, err = insert_upload(category, session, note, language)
    if err:
        return None, err
    return jid, None


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth_ok(self):
        if not TOKEN:
            return False
        return self.headers.get("Authorization", "") == f"Bearer {TOKEN}"

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path not in ("/api/enqueue", "/api/upload/chunk", "/api/upload/complete"):
            self._send(404, {"ok": False, "error": "not found"}); return
        if not self._auth_ok():
            self._send(401, {"ok": False, "error": "unauthorized"}); return
        if path == "/api/upload/chunk":
            self._handle_upload_chunk(parsed); return
        if path == "/api/upload/complete":
            self._handle_upload_complete(); return
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b""
            data = json.loads(raw or b"{}")
        except Exception:
            self._send(400, {"ok": False, "error": "JSON tak valid"}); return
        url = (data.get("url") or "").strip()
        category = (data.get("category") or "").strip()
        note = data.get("note") or ""
        language = (data.get("language") or "").strip() or None
        if not url:
            self._send(400, {"ok": False, "error": "url wajib diisi"}); return
        jid, err = insert_url(category, url, note, language)
        if err:
            log("tolak:", category, url[:80], "->", err)
            self._send(200, {"ok": False, "error": err}); return
        log("enqueue id", jid, category, url[:80])
        self._send(200, {"ok": True, "id": jid})

    def _handle_upload_chunk(self, parsed):
        qs = parse_qs(parsed.query)
        session = (qs.get("session", [""])[0] or "").strip()
        index_raw = (qs.get("index", [""])[0] or "").strip()
        if not SESSION_RE.match(session):
            self._send(400, {"ok": False, "error": "session tak valid (harus UUID)"}); return
        if not index_raw.isdigit():
            self._send(400, {"ok": False, "error": "index tak valid (harus angka >= 0)"}); return
        index = int(index_raw)
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0 or length > UPLOAD_CHUNK_MAX_BYTES:
            self._send(400, {"ok": False, "error": f"ukuran chunk tak valid (maks {UPLOAD_CHUNK_MAX_BYTES} bytes)"}); return
        data = self.rfile.read(length)
        result, err = upload_chunk(session, index, data)
        if err:
            code = 409 if err.startswith("409:") else 502
            self._send(code, {"ok": False, "error": err.removeprefix("409:")}); return
        self._send(200, {"ok": True, **result})

    def _handle_upload_complete(self):
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b""
            data = json.loads(raw or b"{}")
        except Exception:
            self._send(400, {"ok": False, "error": "JSON tak valid"}); return
        session = (data.get("session") or "").strip()
        ext = (data.get("ext") or "").strip().lower().lstrip(".")
        category = (data.get("category") or "").strip()
        note = data.get("note") or ""
        language = (data.get("language") or "").strip() or None
        title = data.get("title") or ""
        if not SESSION_RE.match(session):
            self._send(400, {"ok": False, "error": "session tak valid (harus UUID)"}); return
        if ext not in UPLOAD_EXTS:
            self._send(400, {"ok": False, "error": f"ekstensi tak didukung (harus salah satu: {sorted(UPLOAD_EXTS)})"}); return
        jid, err = finalize_upload(session, ext, category, note, language, title)
        if err:
            log("upload tolak:", session, "->", err)
            self._send(200, {"ok": False, "error": err}); return
        log("upload selesai id", jid, category, session)
        self._send(200, {"ok": True, "id": jid})

    def do_GET(self):
        if self.path == "/api/health":
            self._send(200, {"ok": True}); return
        if self.path == "/api/status":
            now = time.monotonic()
            if _status_cache["data"] is None or now - _status_cache["t"] > _STATUS_TTL:
                try:
                    _status_cache["data"] = fetch_status()
                    _status_cache["t"] = now
                except Exception as e:
                    self._send(502, {"ok": False, "error": f"DB error: {e}"[:300]}); return
            self._send(200, _status_cache["data"]); return
        self._send(404, {"ok": False, "error": "not found"})

    def log_message(self, fmt, *args):
        pass  # pakai log() sendiri di atas, jangan dobel access-log bawaan


def main():
    if not TOKEN:
        sys.exit(f"DASHBOARD_TOKEN tak ketemu di {TOKEN_FILE} -- buat file berisi baris 'DASHBOARD_TOKEN=<acak>' (mode 600)")
    srv = ThreadingHTTPServer((BIND, PORT), Handler)
    log(f"listen {BIND}:{PORT}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
