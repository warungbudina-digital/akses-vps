#!/usr/bin/env python3
"""browser_common.py -- helper CDP/API BERSAMA dipakai fb_page_editor.py & ig_page_editor.py.
Diekstrak 22/11 dari fb_page_editor.py (perilaku TIDAK berubah, murni pindah fungsi) supaya
runner IG tak menduplikasi ~130 baris boilerplate yang sama. Field/langkah per-platform (apa
yang di-klik, selector apa) TETAP di masing-masing fb_page_editor.py/ig_page_editor.py --
file ini cuma "cara bicara" ke full-tool-browser di .60, bukan "apa yang dikerjakan"."""
import json
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

HERE = Path(__file__).resolve().parent
API_BASE = "http://10.66.66.60:8080"
PROFILE = "gui61-live"
SSH_ALIAS_60 = "cs60"
SCREENSHOT_DIR = HERE / "screenshots"
SCREENSHOT_MAX_AGE_SEC = 2 * 24 * 3600


def log(msg):
    print(f"[browser] {msg}", flush=True)


def cleanup_old_screenshots():
    """Hapus bukti screenshot yang lebih tua dari 2 hari -- folder ini dipakai BERSAMA
    oleh semua editor (fb/ig), tak punya retensi lain selain ini."""
    if not SCREENSHOT_DIR.is_dir():
        return
    cutoff = time.time() - SCREENSHOT_MAX_AGE_SEC
    removed = 0
    for p in SCREENSHOT_DIR.glob("*.png"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                removed += 1
        except OSError:
            pass
    if removed:
        log(f"  bersihkan {removed} screenshot lama (>2 hari).")


def get_api_key():
    out = subprocess.run(
        ["ssh", SSH_ALIAS_60, "grep -E '^API_KEY=' ~/browser/.env | head -1"],
        capture_output=True, text=True, timeout=15,
    )
    line = out.stdout.strip()
    if not line.startswith("API_KEY="):
        sys.exit("Gagal ambil API_KEY dari .60:~/browser/.env -- cek koneksi ssh cs60.")
    return line.split("=", 1)[1]


def api(action, api_key, **payload):
    body = json.dumps({"action": action, "profile": PROFILE, **payload}).encode()
    req = urllib.request.Request(
        f"{API_BASE}/browser/request",
        data=body,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def act(kind, api_key, target_id, **request_extra):
    # Default timeoutMs utk aksi yg nunggu sebuah elemen (click/hover) --
    # dikonfirmasi live 22/11: tanpa ini, selector yg SALAH/tak ada elemennya
    # bikin full-tool-browser nge-hang jauh lebih lama dari timeout client kita
    # (30dtk di api()), BUKAN gagal cepat dgn error yg bisa ditangani try_click.
    # Field_map.json step yg sengaja mau timeout beda tetap bisa override via
    # key "timeoutMs" sendiri (diteruskan utuh lewat **request_extra).
    # CATATAN: kind "fill" di BrowserService.js (.60) TIDAK membaca request.timeoutMs
    # sama sekali (cek live: case 'fill' cuma pakai request.fields, locator.fill()
    # dipanggil TANPA opsi timeout) -- jadi fill TETAP berisiko hang kalau
    # value_selector salah, TAK BISA difix dari sisi sini (itu kode di repo
    # browser/.60, bukan file ini). Belum pernah kejadian sejauh ini krn fill
    # baru tercapai sesudah trigger_candidates click sukses dulu.
    if kind in ("click", "hover") and "timeoutMs" not in request_extra:
        request_extra["timeoutMs"] = 8000
    return api("act", api_key, targetId=target_id, request={"kind": kind, **request_extra})


def get_active_profile(api_key):
    req = urllib.request.Request(
        f"{API_BASE}/browser/profiles",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read()).get("activeProfile")


def try_click(selectors, api_key, target_id):
    """Coba tiap selector di `selectors` (string tunggal atau list); return True kalau ada yang berhasil."""
    if isinstance(selectors, str):
        selectors = [selectors]
    for sel in selectors:
        r = act("click", api_key, target_id, selector=sel)
        if r.get("ok"):
            return True, sel
    return False, None


def screenshot(api_key, target_id, name):
    SCREENSHOT_DIR.mkdir(exist_ok=True)
    r = api("screenshot", api_key, targetId=target_id, fullPage=False)
    if not r.get("ok"):
        log(f"  (screenshot gagal: {r.get('error')})")
        return None
    # path yg dikembalikan API adalah path DI DALAM container (/data/artifacts/...);
    # di host .60, itu di-bind-mount ke ~/browser/data/artifacts/...
    remote_path = r["path"].replace("/data/artifacts", "browser/data/artifacts", 1)
    local_path = SCREENSHOT_DIR / f"{int(time.time())}-{name}.png"
    rc = subprocess.run(
        ["scp", "-q", f"{SSH_ALIAS_60}:{remote_path}", str(local_path)],
        timeout=20,
    )
    if rc.returncode == 0:
        log(f"  screenshot -> {local_path}")
        return local_path
    log("  (scp screenshot gagal, path tetap ada di .60)")
    return None


def push_file_to_60(local_path):
    """Upload punya jalan lewat Playwright di .60, jadi file sumber harus ADA di .60 dulu."""
    p = Path(local_path).expanduser()
    if not p.is_file():
        sys.exit(f"File tidak ditemukan: {p}")
    remote_dir = "/tmp/fb-page-editor-uploads"
    subprocess.run(["ssh", SSH_ALIAS_60, f"mkdir -p {remote_dir}"], check=True, timeout=15)
    remote_path = f"{remote_dir}/{p.name}"
    subprocess.run(["scp", "-q", str(p), f"{SSH_ALIAS_60}:{remote_path}"], check=True, timeout=60)
    return remote_path


def run_batch_steps(steps, api_key, target_id):
    for step in steps:
        kind = step["kind"]
        extra = {k: v for k, v in step.items() if k != "kind"}
        r = act(kind, api_key, target_id, **extra)
        if not r.get("ok"):
            log(f"  langkah '{kind}' gagal: {r.get('error')}")
            return False
    return True
