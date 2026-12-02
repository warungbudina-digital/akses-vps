#!/usr/bin/env bash
# rn7-audiorecorder-sync.sh — pindahkan hasil rekam app "Audio Recorder"
# (com.dimowner.audiorecorder, F-Droid) dari folder PRIVAT app (scoped
# storage, app ini TAK PUNYA pengaturan "save location" sendiri -- dikonfirmasi
# langsung di Settings-nya + keluhan pengguna lain 2026-11-04) ke folder publik
# Download/voice-audio-recorder yang diminta user, supaya file gampang diambil
# (adb pull / akses file manager / dipakai pipeline konten lain).
# Tujuan: Movies/voice-audio-recorder (BUKAN Download/ -- diganti 7/11 atas
# permintaan user, folder Download/ lama ditinggal kosong apa adanya).
#
# Jalan dari akses-vps (BUKAN Termux on-device) -- pola sama rn7-health-report.sh:
# adb-over-WireGuard via container tool-appium, dipanggil cron di hub (Linux
# biasa, nol Doze/app-freeze) lebih andal drpd cron DI DALAM Android/Termux
# (lihat memori project_rn7_markor_gdrive_sync.md: crond Termux TERBUKTI
# berhenti tick krn Android freeze proses -- jangan ulangi pola itu di sini).
#
# `mv` (bukan cp+rm): atomik, otomatis "nol file baru" di run berikutnya tanpa
# perlu state terpisah. Tabrakan nama (app reuse "Record-N.wav") ditangani
# dgn suffix timestamp SEBELUM overwrite.
#
# No-op aman kalau RN7 tak terjangkau (device Doze/tak dicas, wajar -- lihat
# rn7-health-report.sh) ATAU folder sumber kosong. Exit selalu 0 (dipanggil
# cron, jangan bikin noise/alert utk kondisi normal).
set -uo pipefail

RN7_IP="${RN7_IP:-10.66.66.6}"
ADB_CTR="${ADB_CTR:-tool-appium-appium-1}"
SRC_DIR="/storage/emulated/0/Android/data/com.dimowner.audiorecorder/files/Music/records"
DST_DIR="/sdcard/Movies/voice-audio-recorder"
LOG="$HOME/rn7-audiorecorder-sync.log"

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$LOG" >&2; }
[ -f "$LOG" ] && [ "$(wc -l <"$LOG")" -gt 500 ] && tail -200 "$LOG" >"$LOG.tmp" && mv "$LOG.tmp" "$LOG"

docker exec -i "$ADB_CTR" adb connect "${RN7_IP}:5555" >/dev/null 2>&1
UDID="$(docker exec -i "$ADB_CTR" adb devices | awk -v ip="${RN7_IP}:" '$1 ~ "^"ip && $2=="device"{print $1; exit}')"
if [ -z "$UDID" ]; then
  log "RN7 tak terjangkau adb (Doze/tak dicas) -- no-op, normal."
  exit 0
fi

RESULT="$(docker exec -i "$ADB_CTR" adb -s "$UDID" shell "
  SRC='$SRC_DIR'; DST='$DST_DIR'
  mkdir -p \"\$DST\"
  n=0
  for f in \"\$SRC\"/*.wav \"\$SRC\"/*.m4a \"\$SRC\"/*.3gp; do
    [ -e \"\$f\" ] || continue
    base=\$(basename \"\$f\")
    dest=\"\$DST/\$base\"
    if [ -e \"\$dest\" ]; then
      ext=\${base##*.}; stem=\${base%.*}
      dest=\"\$DST/\${stem}_\$(date +%s).\${ext}\"
    fi
    mv \"\$f\" \"\$dest\" && n=\$((n+1))
  done
  echo MOVED=\$n
" 2>&1)"

MOVED="$(echo "$RESULT" | grep -o 'MOVED=[0-9]*' | cut -d= -f2)"
if [ -z "$MOVED" ]; then
  log "GAGAL jalankan sync (output tak terduga): $(echo "$RESULT" | tail -3)"
  exit 0
fi
if [ "$MOVED" -gt 0 ]; then
  log "sync OK: $MOVED file dipindah ke $DST_DIR"
else
  log "sync OK: 0 file baru (normal, tak ada rekaman baru)."
fi
