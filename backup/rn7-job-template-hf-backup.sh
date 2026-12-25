#!/usr/bin/env bash
# rn7-job-template-hf-backup.sh — arsip job-template/ + raw-template/ (Markor
# RN7) ke claw810/rn7-vn-video-archive, 1 folder job-N/ per job, DIKURASI
# (bukan backup mentah apa adanya):
#   - SEMUA file *.bak DIKECUALIKAN (snapshot pra-edit, sudah ada versi final).
#   - *-remotion-handoff-*.zip / *-scenespec-handoff.zip: per folder, cuma
#     SATU yg timestamp-nya PALING BARU yg disimpan (versi lama = snapshot
#     sebelumnya dari bundle yg sama, bukan file independen).
#   - job-20/manual/, job-25/remotion/, job-26/remotion/ DIKECUALIKAN --
#     diverifikasi via sha256 (lihat memori project_rn7_vn_video_hf_archive.md):
#     isinya cocok PERSIS dgn versi .bak (pre-narration), jadi draft usang,
#     BUKAN "final" -- job-25/26 remotion/*.repro.mp4 ikut kena krn dirender
#     dari props usang yg sama.
#   - raw-template/job-21+job-22/*.scenespec.json DIKECUALIKAN (duplikat
#     PERSIS byte-for-byte dgn job-template/job-N/*.scenespec.json -- cuma
#     disimpan sekali, di sisi job-template).
# Plus SEMUA video job-N.mp4 di DCIM/VN/ yang belum ada di job-N/job-N.mp4
# repo (ukuran beda/tak ada) ditarik+diupload -- resumable, skip kalau sudah
# cocok ukurannya.
#
# DIPANGGIL MANUAL (bukan cron) -- jalankan via `!`. Idempoten: upload_file
# overwrite path yg sama, aman diulang.
set -uo pipefail

DEVICE="10.66.66.6:5555"
ADB_CTR="tool-appium-appium-1"
REPO_ID="claw810/rn7-vn-video-archive"
REPO_TYPE="dataset"

TOKEN_FILE="$HOME/.config/huggingface/claw810_write_token.txt"
PY="$HOME/akses-vps/backup/.venv-hf/bin/python3"
STAGE_DIR="$HOME/rn7-jobtemplate-hf-staging"
LOG="$HOME/rn7-jobtemplate-hf-backup.log"
LOCK="$HOME/.rn7-jobtemplate-hf-backup.lock"

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$LOG"; }

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "Sudah ada proses rn7-job-template-hf-backup.sh lain yang jalan -- batal." >&2
  exit 1
fi

if [ ! -f "$TOKEN_FILE" ]; then log "FATAL: token tak ada: $TOKEN_FILE"; exit 1; fi
if [ ! -x "$PY" ]; then log "FATAL: venv python tak ada: $PY"; exit 1; fi

rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR/raw-template" "$STAGE_DIR/job-template" "$STAGE_DIR/Thumbnail"

log "=== MULAI: reorganisasi job-template+raw-template -> $REPO_ID (per-job folder) ==="

# 1. Pastikan RN7 kejangkau, recovery 1x kalau tidak.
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

# 2. Semua job-N.mp4 di DCIM/VN/ -- cek dulu mana yg BELUM ada di HF
#    (job-N/job-N.mp4, ukuran cocok = sudah ada, skip), lalu tarik yg baru.
mkdir -p "$STAGE_DIR/videos"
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

PULLED_VIDEO_JOBS=()
while IFS=$'\t' read -r FN SZ; do
  [ -z "${FN:-}" ] && continue
  JOBNUM=$(echo "$FN" | grep -oE '[0-9]+')
  [ -z "$JOBNUM" ] && { log "lewati video tak dikenali polanya: $FN"; continue; }
  REPO_PATH="job-$JOBNUM/job-$JOBNUM.mp4"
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
  DEST_LOCAL="$STAGE_DIR/videos/job-$JOBNUM.mp4"
  log "$FN ditemukan, belum ada di $REPO_PATH ($SZ byte), pull..."
  adb_wake
  if docker exec "$ADB_CTR" adb -s "$DEVICE" exec-out "cat '/sdcard/DCIM/VN/$FN'" > "$DEST_LOCAL" 2>>"$LOG"; then
    LOCAL_SIZE=$(stat -c%s "$DEST_LOCAL" 2>/dev/null || echo -1)
    if [ "$LOCAL_SIZE" = "$SZ" ]; then
      PULLED_VIDEO_JOBS+=("$JOBNUM")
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
log "video siap diupload: ${#PULLED_VIDEO_JOBS[@]} file (${PULLED_VIDEO_JOBS[*]:-tak ada})."

