#!/usr/bin/env bash
# rn7-job-batch2-hf-backup.sh — arsip batch job BARU (job-31,34,35,36,37,38)
# dari RN7 Markor/DCIM ke claw810/rn7-vn-video-archive, job-N/ per job,
# DIKURASI (lanjutan rn7-job-template-hf-backup.sh / -resume.sh yg dipakai
# utk batch job-10..30 — lihat memori project_rn7_vn_video_hf_archive.md).
#
# BEDA dari skrip batch lama (temuan sesi ini, BUKAN pengulangan mentah):
#   - Video sekarang bisa py 2 varian per job: job-N.mp4 (utama) DAN
#     job-N-short.mp4 (varian pendek utk Reel/IG, lihat
#     project_clipper_gogobud_branding.md). Nama file ASLI dipakai apa adanya
#     sbg path_in_repo (job-N/job-N.mp4 ATAU job-N/job-N-short.mp4) -- skrip
#     lama HARDCODE "job-N.mp4" sehingga kalau dipakai mentah di sini akan
#     menimpa video utama dgn nama yg salah.
#   - JOBNUM diekstrak via pattern TER-ANCHOR `^job-([0-9]+)` (bukan grep
#     `[0-9]+` polos) -- skrip lama py bug kosmetik nangkep "4" dari ".mp4".
#   - Grouping "simpan cuma zip timestamp terbaru" sekarang per (direktori,
#     BASENAME TANPA timestamp) -- bukan cuma per-direktori. job-31 py 2 zip
#     di folder yg sama (job-31-remotion-handoff-*.zip DAN
#     job-31-short-remotion-handoff-*.zip) -- itu 2 bundle BEDA (video
#     utama vs varian short), bukan 2 versi dari bundle yg sama. Grouping
#     lama (per-direktori saja) akan salah buang salah satunya.
#   - EXCLUDE_SUBDIRS batch ini: raw-template/job-35|36|37/remotion/ --
#     diverifikasi via sha256 PERSIS cocok dgn .bak pra-narasi masing2
#     (stale, pola sama job-25/26 lama). raw-template/job-34/remotion/
#     SENGAJA TIDAK dikecualikan -- sha256 propsnya cocok dgn versi CURRENT
#     (bukan .bak), dan scenespec.json+remotion-status.json di situ TAK
#     py duplikat di tempat lain -- bukan draft usang, dipertahankan.
#   - Upload via create_commit BATCH per (source,job) + HF_HUB_DISABLE_XET=1
#     (pola rn7-job-template-hf-resume.sh, hindari hang backend Xet).
#
# DIPANGGIL MANUAL via `!`. Idempoten: resumable via list_repo_tree.
set -uo pipefail

DEVICE="10.66.66.6:5555"
ADB_CTR="tool-appium-appium-1"
REPO_ID="claw810/rn7-vn-video-archive"
REPO_TYPE="dataset"

TOKEN_FILE="$HOME/.config/huggingface/claw810_write_token.txt"
PY="$HOME/akses-vps/backup/.venv-hf/bin/python3"
STAGE_DIR="$HOME/rn7-jobbatch2-hf-staging"
LOG="$HOME/rn7-jobbatch2-hf-backup.log"
LOCK="$HOME/.rn7-jobbatch2-hf-backup.lock"

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$LOG"; }

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "Sudah ada proses rn7-job-batch2-hf-backup.sh lain yang jalan -- batal." >&2
  exit 1
fi

if [ ! -f "$TOKEN_FILE" ]; then log "FATAL: token tak ada: $TOKEN_FILE"; exit 1; fi
if [ ! -x "$PY" ]; then log "FATAL: venv python tak ada: $PY"; exit 1; fi

rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR/raw-template" "$STAGE_DIR/job-template" "$STAGE_DIR/Thumbnail" "$STAGE_DIR/videos"

log "=== MULAI batch2 (job-31,34,35,36,37,38) -> $REPO_ID ==="

