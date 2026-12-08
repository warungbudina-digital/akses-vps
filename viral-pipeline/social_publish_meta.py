#!/usr/bin/env python3
"""
social_publish_meta.py -- jalur upload video job-X ke FB Page + Instagram
brand "Clipper gogobud", LEWAT Meta Graph API langsung (bukan browser
automation gui61-live/.60/.61 -- itu jalur TERPISAH dipakai utk edit bio,
lihat [[project_clipper_gogobud_branding]]). Kembaran social_publish_
youtube.py (disiplin staged+approve yang sama), reuse PENUH meta_graph_api.py
(fb-page-editor/) utk kredensial+panggilan API -- jangan duplikasi logic.

Video lokal: TIDAK pull sendiri -- reuse file yg sudah ditarik dari RN7 oleh
`social_publish_youtube.py pull <job-id>` (konvensi path bersama
~/viral-pipeline/reproductions/job-X/social/*.mp4). Kalau belum ada, jalankan
itu dulu.

ALUR FB (staged+approve, SUDAH bisa end-to-end -- upload biner langsung,
TANPA video_url publik):
  upload-fb <job-id> --description D     - video_reels start+upload+finish
                                            video_state=DRAFT (STAGED)
  status-fb <job-id>                     - cek status pemrosesan Meta
  approve-fb <job-id> --go               - finish ulang video_state=PUBLISHED
                                            (DRY-RUN tanpa --go). BELUM live-
                                            tested -- lihat meta_graph_api.py
  unpublish-fb <job-id>                  - finish ulang video_state=DRAFT

ALUR IG (container butuh video_url publik HTTPS yg bisa di-fetch Meta --
(2026-12-07) REUSE jalur hosting yg SUDAH ADA+TERBUKTI: nginx vhost
`media.obc-crypto.com` (repo `nginx/conf.d/36-ig-media.conf`, root fisik
`~/akses-vps/nginx/dashboards/ig-media/`) -- itu infra yg sama dipakai
premiere_pipeline.py (brand Go Go Bud) utk IG Reel, CUMA caranya lewat n8n
webhook, di sini LANGSUNG panggil Graph API tanpa n8n. create-ig TANPA
--video-url otomatis hardlink video lokal (1 disk, 0 byte tambahan) ke
ig-media/ lalu pakai URL itu; --video-url manual tetap bisa override):
  create-ig <job-id> [--video-url URL] --caption C
  status-ig <job-id>
  publish-ig <job-id> --go
  cleanup-ig <job-id>          - hapus file staged ig-media/ (disk hub cuma
                                  6.2G free, JANGAN dibiarkan numpuk -- aman
                                  dijalankan SETELAH publish-ig sukses, IG
                                  sudah unduh videonya sendiri ke server Meta)

ALUR Threads (2026-12-07, API TERPISAH TOTAL dari FB/IG -- lihat
threads_api.py. video_url publik REUSE stage_for_ig() -- fungsinya
generik, bukan eksklusif IG, nama fungsi dipertahankan apa adanya biar
tak churn kode yg sudah jalan). Video WAJIB <=300s & <=1GB (spec resmi
Threads) -- job-10 full 34 menit TAK muat, pakai klip pendek yg sudah
dipotong utk IG):
  create-threads <job-id> --video <path> --text T
  status-threads <job-id>
  publish-threads <job-id> --go
  cleanup-threads <job-id>

State: ~/.config/meta-clipper-gogobud/publish-state.json
"""
import argparse
import glob
import json
import os
import sys
import time

sys.path.insert(0, os.path.expanduser("~/akses-vps/fb-page-editor"))
import meta_graph_api as meta  # noqa: E402
import threads_api as threads  # noqa: E402

LOCAL_DIR = os.path.expanduser("~/viral-pipeline/reproductions")
STATE_PATH = os.path.expanduser("~/.config/meta-clipper-gogobud/publish-state.json")
IGMEDIA_DIR = os.path.expanduser("~/akses-vps/nginx/dashboards/ig-media")
MEDIA_BASE = "https://media.obc-crypto.com"


def log(msg):
    print(f"[meta-publish] {msg}", flush=True)


def load_state():
    if not os.path.isfile(STATE_PATH):
        return {}
    with open(STATE_PATH) as f:
        return json.load(f)


