#!/usr/bin/env bash
# rn7-template-hf-backup.sh — backup KEDUA raw-template ke Hugging Face
# (dataset privat warungbudina/rn7-raw-template-backup), MITIGASI risiko
# rclone shared client_id Gdrive yang ditargetkan retire selama 2026 (warning
# NOTICE muncul tiap run rn7-template-sync.sh/orchestrator -- lihat memori
# project_viral_analyzer.md + project_rn7_markor_gdrive_sync.md).
#
# Sumber data: $HOME/rn7-template-staging/ -- staging lokal yg SAMA dipakai
# rn7-template-sync.sh (sudah dijaga up-to-date oleh rclone copy dari Gdrive
# tiap cron tick), jadi skrip ini TAK perlu rclone sendiri, cuma upload apa
# yg sudah ada di staging.
#
# Token: ~/.config/huggingface/warungbudina_full-access-key.txt (akun sudah
# lama diaudit, scope repo.write terverifikasi -- akun claw810 yg baru
# ditemukan 17/11 TERNYATA token fine-grained-nya GAGAL buat repo baru [401]
# walau listing permission bilang repo.write ada; warungbudina dipakai
# sbg gantinya, lihat project_huggingface_api_key.md).
#
# venv terisolasi (HOST ini sengaja TANPA pip sistem -- lihat konvensi
# harvest-rn7-chatgpt.py), dibuat sekali: ~/akses-vps/backup/.venv-hf/
#
# No-op aman kalau staging kosong/belum ada. Exit selalu 0 (dipanggil cron).
set -uo pipefail

STAGING="$HOME/rn7-template-staging"
TOKEN_FILE="$HOME/.config/huggingface/warungbudina_full-access-key.txt"
REPO_ID="warungbudina/rn7-raw-template-backup"
PY="$HOME/akses-vps/backup/.venv-hf/bin/python3"
LOG="$HOME/rn7-template-hf-backup.log"

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$LOG" >&2; }
[ -f "$LOG" ] && [ "$(wc -l <"$LOG")" -gt 500 ] && tail -200 "$LOG" >"$LOG.tmp" && mv "$LOG.tmp" "$LOG"

if [ ! -d "$STAGING" ] || [ -z "$(ls -A "$STAGING" 2>/dev/null)" ]; then
  log "staging kosong/belum ada -- no-op (jalankan rn7-template-sync.sh dulu)."
  exit 0
fi

# timeout 600s di bawah: upload xet pernah macet 6+ hari tanpa progres
# (koneksi TCP established tapi 0% CPU selamanya) -- staging cuma beberapa
# MB, 10 menit jauh lebih dari cukup utk upload normal, jadi rc=124 di log
# berarti genuinely macet lagi, bukan lambat. rn7-template-sync.sh (caller)
# yang pegang flock, jadi timeout di sini cukup, tak perlu lock kedua.

OUT="$(timeout 600 "$PY" - "$STAGING" "$TOKEN_FILE" "$REPO_ID" <<'PYEOF'
import sys
from huggingface_hub import HfApi

staging, token_file, repo_id = sys.argv[1], sys.argv[2], sys.argv[3]
api = HfApi(token=open(token_file).read().strip())
res = api.upload_folder(
    repo_id=repo_id,
    repo_type="dataset",
    folder_path=staging,
    commit_message="sync raw-template (hub cron)",
)
print(f"OK commit={getattr(res, 'oid', res)}")
PYEOF
2>&1)"
RC=$?
log "upload rc=$RC: $(echo "$OUT" | tail -3)"
exit 0
