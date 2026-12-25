#!/usr/bin/env bash
# rn7-vn-video-hf-backup.sh — arsip video VN Pro dari RN7 (/sdcard/DCIM/VN/)
# ke dataset PRIVAT Hugging Face, satu file per satu waktu (pola sama
# manual-folder-hf-backup.sh, sumbernya RN7 via adb bukan laptop via scp).
#
# KENAPA satu-per-satu: disk akses-vps terbatas -- pull 1 file -> upload ke
# HF -> hapus salinan lokal -> lanjut file berikutnya. Disk cuma perlu
# nampung 1 file terbesar + margin, bukan seluruh folder video (~4.2GB).
#
# DIPANGGIL MANUAL (bukan cron) -- jalankan sendiri via `!` dari terminal.
# RESUMABLE: sebelum pull, dicek apakah file dgn ukuran SAMA sudah ada di
# repo HF tujuan -- kalau cocok, dilewati.
#
# Pemakaian (semua argumen opsional):
#   ./rn7-vn-video-hf-backup.sh ["/sdcard/DCIM/VN"] ["claw810/rn7-vn-video-archive"] ["dataset"]
set -uo pipefail

SRC="${1:-/sdcard/DCIM/VN}"
REPO_ID="${2:-claw810/rn7-vn-video-archive}"
REPO_TYPE="${3:-dataset}"

DEVICE="10.66.66.6:5555"
ADB_CTR="tool-appium-appium-1"
adb_shell() { docker exec "$ADB_CTR" adb -s "$DEVICE" shell "$@"; }

TOKEN_FILE="$HOME/.config/huggingface/claw810_write_token.txt"
PY="$HOME/akses-vps/backup/.venv-hf/bin/python3"
STAGE_DIR="$HOME/rn7-vn-hf-staging"
LOG="$HOME/rn7-vn-hf-backup.log"
LOCK="$HOME/.rn7-vn-hf-backup.lock"

mkdir -p "$STAGE_DIR"
log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$LOG"; }

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "Sudah ada proses rn7-vn-video-hf-backup.sh lain yang jalan -- batal." >&2
  exit 1
fi

if [ ! -f "$TOKEN_FILE" ]; then
  log "FATAL: token file tak ada: $TOKEN_FILE"
  exit 1
fi
if [ ! -x "$PY" ]; then
  log "FATAL: venv python tak ada/tak bisa dieksekusi: $PY"
  exit 1
fi

log "=== MULAI: src(RN7)='$SRC' -> repo='$REPO_ID' (type=$REPO_TYPE) ==="

# 1. Pastikan RN7 kejangkau dulu (cek device state, recovery 1x kalau offline
#    -- pola sama rn7-template-sync.sh).
STATE=$(docker exec "$ADB_CTR" adb -s "$DEVICE" get-state 2>/dev/null)
if [ "$STATE" != "device" ]; then
  log "RN7 state='$STATE', coba recovery (disconnect->kill-server->connect)..."
  docker exec "$ADB_CTR" adb disconnect "$DEVICE" >/dev/null 2>&1
  docker exec "$ADB_CTR" adb kill-server >/dev/null 2>&1
  docker exec "$ADB_CTR" adb connect "$DEVICE" >/dev/null 2>&1
  STATE=$(docker exec "$ADB_CTR" adb -s "$DEVICE" get-state 2>/dev/null)
fi
if [ "$STATE" != "device" ]; then
  log "FATAL: RN7 tak terjangkau (state='$STATE') -- batal, coba lagi nanti."
  exit 1
fi

# 2. Manifest: file *.mp4 langsung di $SRC (BUKAN rekursif/subfolder), glob
#    shell toybox otomatis skip file berawalan titik (.trashed-* = sampah
#    trash Android, BUKAN arsip user -- sengaja dikecualikan).
MANIFEST="$STAGE_DIR/_manifest.tsv"
adb_shell "cd '$SRC' && stat -c '%n %s' *.mp4" 2>/dev/null | tr -d '\r' | awk '{print $1"\t"$2}' > "$MANIFEST"

TOTAL_FILES=$(wc -l < "$MANIFEST")
TOTAL_BYTES=$(awk -F'\t' '{s+=$2} END{print s+0}' "$MANIFEST")
log "manifest: $TOTAL_FILES file, total $TOTAL_BYTES byte (~$(awk "BEGIN{printf \"%.2f\", $TOTAL_BYTES/1e9}") GB)"

if [ "$TOTAL_FILES" -eq 0 ]; then
  log "FATAL: manifest kosong -- cek path '$SRC' benar & RN7 reachable."
  exit 1
fi

# 3. Guard disk: pastikan ruang bebas akses-vps cukup utk file TERBESAR +
#    margin 500MB (bukan utk seluruh folder).
MAX_FILE_SIZE=$(awk -F'\t' 'BEGIN{m=0} {if($2>m)m=$2} END{print m+0}' "$MANIFEST")
AVAIL_BYTES=$(df --output=avail -B1 "$STAGE_DIR" | tail -1 | tr -d ' ')
NEED_BYTES=$((MAX_FILE_SIZE + 500*1024*1024))
if [ "$AVAIL_BYTES" -lt "$NEED_BYTES" ]; then
  log "FATAL: disk akses-vps cuma $((AVAIL_BYTES/1024/1024))MB bebas, file terbesar manifest $((MAX_FILE_SIZE/1024/1024))MB -- tak aman lanjut."
  exit 1
