#!/usr/bin/env bash
# infinix-stage-audio.sh — pindahkan rekaman baru dari folder PRIVAT app
# Audio Recorder di Infinix ke folder publik outbox, supaya Termux (yg
# TAK BISA akses folder privat app lain -- scoped storage Android 11+,
# dikonfirmasi live 19/11, lihat memori
# project_infinix_rn7_audio_direct_transfer.md) bisa melanjutkan dgn
# `transfer-audio` di Termux.
#
# WAJIB via adb shell (bukan Termux): shell (uid 2000) anggota grup Linux
# sdcard_rw yg sama dgn pemilik file, jadi bisa baca+tulis bebas di folder
# privat app -- Termux sbg app biasa TIDAK, bahkan dgn MANAGE_EXTERNAL_STORAGE
# (diuji live, tetap "Permission denied"). Fitur "Save as..." bawaan app
# JUGA TERBUKTI TAK BEKERJA (file tak pernah muncul di mana pun stlh
# dikonfirmasi "Yes") -- bukan alternatif yg valid.
#
# TIDAK ada byte audio yang meninggalkan Infinix di skrip ini -- murni
# reorganisasi file LOKAL di Infinix sendiri. Transfer sungguhan ke RN7
# dilakukan terpisah, manual, oleh user via `transfer-audio` di Termux.
set -uo pipefail

INFINIX_WG_IP="${INFINIX_WG_IP:-10.66.66.2}"
ADB_CTR="${ADB_CTR:-tool-appium-appium-1}"
PRIVATE_SRC="/storage/emulated/0/Android/data/com.dimowner.audiorecorder/files/Music/records"
OUTBOX="/sdcard/Movies/voice-audio-recorder-outbox"

echo "== Scan port adb wireless-debugging Infinix =="
PORT="$(nmap -Pn -p1-65535 --open "$INFINIX_WG_IP" 2>/dev/null | awk -F/ '/tcp open/{print $1}' | head -1)"
if [ -z "$PORT" ]; then
  echo "GAGAL: tak ada port adb terbuka. Pastikan Wireless debugging ON di Infinix."
  exit 1
fi
INFI="${INFINIX_WG_IP}:${PORT}"

echo "== Connect =="
docker exec -i "$ADB_CTR" adb connect "$INFI"
if ! docker exec -i "$ADB_CTR" adb devices | grep -q "^${INFI}[[:space:]]device"; then
  echo "GAGAL connect -- mungkin perlu pairing ulang (lihat pairing code di Infinix: Settings > Developer options >"
  echo "Wireless debugging > Pair device with pairing code), lalu:"
  echo "  docker exec -i $ADB_CTR adb pair ${INFINIX_WG_IP}:<port-pairing> <kode>"
  exit 1
fi

infi() { docker exec -i "$ADB_CTR" adb -s "$INFI" shell "$1"; }

infi "mkdir -p $OUTBOX"
BEFORE="$(infi "ls $OUTBOX 2>/dev/null | wc -l" | tr -d '\r\n ')"
infi "shopt -s nullglob 2>/dev/null; cd $PRIVATE_SRC 2>/dev/null && mv *.wav *.m4a *.3gp $OUTBOX/ 2>/dev/null"
AFTER="$(infi "ls $OUTBOX 2>/dev/null | wc -l" | tr -d '\r\n ')"
MOVED=$((AFTER - BEFORE))

if [ "$MOVED" -gt 0 ]; then
  echo "BERHASIL: $MOVED file baru dipindah ke outbox lokal Infinix."
  echo "Sekarang buka Termux di Infinix, ketik: transfer-audio"
else
  echo "Tidak ada rekaman baru untuk di-stage."
fi