STATE=$(docker exec "$ADB_CTR" adb -s "$DEVICE" get-state 2>/dev/null)
if [ "$STATE" != "device" ]; then
  log "RN7 state='$STATE', coba recovery..."
  docker exec "$ADB_CTR" adb disconnect "$DEVICE" >/dev/null 2>&1
  docker exec "$ADB_CTR" adb kill-server >/dev/null 2>&1
  docker exec "$ADB_CTR" adb connect "$DEVICE" >/dev/null 2>&1
  STATE=$(docker exec "$ADB_CTR" adb -s "$DEVICE" get-state 2>/dev/null)
fi
if [ "$STATE" != "device" ]; then
  log "FATAL: RN7 tak terjangkau (state='$STATE')."
  exit 1
fi
adb_shell() { docker exec "$ADB_CTR" adb -s "$DEVICE" shell "$@"; }
adb_wake() { adb_shell "input keyevent KEYCODE_WAKEUP" >/dev/null 2>&1; }

# 1. Video: cek dulu yg SUDAH ada di HF (path+ukuran persis), tarik sisanya.
EXISTING_VID_TSV="$STAGE_DIR/_existing_videos.tsv"
"$PY" - "$TOKEN_FILE" "$REPO_ID" "$REPO_TYPE" > "$EXISTING_VID_TSV" 2>>"$LOG" <<'PYEOF'
import sys
from huggingface_hub import HfApi
token_file, repo_id, repo_type = sys.argv[1:4]
api = HfApi(token=open(token_file).read().strip())
api.create_repo(repo_id=repo_id, repo_type=repo_type, private=True, exist_ok=True)
try:
    for info in api.list_repo_tree(repo_id=repo_id, repo_type=repo_type, recursive=True):
        size = getattr(info, "size", None)
        if size is not None and info.path.endswith(".mp4"):
            print(f"{info.path}\t{size}")
except Exception as e:
    print(f"WARN list_repo_tree: {e}", file=sys.stderr)
PYEOF
declare -A EXISTING_VID
while IFS=$'\t' read -r k v; do
  [ -n "$k" ] && EXISTING_VID["$k"]="$v"
done < "$EXISTING_VID_TSV"
rm -f "$EXISTING_VID_TSV"

VIDEO_MANIFEST="$STAGE_DIR/_video_manifest.tsv"
adb_shell "cd /sdcard/DCIM/VN && stat -c '%n %s' *.mp4" 2>/dev/null | tr -d '\r' | awk '{print $1"\t"$2}' > "$VIDEO_MANIFEST"

PULLED=0
while IFS=$'\t' read -r FN SZ; do
  [ -z "${FN:-}" ] && continue
  JOBNUM=$(echo "$FN" | sed -nE 's/^job-([0-9]+).*/\1/p')
  if [ -z "$JOBNUM" ]; then log "lewati video tak dikenali polanya: $FN"; continue; fi
  REPO_PATH="job-$JOBNUM/$FN"
  if [ "${EXISTING_VID[$REPO_PATH]:-}" = "$SZ" ]; then
    log "SKIP $FN (sudah ada di $REPO_PATH, ukuran cocok)."
    continue
  fi
  AVAIL=$(df --output=avail -B1 "$STAGE_DIR" | tail -1 | tr -d ' ')
  NEED=$((SZ + 500*1024*1024))
  if [ "$AVAIL" -lt "$NEED" ]; then
    log "SKIP $FN: disk tak cukup ($((AVAIL/1024/1024))MB bebas, butuh ~$((NEED/1024/1024))MB)."
    continue
  fi
  DEST_LOCAL="$STAGE_DIR/videos/$FN"
  log "$FN belum ada di $REPO_PATH ($SZ byte), pull..."
  adb_wake
  if docker exec "$ADB_CTR" adb -s "$DEVICE" exec-out "cat '/sdcard/DCIM/VN/$FN'" > "$DEST_LOCAL" 2>>"$LOG"; then
    LOCAL_SIZE=$(stat -c%s "$DEST_LOCAL" 2>/dev/null || echo -1)
    if [ "$LOCAL_SIZE" = "$SZ" ]; then
      PULLED=$((PULLED+1))
      log "$FN pull OK ($LOCAL_SIZE byte) -> akan diupload sbg $REPO_PATH."
    else
      log "GAGAL ukuran $FN tak cocok: expect=$SZ got=$LOCAL_SIZE -- SKIP video."
      rm -f "$DEST_LOCAL"
    fi
  else
    log "GAGAL pull $FN -- SKIP video."
    rm -f "$DEST_LOCAL"
  fi