fi

# 4. Pastikan repo tujuan ada (private, exist_ok) + ambil daftar file+ukuran
#    yg SUDAH ada di repo (buat logika skip/resume di langkah 5).
EXISTING_TSV="$STAGE_DIR/_existing.tsv"
"$PY" - "$TOKEN_FILE" "$REPO_ID" "$REPO_TYPE" > "$EXISTING_TSV" 2>>"$LOG" <<'PYEOF'
import sys
from huggingface_hub import HfApi
token_file, repo_id, repo_type = sys.argv[1:4]
api = HfApi(token=open(token_file).read().strip())
api.create_repo(repo_id=repo_id, repo_type=repo_type, private=True, exist_ok=True)
try:
    for info in api.list_repo_tree(repo_id=repo_id, repo_type=repo_type, recursive=True):
        size = getattr(info, "size", None)
        if size is not None:
            print(f"{info.path}\t{size}")
except Exception as e:
    print(f"WARN list_repo_tree: {e}", file=sys.stderr)
PYEOF

declare -A EXISTING
while IFS=$'\t' read -r k v; do
  [ -n "$k" ] && EXISTING["$k"]="$v"
done < "$EXISTING_TSV"
log "repo '$REPO_ID' siap, ${#EXISTING[@]} file sudah ada di remote (dicek utk skip/resume)."

# 5. Loop per file: skip kalau ukuran remote sudah cocok; else wake device ->
#    pull via exec-out (BUKAN adb pull -- gotcha layar-mati, lihat memori
#    feedback_rn7_adb_push_screen_off_throttle) -> upload -> hapus lokal.
OK=0; SKIP=0; FAIL=0
FAILED_LIST="$STAGE_DIR/_failed.txt"
> "$FAILED_LIST"
IDX=0

while IFS=$'\t' read -r RELPATH SIZE; do
  IDX=$((IDX+1))
  PREFIX="[$IDX/$TOTAL_FILES]"

  if [ "${EXISTING[$RELPATH]:-}" = "$SIZE" ]; then
    log "$PREFIX SKIP (sudah ada, ukuran cocok): $RELPATH"
    SKIP=$((SKIP+1))
    continue
  fi

  LOCAL="$STAGE_DIR/_cur_$RELPATH"
  rm -f "$LOCAL"

  adb_shell "input keyevent KEYCODE_WAKEUP" >/dev/null 2>&1

  log "$PREFIX pull (exec-out): $RELPATH ($SIZE byte)"
  if ! docker exec "$ADB_CTR" adb -s "$DEVICE" exec-out "cat '$SRC/$RELPATH'" > "$LOCAL" 2>>"$LOG"; then
    log "$PREFIX GAGAL exec-out: $RELPATH"
    echo "$RELPATH" >> "$FAILED_LIST"
    FAIL=$((FAIL+1))
    rm -f "$LOCAL"
    continue
  fi

  LOCAL_SIZE=$(stat -c%s "$LOCAL" 2>/dev/null || echo -1)
  if [ "$LOCAL_SIZE" != "$SIZE" ]; then
    log "$PREFIX GAGAL ukuran tak cocok pasca-pull: expect=$SIZE got=$LOCAL_SIZE -- $RELPATH"
    echo "$RELPATH" >> "$FAILED_LIST"
    FAIL=$((FAIL+1))
    rm -f "$LOCAL"
    continue
  fi

  log "$PREFIX upload ke HF: $RELPATH"
  if "$PY" - "$TOKEN_FILE" "$REPO_ID" "$REPO_TYPE" "$LOCAL" "$RELPATH" >>"$LOG" 2>&1 <<'PYEOF'
import sys
from huggingface_hub import HfApi
token_file, repo_id, repo_type, local, relpath = sys.argv[1:6]
api = HfApi(token=open(token_file).read().strip())
res = api.upload_file(
    path_or_fileobj=local,
    path_in_repo=relpath,
    repo_id=repo_id,
    repo_type=repo_type,
    commit_message=f"arsip VN RN7: {relpath}",
)
print(f"OK commit={getattr(res, 'oid', res)}")
PYEOF
  then
    log "$PREFIX OK: $RELPATH"
    OK=$((OK+1))
  else
    log "$PREFIX GAGAL upload HF: $RELPATH"
    echo "$RELPATH" >> "$FAILED_LIST"
    FAIL=$((FAIL+1))
  fi

  rm -f "$LOCAL"
done < "$MANIFEST"

log "=== SELESAI: OK=$OK SKIP=$SKIP FAIL=$FAIL dari $TOTAL_FILES file ==="
if [ "$FAIL" -gt 0 ]; then
  log "File GAGAL (jalankan skrip ini lagi -- yg sudah OK akan di-skip):"
  cat "$FAILED_LIST" | tee -a "$LOG"
fi

rm -f "$EXISTING_TSV"
exit 0