def save_state(d):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=2, ensure_ascii=False)
    os.replace(tmp, STATE_PATH)
    os.chmod(STATE_PATH, 0o600)


def find_local_video(job_id):
    jid = f"job-{job_id}"
    pattern = os.path.join(LOCAL_DIR, jid, "social", "*.mp4")
    matches = sorted(glob.glob(pattern), key=os.path.getmtime, reverse=True)
    if not matches:
        sys.exit(f"tak ada video lokal utk {jid} di {pattern} -- jalankan dulu:\n"
                  f"  python3 ~/akses-vps/viral-pipeline/social_publish_youtube.py pull {job_id}")
    return matches[0]


def stage_for_ig(local_path, job_id):
    """Hardlink (bukan copy -- 1 filesystem, 0 byte tambahan, lihat `df -h /`
    6.2G free) video lokal ke ig-media/ dgn nama job-X-reel.mp4, balikkan
    URL publik media.obc-crypto.com. Timpa link lama kalau job ini sudah
    pernah di-stage sebelumnya (unlink dulu, os.link gagal kalau target
    sudah ada)."""
    os.makedirs(IGMEDIA_DIR, exist_ok=True)
    fname = f"job-{job_id}-reel.mp4"
    dest = os.path.join(IGMEDIA_DIR, fname)
    if os.path.exists(dest):
        os.remove(dest)
    os.link(local_path, dest)
    return f"{MEDIA_BASE}/{fname}", dest


# --------------------------------------------------------------------- FB --

