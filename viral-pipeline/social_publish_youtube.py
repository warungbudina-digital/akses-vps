#!/usr/bin/env python3
"""
social_publish_youtube.py -- jalur upload video job-X (remotion_api.py) ke
YouTube channel "claw app2" (brand Clipper gogobud), via YouTube Data API
resumable upload. Kembaran premiere_pipeline.py (disiplin staged+approve
yang sama) tapi sumber video RN7 /sdcard/Movies/Seal/remotion/ (hasil
remotion_api.py), BUKAN Gdrive VN-exports/ -- pipeline konten beda sama
sekali, jangan disatukan dengan premiere_pipeline.py.

Kredensial & panggilan API: reuse PENUH youtube_api_editor.py (fb-page-editor/)
-- jangan duplikasi logic OAuth/resumable-upload. Token app ini mode Testing
(refresh_token expired 7 hari) -- kalau gagal invalid_grant, jalankan dulu
`! python3 ~/akses-vps/fb-page-editor/reauth_youtube.py` (live-auth, user sendiri).

ALUR (staged+approve):
  pull <job-id>                    - adb exec-out cat video terbaru RN7 -> lokal
                                      (reuse resolve_udid, TANPA adb_push biasa --
                                      arah sebaliknya, lihat alasan di adb_pull_cat())
  upload <job-id> --title T --description D [--tags t1,t2]
                                      - resumable upload privacyStatus=private
                                        (STAGED, video TAK publik), simpan video_id
  list                              - tampilkan state semua job
  approve <job-id> --go             - PATCH privacyStatus=public (publish NYATA).
                                      DRY-RUN tanpa --go (cuma tampilkan apa yg
                                      akan terjadi, sama persis pola 'approve'
                                      premiere_pipeline.py)
  unpublish <job-id>                - balik ke privacyStatus=private (buat salah
                                      approve, tanpa hapus video)

State: ~/.config/clawapp810-youtube/publish-state.json
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.expanduser("~/akses-vps/fb-page-editor"))
import youtube_api_editor as yt  # noqa: E402

sys.path.insert(0, os.path.expanduser("~/akses-vps/viral-pipeline"))
import push_raw_footage as prf  # noqa: E402  reuse adb()/resolve_udid() -- jangan duplikasi

RN7_CONTAINER = "tool-appium-appium-1"
RN7_IP = "10.66.66.6"
RN7_REMOTE_DIR = "/sdcard/Movies/Seal/remotion/"
LOCAL_DIR = os.path.expanduser("~/viral-pipeline/reproductions")
STATE_PATH = os.path.expanduser("~/.config/clawapp810-youtube/publish-state.json")


def log(msg):
    print(f"[yt-publish] {msg}", flush=True)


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


def adb_pull_cat(container, udid, remote, local, timeout=1800):
    """Arah kebalikan adb_push() di push_raw_footage.py -- `adb pull` biasa via
    `docker exec` TERBUKTI gagal senyap utk file besar lewat WireGuard (lihat
    project_seal_rn7_audit.md), fix yg sudah terbukti = `exec-out cat` + stdout
    diarahkan ke file lokal langsung dari shell HOST (bukan path di dalam
    container -- filesystem container terisolasi, sama alasan adb_push pakai
    stdin streaming)."""
    import subprocess
    try:
        with open(local, "wb") as f:
            r = subprocess.run(
                ["docker", "exec", container, "adb", "-s", udid, "exec-out", "cat", remote],
                stdout=f, stderr=subprocess.PIPE, timeout=timeout)
        return r.returncode, (r.stderr or b"").decode(errors="replace").strip()
    except subprocess.TimeoutExpired:
        return 1, f"timeout {timeout}s"
    except Exception as e:
        return 1, repr(e)[:200]


def cmd_pull(args):
    jid = f"job-{args.job_id}"
    udid = prf.resolve_udid(RN7_CONTAINER, RN7_IP)
    if not udid:
        sys.exit("RN7 tak terjangkau adb -- cek WG/container tool-appium.")

    rc, out = prf.adb(RN7_CONTAINER, ["-s", udid, "shell", "ls", "-t", RN7_REMOTE_DIR], timeout=15)
    if rc != 0:
        sys.exit(f"gagal list {RN7_REMOTE_DIR}: {out}")
    candidates = [ln.strip() for ln in out.splitlines() if ln.strip().startswith(jid + "_")]
    if not candidates:
        sys.exit(f"tak ada file berawalan '{jid}_' di {RN7_REMOTE_DIR} (isi dir: {out[:300]})")
    fname = candidates[0]  # ls -t = terbaru dulu
    remote_path = RN7_REMOTE_DIR.rstrip("/") + "/" + fname

    rc2, out2 = prf.adb(RN7_CONTAINER, ["-s", udid, "shell", "stat", "-c", "%s", remote_path], timeout=15)
    remote_size = int(out2.strip()) if out2.strip().isdigit() else None
    if remote_size is None:
        sys.exit(f"gagal stat ukuran remote: {out2}")

    local_dir = os.path.join(LOCAL_DIR, jid, "social")
    os.makedirs(local_dir, exist_ok=True)
    local_path = os.path.join(local_dir, fname)

    log(f"pull {remote_path} ({remote_size // 1024 // 1024}MB) -> {local_path} ...")
    t0 = time.time()
    rc3, err3 = adb_pull_cat(RN7_CONTAINER, udid, remote_path, local_path,
                              timeout=max(300, remote_size // (256 * 1024)))
    if rc3 != 0:
        sys.exit(f"pull gagal (rc={rc3}): {err3}")

    local_size = os.path.getsize(local_path)
    if local_size != remote_size:
        os.remove(local_path)
        sys.exit(f"verifikasi GAGAL: lokal {local_size} != remote {remote_size} byte -- "
                  f"file korup dihapus, ulangi pull.")
    log(f"OK, {local_size} byte cocok, {time.time() - t0:.1f}s. Siap di-'upload'.")

    state = load_state()
    entry = state.get(jid, {})
    entry.update({"local_path": local_path, "local_size": local_size,
                  "source_rn7_path": remote_path, "pulled_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    state[jid] = entry
    save_state(state)


def cmd_upload(args):
    jid = f"job-{args.job_id}"
    state = load_state()
    entry = state.get(jid)
    if not entry or not entry.get("local_path"):
        sys.exit(f"belum ada video lokal utk {jid} -- jalankan 'pull {args.job_id}' dulu.")
    local_path = entry["local_path"]
    if not os.path.isfile(local_path):
        sys.exit(f"file lokal hilang: {local_path} -- jalankan 'pull {args.job_id}' ulang.")

    if entry.get("video_id"):
        sys.exit(f"{jid} SUDAH punya video_id={entry['video_id']} (privacy={entry.get('privacy_status')}) "
                  f"-- hapus manual entri state kalau mau upload ulang sbg video baru.")

    tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else None
    log(f"upload {local_path} sbg privacyStatus=private (STAGED, belum publik) ...")
    r = yt.upload_video(local_path, args.title, args.description, tags=tags, privacy_status="private")
    if not r.get("ok"):
        if "invalid_grant" in json.dumps(r):
            sys.exit(f"GAGAL -- token OAuth expired. Jalankan dulu:\n"
                      f"  ! python3 ~/akses-vps/fb-page-editor/reauth_youtube.py\n"
                      f"lalu ulangi 'upload'. Detail: {r.get('error')}")
        sys.exit(f"upload gagal: {r.get('error')}")

    entry.update({"video_id": r["video_id"], "privacy_status": "private",
                  "title": args.title, "description": args.description,
                  "uploaded_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    state[jid] = entry
    save_state(state)
    log(f"OK -- video_id={r['video_id']} (privacyStatus=private, STAGED).")
    log(f"Review dulu di https://studio.youtube.com/video/{r['video_id']}/edit sebelum 'approve --go'.")


def cmd_approve(args):
    jid = f"job-{args.job_id}"
    state = load_state()
    entry = state.get(jid)
    if not entry or not entry.get("video_id"):
        sys.exit(f"{jid} belum di-upload -- jalankan 'upload' dulu.")
    if entry.get("privacy_status") == "public":
        log(f"{jid} SUDAH public (video_id={entry['video_id']}), tak ada perubahan.")
        return
    if not args.go:
        log(f"[DRY-RUN] AKAN set video_id={entry['video_id']} ({entry.get('title')}) "
            f"jadi privacyStatus=public. Panggil ulang dengan --go utk eksekusi nyata.")
        return
    r = yt.set_privacy(entry["video_id"], "public")
    if not r.get("ok"):
        sys.exit(f"approve gagal: {r.get('error')}")
    entry["privacy_status"] = "public"
    entry["published_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    state[jid] = entry
    save_state(state)
    log(f"PUBLISHED -- https://youtu.be/{entry['video_id']}")


def cmd_unpublish(args):
    jid = f"job-{args.job_id}"
    state = load_state()
    entry = state.get(jid)
    if not entry or not entry.get("video_id"):
        sys.exit(f"{jid} belum di-upload.")
    r = yt.set_privacy(entry["video_id"], "private")
    if not r.get("ok"):
        sys.exit(f"gagal: {r.get('error')}")
    entry["privacy_status"] = "private"
    state[jid] = entry
    save_state(state)
    log(f"{jid} dikembalikan ke private (video_id={entry['video_id']}).")


def cmd_list(args):
    state = load_state()
    if not state:
        log("(state kosong)")
        return
    for jid, e in state.items():
        print(f"{jid}: video_id={e.get('video_id')} privacy={e.get('privacy_status')} "
              f"title={e.get('title')!r} local={e.get('local_path')}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("pull"); p.add_argument("job_id")
    p.set_defaults(func=cmd_pull)

    p = sub.add_parser("upload"); p.add_argument("job_id")
    p.add_argument("--title", required=True)
    p.add_argument("--description", required=True)
    p.add_argument("--tags", default=None, help="comma-separated")
    p.set_defaults(func=cmd_upload)

    p = sub.add_parser("approve"); p.add_argument("job_id")
    p.add_argument("--go", action="store_true")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("unpublish"); p.add_argument("job_id")
    p.set_defaults(func=cmd_unpublish)

    p = sub.add_parser("list")
    p.set_defaults(func=cmd_list)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
