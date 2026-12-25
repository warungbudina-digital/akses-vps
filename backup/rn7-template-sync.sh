#!/usr/bin/env bash
# rn7-template-sync.sh — sinkronisasi raw-template Gdrive -> Markor RN7,
# JALAN DARI HUB (bukan Termux RN7 lagi). Menggantikan crond/
# termux-job-scheduler di RN7 yang terbukti berulang kali mati/dibekukan
# karena tekanan RAM device (lihat memori project_rn7_system_storage_audit.md
# + project_rn7_markor_gdrive_sync.md — insiden 3/11, 9/11, tren memburuk
# 17/11). Pola sama rn7-audiorecorder-sync.sh: cron di hub (Linux biasa, nol
# Doze/app-freezer/LMK) -> adb ke RN7, TAK ADA proses menetap di device yang
# bisa jadi korban low-memory-killer.
#
# Alur: rclone copy gfootage:raw-template/ (sama remote dipakai
# push_reproduction_template() di orchestrator.py) -> staging lokal hub
# (cache incremental, rclone sendiri yg skip file tak berubah) -> tar lewat
# stdin ke dalam container tool-appium (docker cp TERBUKTI tak jalan di
# sandbox eksekusi ini -- exit 0 tapi file tak pernah benar2 masuk, lihat
# memori project_rn7_markor_gdrive_sync.md; tar-over-`docker exec -i` adalah
# gantinya, WAJIB -i sama seperti gotcha pipe-stdin lain di proyek ini) ->
# adb push (satu kali, lintas seluruh folder, jauh lebih cepat drpd ratusan
# `adb shell cat >` per file) -> hapus staging sementara di dalam container.
#
# No-op aman kalau RN7 tak terjangkau. Exit selalu 0 (dipanggil cron).
set -uo pipefail

RN7_IP="${RN7_IP:-10.66.66.6}"
ADB_CTR="${ADB_CTR:-tool-appium-appium-1}"
STAGING="$HOME/rn7-template-staging"
CTR_TMP="/tmp/rn7-template-push"
DST_DIR="/sdcard/Documents/markor/raw-template"
LOG="$HOME/rn7-template-sync.log"

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$LOG" >&2; }
[ -f "$LOG" ] && [ "$(wc -l <"$LOG")" -gt 500 ] && tail -200 "$LOG" >"$LOG.tmp" && mv "$LOG.tmp" "$LOG"

# Lock non-blocking -- cron tiap jam TAK BOLEH tumpuk kalau siklus sebelumnya
# (termasuk hf-backup di bawah) masih jalan/macet. Insiden nyata 24/11:
# upload HF macet 6+ hari (koneksi xet nyangkut tanpa progres) jadi proses
# zombie permanen -- cron tetap sukses tiap jam krn tiap tick PID baru tanpa
# lock, tapi zombie menumpuk diam-diam. Skip (bukan tunggu) kalau terkunci,
# konsisten dgn filosofi "no-op aman" skrip ini.
LOCK="$HOME/.rn7-template-sync.lock"
exec 9>"$LOCK"
if ! flock -n 9; then
  log "siklus sebelumnya masih jalan/terkunci -- skip (no-op aman)."
  exit 0
fi

docker exec -i "$ADB_CTR" adb connect "${RN7_IP}:5555" >/dev/null 2>&1
UDID="$(docker exec -i "$ADB_CTR" adb devices | awk -v ip="${RN7_IP}:" '$1 ~ "^"ip && $2=="device"{print $1; exit}')"
if [ -z "$UDID" ]; then
  # Coba pulihkan dari status "offline" (beda dari tak-terhubung sama
  # sekali) -- ditemukan NYATA 17/11 pasca reboot RN7: adb server nyangkut
  # di "offline", tanpa ini sync no-op SELAMANYA sampai ada yg kill-server
  # manual. Urutan sama persis fix manual yg terbukti jalan.
  docker exec -i "$ADB_CTR" adb disconnect "${RN7_IP}:5555" >/dev/null 2>&1
  docker exec -i "$ADB_CTR" adb kill-server >/dev/null 2>&1
  docker exec -i "$ADB_CTR" adb connect "${RN7_IP}:5555" >/dev/null 2>&1
  UDID="$(docker exec -i "$ADB_CTR" adb devices | awk -v ip="${RN7_IP}:" '$1 ~ "^"ip && $2=="device"{print $1; exit}')"
