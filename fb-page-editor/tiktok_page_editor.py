#!/usr/bin/env python3
"""
tiktok_page_editor.py -- edit Bio TikTok (@yuninutrilitesaha, warungbudina@gmail.com)
lewat gui61-live, didorong oleh full-tool-browser di .60. Kembaran ig_page_editor.py/
fb_page_editor.py -- helper CDP/API generik di browser_common.py, PETA selector di
fields_map_tiktok.json, ISI (bio baru) di values_tiktok.json.

Default = DRY RUN (buka tab, klik trigger "Edit profil", screenshot modal, TIDAK
menulis apa pun -- modal ditutup via "Batal"). Baru benar-benar menyimpan kalau
dipanggil dengan --yes.

Jalankan ini sendiri lewat prefix `!` -- jangan minta Claude menjalankan --yes
untuk Anda, sesuai gerbang kredensial/live-auth yang sudah disepakati.

Selector SUDAH diverifikasi live 27/11 via tiktok_discover.py (snapshot nyata).
Scope SENGAJA cuma bio -- lihat fields_map_tiktok.json._tentang.

Contoh:
  python3 tiktok_page_editor.py --field bio          # dry-run
  python3 tiktok_page_editor.py --field bio --yes    # eksekusi nyata
"""
import argparse
import json
import sys
import time
from pathlib import Path

from browser_common import (
    HERE, SCREENSHOT_DIR, api, act, log, cleanup_old_screenshots, get_api_key, screenshot,
)


def assert_identity(open_result, field_map):
    url = open_result.get("url", "")
    if "tiktok.com/@yuninutrilitesaha" not in url:
        sys.exit(f"ABORT: tab baru tidak mengarah ke profil TikTok yang diharapkan.\n  url={url}")
    log(f"  identitas OK: url mengarah ke @yuninutrilitesaha, title='{open_result.get('title', '')}'")


def edit_bio(api_key, target_id, field_map, new_text, do_write):
    log("-- field: bio (TikTok) --")
    for step in field_map["open_editor"]:
        kind = step["kind"]
        extra = {k: v for k, v in step.items() if k != "kind"}
        r = act(kind, api_key, target_id, **extra)
        if not r.get("ok"):
            log(f"  gagal langkah buka editor '{kind}': {r.get('error')}")
            return False
    screenshot(api_key, target_id, "tiktok-bio-modal-opened")

    if not do_write:
        log("  [DRY RUN] berhenti di sini -- tidak mengisi/menyimpan apa pun.")
        act("click", api_key, target_id, selector=field_map["cancel_selector"])
        return True

    r = api("act", api_key, targetId=target_id, request={
        "kind": "fill",
        "fields": [{"selector": field_map["value_selector"], "value": new_text}],
    })
    if not r.get("ok"):
        log(f"  gagal isi textarea bio: {r.get('error')}")
        return False
    screenshot(api_key, target_id, "tiktok-bio-filled-before-save")

    r = act("click", api_key, target_id, selector=field_map["submit_selector"])
    if not r.get("ok"):
        log(f"  gagal klik Simpan: {r.get('error')}")
        return False
    time.sleep(1.5)
    screenshot(api_key, target_id, "tiktok-bio-after-save")
    log("  bio TikTok TERSIMPAN.")
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--field", required=True, choices=["bio"])
    ap.add_argument("--yes", action="store_true", help="Benar-benar menulis/menyimpan. Tanpa ini = dry-run.")
    ap.add_argument("--map", default=str(HERE / "fields_map_tiktok.json"))
    ap.add_argument("--values", default=str(HERE / "values_tiktok.json"))
    args = ap.parse_args()

    cleanup_old_screenshots()

    field_map_all = json.loads(Path(args.map).read_text())
    values_path = Path(args.values)
    if not values_path.is_file():
        sys.exit(f"{values_path} tidak ada.")
    values = json.loads(values_path.read_text())

    field = args.field
    if field not in values or not values[field]:
        sys.exit(f"values_tiktok.json tidak punya isi untuk '{field}'.")

    api_key = get_api_key()

    log(f"Mode: {'TULIS NYATA (--yes)' if args.yes else 'DRY RUN'}")
    opened = api("open", api_key, url=field_map_all["page_url"])
    if not opened.get("ok"):
        sys.exit(f"Gagal open tab baru: {opened.get('error')}")
    target_id = opened["targetId"]
    log(f"Tab eksplorasi baru: {target_id}")
    assert_identity(opened, field_map_all)
    act("wait", api_key, target_id, loadState="networkidle", timeoutMs=15000)

    fmap = field_map_all["fields"][field]
    ok = edit_bio(api_key, target_id, fmap, values[field], args.yes)

    if ok or not args.yes:
        api("close", api_key, targetId=target_id)
        log("Tab eksplorasi ditutup.")
    else:
        log(f"Tab {target_id} DIBIARKAN TERBUKA (ada langkah yang gagal/butuh cek manual).")

    log(f"Hasil: bio={ok}")
    log(f"Screenshot tersimpan di: {SCREENSHOT_DIR}")


if __name__ == "__main__":
    main()
