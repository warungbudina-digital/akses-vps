#!/usr/bin/env python3
"""tiktok_discover.py -- SATU-KALI discovery script utk menemukan selector nyata
modal "Edit profil" TikTok (@yuninutrilitesaha) via gui61-live, SEBELUM
tiktok_page_editor.py (sejenis fb_page_editor.py/ig_page_editor.py) ditulis.

TIDAK menulis apa pun ke TikTok -- cuma: buka tab baru -> coba beberapa kandidat
selector tombol "Edit profil" -> screenshot + snapshot (accessibility tree) modal
yang terbuka -> tutup tab. Berhenti di situ.

Jalankan ini sendiri lewat prefix `!` (klik di sesi live gui61-live selalu lewat
user, bukan Claude langsung -- pola sama dgn fb_page_editor.py/ig_page_editor.py).
"""
import json
import sys
import time
from pathlib import Path

from browser_common import HERE, SCREENSHOT_DIR, api, act, log, get_api_key

PAGE_URL = "https://www.tiktok.com/@yuninutrilitesaha"
TRIGGER_CANDIDATES = [
    '[data-e2e="edit-profile-entrance"]',
    'role=button[name="Edit profil"]',
    'role=link[name="Edit profil"]',
    'role=button[name="Edit Profile"]',
    'role=link[name="Edit Profile"]',
]


def main():
    api_key = get_api_key()
    log(f"Membuka tab baru ke {PAGE_URL} ...")
    opened = api("open", api_key, url=PAGE_URL)
    if not opened.get("ok"):
        sys.exit(f"Gagal open tab: {opened.get('error')}")
    target_id = opened["targetId"]
    log(f"Tab: {target_id}, url={opened.get('url')}")

    act("wait", api_key, target_id, loadState="networkidle", timeoutMs=15000)
    SCREENSHOT_DIR.mkdir(exist_ok=True)

    r = api("screenshot", api_key, targetId=target_id, fullPage=False)
    if r.get("ok"):
        log(f"  screenshot halaman profil (sblm klik): {r.get('path')}")

    clicked_sel = None
    for sel in TRIGGER_CANDIDATES:
        log(f"  coba klik: {sel}")
        res = api("act", api_key, targetId=target_id, request={
            "kind": "click", "selector": sel, "timeoutMs": 5000,
        })
        if res.get("ok"):
            clicked_sel = sel
            log(f"  BERHASIL klik: {sel}")
            break
        else:
            log(f"    gagal: {res.get('error')}")

    if not clicked_sel:
        log("TIDAK ADA kandidat trigger yang berhasil diklik. Ambil snapshot halaman"
            " profil saja supaya Claude bisa cari selector yang benar dari situ.")
        snap = api("snapshot", api_key, targetId=target_id)
        Path(HERE, "tiktok_discover_snapshot_profile.json").write_text(
            json.dumps(snap, ensure_ascii=False, indent=2))
        log(f"  snapshot halaman profil -> {HERE}/tiktok_discover_snapshot_profile.json")
    else:
        time.sleep(1.5)
        r = api("screenshot", api_key, targetId=target_id, fullPage=False)
        if r.get("ok"):
            log(f"  screenshot MODAL terbuka: {r.get('path')}")
        snap = api("snapshot", api_key, targetId=target_id)
        Path(HERE, "tiktok_discover_snapshot_modal.json").write_text(
            json.dumps(snap, ensure_ascii=False, indent=2))
        log(f"  snapshot MODAL -> {HERE}/tiktok_discover_snapshot_modal.json")

    log("STOP di sini (discovery only, tidak menulis apa pun). Tab dibiarkan terbuka"
        " sebentar untuk dicek manual kalau perlu -- tutup manual atau biarkan saja.")


if __name__ == "__main__":
    main()