done < "$VIDEO_MANIFEST"
rm -f "$VIDEO_MANIFEST"
log "video siap diupload: $PULLED file."

# 2. Tar raw-template/job-template/Thumbnail (isinya kini cuma 6 job baru).
for SRC in raw-template job-template Thumbnail; do
  log "tar $SRC/ dari RN7..."
  docker exec "$ADB_CTR" adb -s "$DEVICE" exec-out "tar -C /sdcard/Documents/markor -cf - $SRC" \
    > "$STAGE_DIR/$SRC.tar" 2>>"$LOG"
  tar -xf "$STAGE_DIR/$SRC.tar" -C "$STAGE_DIR/$SRC" --strip-components=1
  rm -f "$STAGE_DIR/$SRC.tar"
done
RAW_COUNT=$(find "$STAGE_DIR/raw-template" -type f | wc -l)
TPL_COUNT=$(find "$STAGE_DIR/job-template" -type f | wc -l)
THUMB_COUNT=$(find "$STAGE_DIR/Thumbnail" -type f | wc -l)
log "staging lokal: raw-template $RAW_COUNT file, job-template $TPL_COUNT file, Thumbnail $THUMB_COUNT file."

# 3. Kurasi + upload batch (create_commit per source,job) + video.
HF_HUB_DISABLE_XET=1 HF_HUB_DISABLE_PROGRESS_BARS=1 "$PY" -u - "$TOKEN_FILE" "$REPO_ID" "$REPO_TYPE" "$STAGE_DIR" >>"$LOG" 2>&1 <<'PYEOF'
import os, re, sys, time
from huggingface_hub import HfApi, CommitOperationAdd

token_file, repo_id, repo_type, stage_dir = sys.argv[1:5]
api = HfApi(token=open(token_file).read().strip())

def p(*a):
    print(*a, flush=True)

existing = {}
for info in api.list_repo_tree(repo_id=repo_id, repo_type=repo_type, recursive=True):
    size = getattr(info, "size", None)
    if size is not None:
        existing[info.path] = size
p(f"repo sudah punya {len(existing)} file.")

# --- video, satu commit per file, verifikasi, hapus lokal setelah OK ---
videos_dir = os.path.join(stage_dir, "videos")
if os.path.isdir(videos_dir):
    for fn in sorted(os.listdir(videos_dir)):
        m = re.match(r"^job-(\d+)", fn)
        if not m:
            p(f"lewati video tak dikenali: {fn}")
            continue
        job_num = m.group(1)
        path_in_repo = f"job-{job_num}/{fn}"
        local_path = os.path.join(videos_dir, fn)
        local_size = os.path.getsize(local_path)
        if existing.get(path_in_repo) == local_size:
            p(f"SKIP video {path_in_repo} (sudah ada, ukuran cocok).")
            os.remove(local_path)
            continue
        p(f"upload video {path_in_repo} ({local_size} byte)...")
        t0 = time.time()
        try:
            api.create_commit(
                repo_id=repo_id,
                repo_type=repo_type,
                operations=[CommitOperationAdd(path_in_repo=path_in_repo, path_or_fileobj=local_path)],
                commit_message=f"arsip video: {path_in_repo}",
            )
        except Exception as e:
            p(f"GAGAL upload video {path_in_repo}: {e}")
            continue
        p(f"  commit selesai ({time.time()-t0:.0f}s), verifikasi...")
        job_folder = path_in_repo.split("/")[0]
        verified = False
        for info in api.list_repo_tree(repo_id=repo_id, repo_type=repo_type, recursive=True, path_in_repo=job_folder):
            if info.path == path_in_repo and getattr(info, "size", None) == local_size:
                verified = True
                break
        if verified:
            p(f"  OK terverifikasi: {path_in_repo}")
            existing[path_in_repo] = local_size
            os.remove(local_path)
        else:
            p(f"  WARN: {path_in_repo} ter-commit tapi GAGAL diverifikasi -- file lokal TAK dihapus.")

