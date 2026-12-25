#!/usr/bin/env bash
# manual-folder-hf-backup.sh — backup folder APA PUN dari laptop SUARAHATI
# (lewat `ssh ltap-mini`) ke dataset PRIVAT Hugging Face, satu file per satu
# waktu (BUKAN staging seluruh folder sekaligus).
#
# KENAPA satu-per-satu: disk akses-vps cuma ~4.5GB bebas (dicek 2026-12-13,
# host 85% penuh) -- folder sedona_method sendiri 32GB, jauh lebih besar dari
# ruang bebas. Pola: pull 1 file -> upload ke HF -> hapus salinan lokal ->
# lanjut file berikutnya. Disk cuma perlu nampung 1 file terbesar + margin,
# bukan seluruh folder.
#
# DIPANGGIL MANUAL (bukan cron) -- jalankan sendiri via `!` dari terminal.
# RESUMABLE: sebelum pull, dicek apakah file dgn ukuran SAMA sudah ada di
# repo HF tujuan -- kalau cocok, dilewati. Aman diulang kalau terputus di
# tengah jalan (mis. koneksi putus, laptop mati) atau mau retry file yg
# gagal (lihat ringkasan FAIL di akhir log).
#
# Pemakaian (semua argumen opsional):
#   ./manual-folder-hf-backup.sh ["D:/folder/sumber"] ["namaAkun/nama-repo"] ["dataset"]
# Default: folder sedona_method, repo warungbudina/sedona-method-backup.
# Ganti argumen 1 buat folder lain, argumen 2 buat repo tujuan lain -- token
# & akun HF yg dipakai TETAP warungbudina (sudah teraudit, scope repo.write
# terverifikasi -- lihat memori project_huggingface_api_key.md).
set -uo pipefail

SRC="${1:-D:/sedona_method}"
REPO_ID="${2:-warungbudina/sedona-method-backup}"
REPO_TYPE="${3:-dataset}"

TOKEN_FILE="$HOME/.config/huggingface/warungbudina_full-access-key.txt"
PY="$HOME/akses-vps/backup/.venv-hf/bin/python3"
STAGE_DIR="$HOME/manual-hf-staging"
LOG="$HOME/manual-hf-backup.log"
LOCK="$HOME/.manual-hf-backup.lock"

mkdir -p "$STAGE_DIR"
log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$LOG"; }

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "Sudah ada proses manual-folder-hf-backup.sh lain yang jalan -- batal." >&2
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

log "=== MULAI: src='$SRC' -> repo='$REPO_ID' (type=$REPO_TYPE) ==="

# 1. Daftar file remote (rekursif, path relatif pakai '/') via PowerShell.
#    Heredoc QUOTED ('PSEOF') supaya $root/$_ dkk TAK disubstitusi bash --
#    nilai $SRC disuntik lewat sed-replace placeholder, bukan interpolasi
#    langsung di heredoc (hindari neraka escaping \$ / backtick PowerShell
#    vs bash).
LIST_PS="$STAGE_DIR/_list.ps1"
cat > "$LIST_PS" <<'PSEOF'
$root = (Resolve-Path -LiteralPath '__SRC__').Path
Get-ChildItem -LiteralPath $root -Recurse -File | ForEach-Object {
  $rel = $_.FullName.Substring($root.Length).TrimStart('\').Replace('\','/')
  Write-Output ($rel + [char]9 + $_.Length)
}
PSEOF
SRC_PS_ESCAPED=${SRC//\'/\'\'}
sed -i "s|__SRC__|$SRC_PS_ESCAPED|" "$LIST_PS"

B64=$(iconv -f UTF-8 -t UTF-16LE "$LIST_PS" | base64 -w0)
MANIFEST="$STAGE_DIR/_manifest.tsv"
ssh ltap-mini "powershell -NoProfile -EncodedCommand $B64" 2>/dev/null \
  | grep -v '^#<\|^<Objs' | tr -d '\r' | grep -P '\t[0-9]+$' > "$MANIFEST"

TOTAL_FILES=$(wc -l < "$MANIFEST")
TOTAL_BYTES=$(awk -F'\t' '{s+=$2} END{print s+0}' "$MANIFEST")
log "manifest: $TOTAL_FILES file, total $TOTAL_BYTES byte (~$(awk "BEGIN{printf \"%.2f\", $TOTAL_BYTES/1e9}") GB)"

if [ "$TOTAL_FILES" -eq 0 ]; then
  log "FATAL: manifest kosong -- cek path '$SRC' benar & laptop (ltap-mini) reachable."
  exit 1
fi

# 2. Guard disk: pastikan ruang bebas akses-vps cukup utk file TERBESAR di
#    manifest + margin 500MB (bukan utk seluruh folder -- lihat alasan di atas).
MAX_FILE_SIZE=$(awk -F'\t' 'BEGIN{m=0} {if($2>m)m=$2} END{print m+0}' "$MANIFEST")
AVAIL_BYTES=$(df --output=avail -B1 "$STAGE_DIR" | tail -1 | tr -d ' ')
NEED_BYTES=$((MAX_FILE_SIZE + 500*1024*1024))
if [ "$AVAIL_BYTES" -lt "$NEED_BYTES" ]; then
  log "FATAL: disk akses-vps cuma $((AVAIL_BYTES/1024/1024))MB bebas, file terbesar manifest $((MAX_FILE_SIZE/1024/1024))MB -- tak aman lanjut."
  exit 1
fi

# 3. Pastikan repo tujuan ada (private, exist_ok) + ambil daftar file+ukuran
#    yg SUDAH ada di repo (buat logika skip/resume di langkah 4).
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

# 4. Loop per file: skip kalau ukuran remote sudah cocok; else pull -> upload
#    -> hapus salinan lokal segera (disk kecil, lihat guard di langkah 2).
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

  SAFE_NAME=$(echo "$RELPATH" | tr '/' '_')
  LOCAL="$STAGE_DIR/_cur_$SAFE_NAME"
  rm -f "$LOCAL"

  log "$PREFIX pull: $RELPATH ($SIZE byte)"
  if ! scp -q "ltap-mini:${SRC}/${RELPATH}" "$LOCAL" 2>>"$LOG"; then
    log "$PREFIX GAGAL scp: $RELPATH"
    echo "$RELPATH" >> "$FAILED_LIST"
    FAIL=$((FAIL+1))
    rm -f "$LOCAL"
    continue
  fi

  LOCAL_SIZE=$(stat -c%s "$LOCAL" 2>/dev/null || echo -1)
  if [ "$LOCAL_SIZE" != "$SIZE" ]; then
    log "$PREFIX GAGAL ukuran tak cocok pasca-scp: expect=$SIZE got=$LOCAL_SIZE -- $RELPATH"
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
    commit_message=f"manual backup: {relpath}",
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
  log "File GAGAL (jalankan skrip ini lagi dgn argumen sama utk retry otomatis -- yg sudah OK akan di-skip):"
  cat "$FAILED_LIST" | tee -a "$LOG"
fi

rm -f "$LIST_PS" "$EXISTING_TSV"
exit 0