fi
if [ -z "$UDID" ]; then
  log "RN7 tak terjangkau adb (Doze/tak dicas/offline-stuck) -- no-op, normal."
  exit 0
fi

mkdir -p "$STAGING"
# rclone sync (BUKAN copy, lihat insiden 11/12 memori project_rn7_markor_gdrive_sync.md):
# copy cuma nambah/update, nol hapus file lokal yg sudah hilang dari remote --
# job yg dihapus dari Gdrive tetap nyangkut di staging ini TANPA batas waktu,
# lalu diulang tar+push ke RN7 TIAP cron tick (30mnt), bikin reset job
# "kembali hidup" sendiri walau sumbernya sudah kosong. sync menyamakan
# staging 1:1 ke Gdrive tiap tick, jadi penghapusan di Gdrive ikut hilang di
# sini juga (dan otomatis tak lagi ter-push ke RN7 di run berikutnya).
RC_OUT="$(rclone sync gfootage:raw-template/ "$STAGING" --stats-one-line 2>&1)"
RC_RC=$?
log "rclone sync rc=$RC_RC: $RC_OUT"
if [ "$RC_RC" -ne 0 ]; then
  log "rclone gagal -- lewati push, coba lagi siklus berikutnya."
  exit 0
fi

docker exec -i "$ADB_CTR" rm -rf "$CTR_TMP" >/dev/null 2>&1
docker exec -i "$ADB_CTR" mkdir -p "$CTR_TMP" >/dev/null 2>&1
tar -C "$STAGING" -cf - . | docker exec -i "$ADB_CTR" tar -C "$CTR_TMP" -xf -
if [ $? -ne 0 ]; then
  log "GAGAL tar staging ke container -- lewati push."
  exit 0
fi

# Hapus dulu isi tujuan di RN7 sebelum push (BUKAN cuma push biasa, lihat
# insiden 12/12 memori project_rn7_markor_gdrive_sync.md): adb push itu
# ADDITIVE ONLY, nol hapus file RN7 yg sudah tak ada di staging -- staging
# sendiri sudah benar jadi mirror 1:1 Gdrive (rclone sync, fix 11/12), tapi
# tanpa rm ini file basi yg sudah dihapus dari Gdrive akan nyangkut
# SELAMANYA di RN7 walau sync berikutnya jalan sempurna. rm lalu push
# ulang = push jadi mirror juga, konsisten filosofi "sync" skrip ini.
docker exec -i "$ADB_CTR" adb -s "$UDID" shell "rm -rf '$DST_DIR'" >/dev/null 2>&1

PUSH_OUT="$(docker exec -i "$ADB_CTR" adb -s "$UDID" push "$CTR_TMP/." "$DST_DIR" 2>&1)"
PUSH_RC=$?
docker exec -i "$ADB_CTR" rm -rf "$CTR_TMP" >/dev/null 2>&1

if [ "$PUSH_RC" -eq 0 ]; then
  log "push OK ke $DST_DIR: $(echo "$PUSH_OUT" | tail -1)"
else
  log "GAGAL adb push (rc=$PUSH_RC): $(echo "$PUSH_OUT" | tail -3)"
fi

# Backup KEDUA ke HF dataset privat (independen dari hasil push RN7 di atas --
# staging sudah fresh dari rclone copy barusan, worth dibackup terlepas RN7
# reachable atau tidak). Mitigasi risiko rclone client_id Gdrive retirement.
#HFBACKUP-NONAKTIF-20261213-user-revisi-sedona-method# bash "$(dirname "$0")/rn7-template-hf-backup.sh"

exit 0