def cmd_upload_fb(args):
    jid = f"job-{args.job_id}"
    local_path = find_local_video(args.job_id)
    state = load_state()
    entry = state.get(jid, {})
    if entry.get("fb_video_id") and not args.force:
        sys.exit(f"{jid} SUDAH punya fb_video_id={entry['fb_video_id']} "
                  f"(state={entry.get('fb_video_state')}) -- DRAFT yg sudah ada TAK BISA di-flip "
                  f"ke PUBLISHED (lihat meta_graph_api.fb_reel_set_state, konfirmasi live gagal). "
                  f"Pakai --force utk upload ULANG sbg video baru (video_id baru, draft lama jadi "
                  f"yatim -- tak otomatis terhapus).")

    log(f"upload FB Reel {local_path} sbg video_state={args.state} "
        f"({'STAGED' if args.state == 'DRAFT' else 'LANGSUNG PUBLIK'}) ...")
    r = meta.fb_reel_upload(local_path, args.description, video_state=args.state)
    if not r.get("ok"):
        sys.exit(f"upload gagal: {r.get('error')} (video_id={r.get('video_id')})")

    entry.update({"fb_video_id": r["video_id"], "fb_video_state": args.state,
                  "fb_description": args.description, "local_path": local_path,
                  "fb_uploaded_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    state[jid] = entry
    save_state(state)
    log(f"OK -- fb_video_id={r['video_id']} (video_state={args.state}).")
    if args.state == "DRAFT":
        log(f"Cek 'status-fb {args.job_id}' sampai pemrosesan selesai. CATATAN: draft TAK BISA "
            f"di-flip ke publik lewat API (confirmed gagal) -- utk publik, upload ULANG dgn "
            f"--state PUBLISHED --force.")
    else:
        log(f"Cek 'status-fb {args.job_id}' utk pastikan publishing_phase benar2 selesai+publik.")


def cmd_status_fb(args):
    jid = f"job-{args.job_id}"
    entry = load_state().get(jid)
    if not entry or not entry.get("fb_video_id"):
        sys.exit(f"{jid} belum di-upload-fb.")
    r = meta.fb_reel_status(entry["fb_video_id"])
    if not r.get("ok"):
        sys.exit(f"gagal cek status: {r.get('error')}")
    print(json.dumps(r["status"], indent=2, ensure_ascii=False))


def cmd_approve_fb(args):
    jid = f"job-{args.job_id}"
    state = load_state()
    entry = state.get(jid)
    if not entry or not entry.get("fb_video_id"):
        sys.exit(f"{jid} belum di-upload-fb -- jalankan 'upload-fb' dulu.")
    if entry.get("fb_video_state") == "PUBLISHED":
        log(f"{jid} SUDAH PUBLISHED (fb_video_id={entry['fb_video_id']}), tak ada perubahan.")
        return
    sys.exit(f"'approve-fb' DIMATIKAN -- dikonfirmasi live 2026-12-07: flip DRAFT->PUBLISHED video_id "
              f"yg sudah di-finish TIDAK BEKERJA (Meta balas success:true/fake, status tetap draft; "
              f"lihat meta_graph_api.fb_reel_set_state). Satu-satunya jalur yg TERBUKTI jalan: upload "
              f"ULANG videonya langsung sbg PUBLISHED:\n"
              f"  python3 social_publish_meta.py upload-fb {args.job_id} --state PUBLISHED --force "
              f"--description \"...\"")


def cmd_unpublish_fb(args):
    """NAMA LAMA 'unpublish' TAPI PERILAKU BEDA (diputuskan 2026-12-07): flip
    PUBLISHED->DRAFT confirmed TAK BEKERJA, jadi ini sekarang HAPUS PERMANEN
    video-nya dari FB (DELETE node) -- satu-satunya 'batalkan' yg terbukti
    jalan. WAJIB --go, tak ada dry-run default spt command lain krn
    destruktif+permanen."""
    jid = f"job-{args.job_id}"
    state = load_state()
    entry = state.get(jid)
    if not entry or not entry.get("fb_video_id"):
        sys.exit(f"{jid} belum di-upload-fb.")
    if not args.go:
        sys.exit(f"[DRY-RUN] AKAN HAPUS PERMANEN fb_video_id={entry['fb_video_id']} dari Facebook "
                  f"(bukan kembali ke draft -- flip state confirmed tak bekerja). Pakai --go utk eksekusi.")
    r = meta.fb_reel_delete(entry["fb_video_id"])
    if not r.get("ok"):
        sys.exit(f"gagal hapus: {r.get('error')}")
    entry["fb_video_state"] = "DELETED"
    state[jid] = entry
    save_state(state)
    log(f"{jid} DIHAPUS PERMANEN dari Facebook (fb_video_id={entry['fb_video_id']}).")


# --------------------------------------------------------------------- IG --

def cmd_create_ig(args):
    jid = f"job-{args.job_id}"
    state = load_state()
    entry = state.get(jid, {})
    if entry.get("ig_creation_id") and not entry.get("ig_published"):
        sys.exit(f"{jid} SUDAH punya ig_creation_id={entry['ig_creation_id']} (belum publish) -- "
                  f"jalankan 'status-ig'/'publish-ig', atau hapus manual entri state.")

    video_url = args.video_url
    staged_path = None
    if not video_url:
        local_path = entry.get("local_path") or find_local_video(args.job_id)
        video_url, staged_path = stage_for_ig(local_path, args.job_id)
        log(f"video lokal di-hardlink ke ig-media/ -> {video_url}")

    log(f"create IG Reel container dari video_url={video_url} ...")
    r = meta.ig_create_container(video_url, args.caption)
    if not r.get("ok"):
        sys.exit(f"gagal: {r.get('error')}")
    entry.update({"ig_creation_id": r["creation_id"], "ig_video_url": video_url,
                  "ig_staged_path": staged_path, "ig_caption": args.caption, "ig_published": False,
                  "ig_created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    state[jid] = entry
    save_state(state)
    log(f"OK -- ig_creation_id={r['creation_id']} (STAGED, belum publik). "
        f"Cek 'status-ig {args.job_id}' sampai status_code=FINISHED, lalu 'publish-ig {args.job_id} --go'.")


def cmd_status_ig(args):
    jid = f"job-{args.job_id}"
    entry = load_state().get(jid)
    if not entry or not entry.get("ig_creation_id"):
        sys.exit(f"{jid} belum di-create-ig.")
    r = meta.ig_container_status(entry["ig_creation_id"])
    if not r.get("ok"):
        sys.exit(f"gagal cek status: {r.get('error')}")
    print(json.dumps(r, indent=2, ensure_ascii=False))


def cmd_publish_ig(args):
    jid = f"job-{args.job_id}"
    state = load_state()
    entry = state.get(jid)
    if not entry or not entry.get("ig_creation_id"):
        sys.exit(f"{jid} belum di-create-ig -- jalankan 'create-ig' dulu.")
    if entry.get("ig_published"):
        log(f"{jid} SUDAH published (ig_media_id={entry.get('ig_media_id')}), tak ada perubahan.")
        return
    if not args.go:
        log(f"[DRY-RUN] AKAN publish ig_creation_id={entry['ig_creation_id']} "
            f"(caption={entry.get('ig_caption')!r}). Panggil ulang dengan --go utk eksekusi nyata.")
        return
    r = meta.ig_publish(entry["ig_creation_id"])
    if not r.get("ok"):
        sys.exit(f"publish gagal: {r.get('error')}")
    entry["ig_published"] = True
    entry["ig_media_id"] = r["media_id"]
    entry["ig_published_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    state[jid] = entry
    save_state(state)
    log(f"PUBLISHED -- ig_media_id={r['media_id']}")


def cmd_cleanup_ig(args):
    jid = f"job-{args.job_id}"
    state = load_state()
    entry = state.get(jid)
    if not entry or not entry.get("ig_staged_path"):
        log(f"{jid} tak punya file staged ig-media/ (mungkin dibuat dgn --video-url manual).")
        return
    if not entry.get("ig_published") and not args.force:
        sys.exit(f"{jid} BELUM published (ig_published=False) -- Meta mungkin masih perlu fetch "
                  f"videonya. Jalankan 'publish-ig --go' dulu, atau pakai --force kalau yakin.")
    path = entry["ig_staged_path"]
    if os.path.exists(path):
        os.remove(path)
        log(f"dihapus: {path}")
    else:
        log(f"(sudah tak ada) {path}")
    entry["ig_staged_path"] = None
    state[jid] = entry
    save_state(state)


# ------------------------------------------------------------------ Threads --

def cmd_create_threads(args):
    jid = f"job-{args.job_id}"
    state = load_state()
    entry = state.get(jid, {})
    if entry.get("threads_creation_id") and not entry.get("threads_published"):
        sys.exit(f"{jid} SUDAH punya threads_creation_id={entry['threads_creation_id']} (belum publish) -- "
                  f"jalankan 'status-threads'/'publish-threads', atau hapus manual entri state.")
    if len(args.text) > 500:
        sys.exit(f"--text {len(args.text)} karakter, Threads maks 500 -- persingkat dulu.")

    video_url, staged_path = stage_for_ig(args.video, args.job_id + "-threads")
    log(f"video di-hardlink ke ig-media/ (reuse hosting IG) -> {video_url}")

    log(f"create Threads container dari video_url={video_url} ...")
    r = threads.create_container(args.text, video_url=video_url, media_type="VIDEO")
    if not r.get("ok"):
        sys.exit(f"gagal: {r.get('error')}")
    entry.update({"threads_creation_id": r["creation_id"], "threads_video_url": video_url,
                  "threads_staged_path": staged_path, "threads_text": args.text,
                  "threads_published": False,
                  "threads_created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    state[jid] = entry
    save_state(state)
    log(f"OK -- threads_creation_id={r['creation_id']} (STAGED, belum publik). "
        f"Cek 'status-threads {args.job_id}' sampai status=FINISHED, lalu 'publish-threads {args.job_id} --go'.")


def cmd_status_threads(args):
    jid = f"job-{args.job_id}"
    entry = load_state().get(jid)
    if not entry or not entry.get("threads_creation_id"):
        sys.exit(f"{jid} belum di-create-threads.")
    r = threads.container_status(entry["threads_creation_id"])
    if not r.get("ok"):
        sys.exit(f"gagal cek status: {r.get('error')}")
    print(json.dumps(r, indent=2, ensure_ascii=False))


def cmd_publish_threads(args):
    jid = f"job-{args.job_id}"
    state = load_state()
    entry = state.get(jid)
    if not entry or not entry.get("threads_creation_id"):
        sys.exit(f"{jid} belum di-create-threads -- jalankan 'create-threads' dulu.")
    if entry.get("threads_published"):
        log(f"{jid} SUDAH published (threads_media_id={entry.get('threads_media_id')}), tak ada perubahan.")
        return
    if not args.go:
        log(f"[DRY-RUN] AKAN publish threads_creation_id={entry['threads_creation_id']} "
            f"(text={entry.get('threads_text')!r}). Panggil ulang dengan --go utk eksekusi nyata.")
        return
    r = threads.publish(entry["threads_creation_id"])
    if not r.get("ok"):
        sys.exit(f"publish gagal: {r.get('error')}")
    entry["threads_published"] = True
    entry["threads_media_id"] = r["media_id"]
    entry["threads_published_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    perma = threads.get_permalink(r["media_id"])
    if perma.get("ok"):
        entry["threads_permalink"] = perma["permalink"]
    state[jid] = entry
    save_state(state)
    log(f"PUBLISHED -- threads_media_id={r['media_id']} permalink={entry.get('threads_permalink')}")


def cmd_cleanup_threads(args):
    jid = f"job-{args.job_id}"
    state = load_state()
    entry = state.get(jid)
    if not entry or not entry.get("threads_staged_path"):
        log(f"{jid} tak punya file staged ig-media/ utk Threads.")
        return
    if not entry.get("threads_published") and not args.force:
        sys.exit(f"{jid} BELUM published -- jalankan 'publish-threads --go' dulu, atau pakai --force.")
    path = entry["threads_staged_path"]
    if os.path.exists(path):
        os.remove(path)
        log(f"dihapus: {path}")
    else:
        log(f"(sudah tak ada) {path}")
    entry["threads_staged_path"] = None
    state[jid] = entry
    save_state(state)


def cmd_list(args):
    state = load_state()
    if not state:
        log("(state kosong)")
        return
    for jid, e in state.items():
        print(f"{jid}: fb_video_id={e.get('fb_video_id')} fb_state={e.get('fb_video_state')} | "
              f"ig_creation_id={e.get('ig_creation_id')} ig_published={e.get('ig_published')} | "
              f"threads_creation_id={e.get('threads_creation_id')} threads_published={e.get('threads_published')}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("upload-fb"); p.add_argument("job_id")
    p.add_argument("--description", required=True)
    p.add_argument("--state", choices=["DRAFT", "PUBLISHED"], default="DRAFT")
    p.add_argument("--force", action="store_true", help="upload ulang meski sudah ada fb_video_id")
    p.set_defaults(func=cmd_upload_fb)

    p = sub.add_parser("status-fb"); p.add_argument("job_id")
    p.set_defaults(func=cmd_status_fb)

    p = sub.add_parser("approve-fb"); p.add_argument("job_id")
    p.add_argument("--go", action="store_true")
    p.set_defaults(func=cmd_approve_fb)

    p = sub.add_parser("unpublish-fb"); p.add_argument("job_id")
    p.add_argument("--go", action="store_true")
    p.set_defaults(func=cmd_unpublish_fb)

    p = sub.add_parser("create-ig"); p.add_argument("job_id")
    p.add_argument("--video-url", default=None, help="opsional -- default auto-stage ke ig-media/")
    p.add_argument("--caption", required=True)
    p.set_defaults(func=cmd_create_ig)

    p = sub.add_parser("status-ig"); p.add_argument("job_id")
    p.set_defaults(func=cmd_status_ig)

    p = sub.add_parser("publish-ig"); p.add_argument("job_id")
    p.add_argument("--go", action="store_true")
    p.set_defaults(func=cmd_publish_ig)

    p = sub.add_parser("cleanup-ig"); p.add_argument("job_id")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_cleanup_ig)

    p = sub.add_parser("create-threads"); p.add_argument("job_id")
    p.add_argument("--video", required=True, help="path lokal video (<=300s, <=1GB)")
    p.add_argument("--text", required=True)
    p.set_defaults(func=cmd_create_threads)

    p = sub.add_parser("status-threads"); p.add_argument("job_id")
    p.set_defaults(func=cmd_status_threads)

    p = sub.add_parser("publish-threads"); p.add_argument("job_id")
    p.add_argument("--go", action="store_true")
    p.set_defaults(func=cmd_publish_threads)

    p = sub.add_parser("cleanup-threads"); p.add_argument("job_id")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_cleanup_threads)

    p = sub.add_parser("list")
    p.set_defaults(func=cmd_list)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