# 3. Tar seluruh raw-template/ dan job-template/ ke staging lokal.
log "tar raw-template/ dari RN7..."
docker exec "$ADB_CTR" adb -s "$DEVICE" exec-out "tar -C /sdcard/Documents/markor -cf - raw-template" \
  > "$STAGE_DIR/raw-template.tar" 2>>"$LOG"
tar -xf "$STAGE_DIR/raw-template.tar" -C "$STAGE_DIR/raw-template" --strip-components=1
rm -f "$STAGE_DIR/raw-template.tar"

log "tar job-template/ dari RN7..."
docker exec "$ADB_CTR" adb -s "$DEVICE" exec-out "tar -C /sdcard/Documents/markor -cf - job-template" \
  > "$STAGE_DIR/job-template.tar" 2>>"$LOG"
tar -xf "$STAGE_DIR/job-template.tar" -C "$STAGE_DIR/job-template" --strip-components=1
rm -f "$STAGE_DIR/job-template.tar"

log "tar Thumbnail/ dari RN7..."
docker exec "$ADB_CTR" adb -s "$DEVICE" exec-out "tar -C /sdcard/Documents/markor -cf - Thumbnail" \
  > "$STAGE_DIR/Thumbnail.tar" 2>>"$LOG"
tar -xf "$STAGE_DIR/Thumbnail.tar" -C "$STAGE_DIR/Thumbnail" --strip-components=1
rm -f "$STAGE_DIR/Thumbnail.tar"

RAW_COUNT=$(find "$STAGE_DIR/raw-template" -type f | wc -l)
TPL_COUNT=$(find "$STAGE_DIR/job-template" -type f | wc -l)
THUMB_COUNT=$(find "$STAGE_DIR/Thumbnail" -type f | wc -l)
log "staging lokal: raw-template $RAW_COUNT file, job-template $TPL_COUNT file, Thumbnail $THUMB_COUNT file."

# 4. Kurasi + upload via Python (aturan dedup/exclude ada di komentar atas).
"$PY" - "$TOKEN_FILE" "$REPO_ID" "$REPO_TYPE" "$STAGE_DIR" >>"$LOG" 2>&1 <<'PYEOF'
import os, re, sys
from huggingface_hub import HfApi

token_file, repo_id, repo_type, stage_dir = sys.argv[1:5]
api = HfApi(token=open(token_file).read().strip())
api.create_repo(repo_id=repo_id, repo_type=repo_type, private=True, exist_ok=True)

EXCLUDE_SUBDIRS = {
    ("raw-template", "job-20", "manual"),
    ("raw-template", "job-25", "remotion"),
    ("raw-template", "job-26", "remotion"),
}
EXCLUDE_EXACT = {
    ("raw-template", "job-21", "job-21.scenespec.json"),
    ("raw-template", "job-22", "job-22.scenespec.json"),
}
TS_RE = re.compile(r"(\d{8}T\d{6}Z)\.zip$")

ok = skip = fail = 0
uploaded = []

SOURCE_LABEL = {"raw-template": "raw-template", "job-template": "job-template", "Thumbnail": "thumbnail"}

