#!/usr/bin/env python3
"""
ig_page_editor.py -- edit kolom profil Instagram (Clipper gogobud / clippergogobud)
lewat gui61-live, didorong oleh full-tool-browser di .60. Kembaran ig_page_editor.py
dari fb_page_editor.py -- helper CDP/API generik ada di browser_common.py, PETA
selector di fields_map_ig.json, ISI (teks/foto baru) di values_ig.json.

Default = DRY RUN (buka halaman edit, screenshot, TIDAK menulis apa pun).
Baru benar-benar menyimpan kalau dipanggil dengan --yes.

Jalankan ini sendiri lewat prefix `!` -- jangan minta Claude menjalankan --yes
untuk Anda, sesuai gerbang kredensial/live-auth yang sudah disepakati.

PERINGATAN (22/11): selector di fields_map_ig.json BELUM diverifikasi live
(instagram.com sempat gagal dimuat lewat gui61-live saat file ini dibuat).
WAJIB --field bio dry-run dulu + cek screenshot sebelum pernah pakai --yes.

Beda dari FB: bio Instagram ada LANGSUNG di halaman /accounts/edit/ (bukan di
balik dialog/tombol trigger), jadi tidak ada langkah "buka editor" terpisah.

Contoh:
  python3 ig_page_editor.py --field bio                 # dry-run bio
  python3 ig_page_editor.py --field bio --yes            # eksekusi nyata bio
  python3 ig_page_editor.py --field profile_photo --yes
"""
import argparse
import json
import sys
import time
from pathlib import Path

from browser_common import (
    HERE, SCREENSHOT_DIR, api, act, log, cleanup_old_screenshots, get_api_key,
    get_active_profile, try_click, screenshot, push_file_to_60, run_batch_steps,
)


def assert_identity(open_result, field_map):
    url = open_result.get("url", "")
    if "instagram.com/accounts/edit" not in url:
        sys.exit(f"ABORT: tab baru tidak mengarah ke halaman edit profil IG yang diharapkan.\n  url={url}")
    log(f"  identitas OK: url mengarah ke accounts/edit, title='{open_result.get('title', '')}'")


def edit_bio(api_key, target_id, field_map, new_text, do_write):
    log("-- field: bio (IG) --")
    # Beda dari FB: bio sudah langsung tampil di halaman, nol langkah buka-editor.
    screenshot(api_key, target_id, "ig-bio-page-loaded")

    if not do_write:
        log("  [DRY RUN] berhenti di sini -- tidak mengisi/menyimpan apa pun.")
        return True

    r = api("act", api_key, targetId=target_id, request={
        "kind": "fill",
        "fields": [{"selector": field_map["value_selector"], "value": new_text}],
    })
    if not r.get("ok"):
        log(f"  gagal isi textarea bio: {r.get('error')}")
        return False
    screenshot(api_key, target_id, "ig-bio-filled-before-save")

    r = act("click", api_key, target_id, selector=field_map["submit_selector"])
    if not r.get("ok"):
        log(f"  gagal klik Kirim/Simpan: {r.get('error')}")
        return False
    time.sleep(1.5)
    screenshot(api_key, target_id, "ig-bio-after-save")
    log("  bio IG TERSIMPAN.")
    return True


def edit_profile_photo(api_key, target_id, field_map, local_image_path, do_write):
    log("-- field: profile_photo (IG) --")
    if not run_batch_steps(field_map["open_editor"], api_key, target_id):
        return False
    screenshot(api_key, target_id, "ig-photo-dialog-opened")

    if not do_write:
        log("  [DRY RUN] berhenti di sini -- tidak upload apa pun.")
        if field_map.get("close_selector"):
            act("click", api_key, target_id, selector=field_map["close_selector"])
        return True

    remote_path = push_file_to_60(local_image_path)
    r = api("upload", api_key, targetId=target_id,
             selector=field_map["upload_selector"], paths=[remote_path])
    if not r.get("ok"):
        log(f"  gagal upload: {r.get('error')}")
        return False
    time.sleep(field_map["post_upload_wait_ms"] / 1000)
    screenshot(api_key, target_id, "ig-photo-uploaded-preview")

    for cand in field_map["save_candidates"]:
        r = act("click", api_key, target_id, selector=cand)
        if r.get("ok"):
            time.sleep(1.5)
            screenshot(api_key, target_id, "ig-photo-after-save")
            log(f"  foto profil IG TERSIMPAN (via {cand}).")
            return True
    log("  TIDAK ketemu tombol simpan dari save_candidates.")
    log("  Tab dibiarkan terbuka -- cek & simpan manual di gui61-live, lalu tutup tab itu sendiri.")
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--field", required=True, choices=["bio", "profile_photo", "all"])
    ap.add_argument("--yes", action="store_true", help="Benar-benar menulis/menyimpan. Tanpa ini = dry-run.")
    ap.add_argument("--map", default=str(HERE / "fields_map_ig.json"))
    ap.add_argument("--values", default=str(HERE / "values_ig.json"))
    args = ap.parse_args()

    cleanup_old_screenshots()

    field_map_all = json.loads(Path(args.map).read_text())
    values_path = Path(args.values)
    if not values_path.is_file():
        sys.exit(f"{values_path} tidak ada. Copy dari values_ig.example.json dulu lalu isi.")
    values = json.loads(values_path.read_text())

    fields_to_run = [f for f in ("bio", "profile_photo") if f in values and values[f]] \
        if args.field == "all" else [args.field]
    if not fields_to_run:
        sys.exit("Tidak ada field dengan isi di values_ig.json untuk dijalankan.")
    for f in fields_to_run:
        if f not in values or not values[f]:
            sys.exit(f"values_ig.json tidak punya isi untuk '{f}' -- isi dulu sebelum menjalankan --field {f}.")

    api_key = get_api_key()

    active = get_active_profile(api_key)
    if active != "openclaw":
        sys.exit(f"ABORT: activeProfile bukan 'openclaw' (={active}) -- "
                  "berhenti demi keamanan, jangan sampai request lain ikut lewat gui61-live.")

    log(f"Mode: {'TULIS NYATA (--yes)' if args.yes else 'DRY RUN'}")
    opened = api("open", api_key, url=field_map_all["page_url"])
    if not opened.get("ok"):
        sys.exit(f"Gagal open tab baru: {opened.get('error')}")
    target_id = opened["targetId"]
    log(f"Tab eksplorasi baru: {target_id}")
    assert_identity(opened, field_map_all)
    act("wait", api_key, target_id, loadState="networkidle", timeoutMs=15000)

    results = {}
    try:
        for field in fields_to_run:
            fmap = field_map_all["fields"][field]
            if field == "bio":
                results[field] = edit_bio(api_key, target_id, fmap, values["bio"], args.yes)
            elif field == "profile_photo":
                results[field] = edit_profile_photo(api_key, target_id, fmap, values["profile_photo"], args.yes)
    finally:
        all_ok = all(results.values()) if results else False
        if all_ok or not args.yes:
            api("close", api_key, targetId=target_id)
            log("Tab eksplorasi ditutup.")
        else:
            log(f"Tab {target_id} DIBIARKAN TERBUKA (ada langkah yang gagal/butuh cek manual).")

    log(f"Hasil: {results}")
    log(f"Screenshot tersimpan di: {SCREENSHOT_DIR}")


if __name__ == "__main__":
    main()