# --- raw-template/job-template/Thumbnail, batch per (source,job) ---
EXCLUDE_SUBDIRS = {
    ("raw-template", "job-35", "remotion"),
    ("raw-template", "job-36", "remotion"),
    ("raw-template", "job-37", "remotion"),
}
EXCLUDE_EXACT = set()
ZIP_RE = re.compile(r"^(.*)-(\d{8}T\d{6}Z)\.zip$")
SOURCE_LABEL = {"raw-template": "raw-template", "job-template": "job-template", "Thumbnail": "thumbnail"}

ok = skip_curated = skip_existing = fail = 0

for source in ("raw-template", "job-template", "Thumbnail"):
    base = os.path.join(stage_dir, source)
    if not os.path.isdir(base):
        continue
    for job in sorted(os.listdir(base)):
        job_dir = os.path.join(base, job)
        if not os.path.isdir(job_dir):
            continue

        all_files = []
        for root, dirs, files in os.walk(job_dir):
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, job_dir)
                all_files.append(rel)

        # grouping zip timestamp per (direktori, BASENAME tanpa timestamp) --
        # job-31 py 2 bundle beda (main vs -short) di direktori yg sama.
        zips_by_group = {}
        for rel in all_files:
            d = os.path.dirname(rel)
            fn = os.path.basename(rel)
            m = ZIP_RE.match(fn)
            if m:
                zips_by_group.setdefault((d, m.group(1)), []).append((m.group(2), rel))
        drop_old_zip = set()
        for key, items in zips_by_group.items():
            items.sort(key=lambda x: x[0])
            for ts, rel in items[:-1]:
                drop_old_zip.add(rel)

        job_ops = []
        job_upload_paths = []
        for rel in all_files:
            fn = os.path.basename(rel)
            top_subdir = rel.split(os.sep)[0] if os.sep in rel else None
            if (source, job, top_subdir) in EXCLUDE_SUBDIRS:
                skip_curated += 1
                continue
            if fn.endswith(".bak"):
                skip_curated += 1
                continue
            if rel in drop_old_zip:
                skip_curated += 1
                continue
            if (source, job, rel) in EXCLUDE_EXACT:
                skip_curated += 1
                continue

            local_path = os.path.join(job_dir, rel)
            rel_clean = re.sub(r"\(\d+\)(\.\w+)$", r"\1", rel)
            path_in_repo = f"{job}/{SOURCE_LABEL[source]}/{rel_clean}"

            if existing.get(path_in_repo) == os.path.getsize(local_path):
                skip_existing += 1
                continue

            job_ops.append(CommitOperationAdd(path_in_repo=path_in_repo, path_or_fileobj=local_path))
            job_upload_paths.append(path_in_repo)

        if not job_ops:
            continue

        p(f"commit batch {source}/{job}: {len(job_ops)} file...")
        t0 = time.time()
        try:
            api.create_commit(
                repo_id=repo_id,
                repo_type=repo_type,
                operations=job_ops,
                commit_message=f"arsip {source}: {job} ({len(job_ops)} file)",
            )
            ok += len(job_ops)
            p(f"  OK {source}/{job} ({len(job_ops)} file, {time.time()-t0:.0f}s): {job_upload_paths}")
        except Exception as e:
            fail += len(job_ops)
            p(f"  GAGAL batch {source}/{job}: {e}")

p(f"=== SELESAI kurasi: OK={ok} SKIP_curated={skip_curated} SKIP_existing={skip_existing} FAIL={fail} ===")
PYEOF

log "=== batch2 selesai (lihat log di atas utk detail) ==="
exit 0