for source in ("raw-template", "job-template", "Thumbnail"):
    base = os.path.join(stage_dir, source)
    for job in sorted(os.listdir(base)):
        job_dir = os.path.join(base, job)
        if not os.path.isdir(job_dir):
            continue
        # kumpulkan semua file relatif thd job_dir
        all_files = []
        for root, dirs, files in os.walk(job_dir):
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, job_dir)
                all_files.append(rel)

        # aturan: zip dgn timestamp, per-folder (biasanya folder == job_dir root),
        # kalau >1 match TS_RE, simpan cuma yg timestamp maksimum.
        zips_by_dir = {}
        for rel in all_files:
            d = os.path.dirname(rel)
            fn = os.path.basename(rel)
            m = TS_RE.search(fn)
            if m:
                zips_by_dir.setdefault(d, []).append((m.group(1), rel))
        keep_latest = set()
        drop_old_zip = set()
        for d, items in zips_by_dir.items():
            items.sort(key=lambda x: x[0])
            for ts, rel in items[:-1]:
                drop_old_zip.add(rel)
            keep_latest.add(items[-1][1])

        for rel in all_files:
            fn = os.path.basename(rel)
            top_subdir = rel.split(os.sep)[0] if os.sep in rel else None
            if (source, job, top_subdir) in EXCLUDE_SUBDIRS:
                skip += 1
                continue
            if fn.endswith(".bak"):
                skip += 1
                continue
            if rel in drop_old_zip:
                skip += 1
                continue
            if (source, job, rel) in EXCLUDE_EXACT:
                skip += 1
                continue

            local_path = os.path.join(job_dir, rel)
            # normalisasi artefak collision-rename Markor, mis. "foo(1).json" -> "foo.json"
            rel_clean = re.sub(r"\(\d+\)(\.\w+)$", r"\1", rel)
            path_in_repo = f"{job}/{SOURCE_LABEL[source]}/{rel_clean}"
            try:
                api.upload_file(
                    path_or_fileobj=local_path,
                    path_in_repo=path_in_repo,
                    repo_id=repo_id,
                    repo_type=repo_type,
                    commit_message=f"arsip {source}: {job}/{rel}",
                )
                ok += 1
                uploaded.append(path_in_repo)
            except Exception as e:
                print(f"GAGAL upload {path_in_repo}: {e}")
                fail += 1

videos_dir = os.path.join(stage_dir, "videos")
if os.path.isdir(videos_dir):
    for fn in sorted(os.listdir(videos_dir)):
        m = re.search(r"job-(\d+)", fn)
        if not m:
            continue
        job_num = m.group(1)
        path_in_repo = f"job-{job_num}/job-{job_num}.mp4"
        try:
            api.upload_file(
                path_or_fileobj=os.path.join(videos_dir, fn),
                path_in_repo=path_in_repo,
                repo_id=repo_id,
                repo_type=repo_type,
                commit_message=f"arsip video: {path_in_repo}",
            )
            ok += 1
            uploaded.append(path_in_repo)
            print(f"OK video: {path_in_repo}")
        except Exception as e:
            print(f"GAGAL upload video {path_in_repo}: {e}")
            fail += 1

readme = """# rn7-vn-video-archive

Arsip video VN Pro + data pipeline (job-template/raw-template) dari RN7, per job.

## Struktur
- `job-N/job-N.mp4` -- video hasil export VN Pro (kalau sudah ada).
- `job-N/raw-template/...` -- blueprint analisa (ir.json, srt, story-script.md,
  vn-blueprint.json, vn-recipe.md, cutlist.txt, broll*.json, remotion-props.json,
  tts/ narasi, remotion-handoff zip TERBARU SAJA).
- `job-N/job-template/...` -- scenespec hasil VN Pro (json atau zip handoff).
- `job-N/thumbnail/...` -- thumbnail (jpeg/png) + caption media sosialnya.

## Dikurasi, bukan mentah
File berikut SENGAJA DIKECUALIKAN (bukan hilang -- sumber asli tetap di
RN7 Markor + sync Gdrive):
- Semua `*.bak` (snapshot pra-edit, sudah ada versi final non-`.bak`).
- Versi `*-remotion-handoff-*.zip` / `*-scenespec-handoff.zip` yang LEBIH LAMA
  dari versi ber-timestamp terbaru di folder yang sama (zip = bundle lengkap
  source Remotion + data job, versi lama = snapshot proses sebelumnya).
- `job-20/manual/`, `job-25/remotion/`, `job-26/remotion/` -- diverifikasi via
  sha256: isinya identik dengan snapshot pra-narasi (`.bak`), draft usang.
- Duplikat byte-identik `scenespec.json` antara `raw-template/` dan
  `job-template/` pada job-21 dan job-22 -- disimpan sekali saja (di
  `job-template/`).
"""
try:
    api.upload_file(
        path_or_fileobj=readme.encode(),
        path_in_repo="README.md",
        repo_id=repo_id,
        repo_type=repo_type,
        commit_message="docs: README struktur + aturan kurasi",
    )
    print("OK README.md")
except Exception as e:
    print(f"GAGAL upload README: {e}")

print(f"=== SELESAI kurasi: OK={ok} SKIP={skip} FAIL={fail} ===")
PYEOF

log "=== python kurasi+upload selesai (lihat log di atas utk detail OK/SKIP/FAIL) ==="
rm -rf "$STAGE_DIR"
exit 0
