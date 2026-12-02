#!/usr/bin/env bash
# rn7-voice-enhance.sh — proses otomatis tiap rekaman voice-over baru yang
# masuk ke RN7 (dari Infinix via `transfer-audio`, lihat memori
# project_infinix_rn7_audio_direct_transfer.md) jadi versi "halus": potong
# rumble frekuensi rendah, redam frekuensi tajam, noise reduction ringan,
# kompresi halus, naikkan volume ke level nyaman (-18 LUFS). Rangkaian filter
# dikonfirmasi langsung oleh user (19/11) via contoh A/B sebelum dijadikan
# otomatis -- JANGAN ubah rangkaian filter tanpa konfirmasi ulang.
#
# Jalan dari hub (bukan on-device) -- pola sama rn7-audiorecorder-sync.sh:
# pull via adb exec-out, proses ffmpeg di hub (CPU jauh lebih kuat dari HP),
# push hasil balik. File asli TAK PERNAH dihapus/ditimpa -- versi halus
# selalu file BARU dgn suffix "-HALUS" sebelum ekstensi.
#
# Idempoten: skip file yang sudah punya pasangan "-HALUS" (jadi aman
# dipanggil cron berkala, tak proses ulang yang sudah pernah).
#
# No-op aman kalau RN7 tak terjangkau ATAU tak ada file baru. Exit selalu 0.
set -uo pipefail

RN7_IP="${RN7_IP:-10.66.66.6}"
ADB_CTR="${ADB_CTR:-tool-appium-appium-1}"
DIR="/sdcard/Movies/voice-audio-recorder"
LOG="$HOME/rn7-voice-enhance.log"
TMPDIR="$(mktemp -d)"
trap 'rm -rf "$TMPDIR"' EXIT

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$LOG" >&2; }
[ -f "$LOG" ] && [ "$(wc -l <"$LOG")" -gt 500 ] && tail -200 "$LOG" >"$LOG.tmp" && mv "$LOG.tmp" "$LOG"

adb_() { docker exec -i "$ADB_CTR" adb -s "${RN7_IP}:5555" "$@"; }

adb_ connect >/dev/null 2>&1 || true
UDID="$(docker exec -i "$ADB_CTR" adb devices | awk -v ip="${RN7_IP}:" '$1 ~ "^"ip && $2=="device"{print $1; exit}')"
if [ -z "$UDID" ]; then
  log "RN7 tak terjangkau adb -- no-op, normal."
  exit 0
fi

# Daftar semua file audio di folder, exclude yang sudah "-HALUS"
# PENTING: baca ke array dgn mapfile (bukan `while read <<<`) -- `docker
# exec -i` DI DALAM loop body mencuri stdin loop kalau dipakai while-read,
# bikin loop berhenti diam2 di iterasi ke-2 (dikonfirmasi live via bash -x,
# 19/11). for-over-array nol masalah ini krn tak baca stdin per iterasi.
mapfile -t FILE_ARR < <(docker exec -i "$ADB_CTR" adb -s "$UDID" shell "cd '$DIR' 2>/dev/null && for f in *.wav *.m4a *.3gp; do [ -f \"\$f\" ] && echo \"\$f\"; done" 2>/dev/null | tr -d '\r')

PROCESSED=0
for name in "${FILE_ARR[@]}"; do
  [ -z "$name" ] && continue
  case "$name" in
    *-HALUS.wav|*-HALUS.m4a|*-HALUS.3gp) continue ;;
  esac
  ext="${name##*.}"
  stem="${name%.*}"
  halus_name="${stem}-HALUS.${ext}"

  # skip kalau versi halus sudah ada (< /dev/null jaga2 meski sudah for-loop)
  EXISTS="$(docker exec -i "$ADB_CTR" adb -s "$UDID" shell "[ -f '$DIR/$halus_name' ] && echo yes || echo no" < /dev/null | tr -d '\r\n')"
  [ "$EXISTS" = "yes" ] && continue

  log "Proses: $name -> $halus_name"
  SRC_LOCAL="$TMPDIR/src_$$_${RANDOM}.${ext}"
  OUT_LOCAL="$TMPDIR/out_$$_${RANDOM}.${ext}"

  docker exec -i "$ADB_CTR" adb -s "$UDID" exec-out cat "$DIR/$name" < /dev/null > "$SRC_LOCAL" 2>/dev/null
  if [ ! -s "$SRC_LOCAL" ]; then
    log "  GAGAL pull $name (kosong), skip."
    continue
  fi

  if ! ffmpeg -v error -y -i "$SRC_LOCAL" -af "highpass=f=70,afftdn=nf=-20:nr=8,treble=g=-4:f=7500,acompressor=threshold=-20dB:ratio=2.5:attack=20:release=300:makeup=2,loudnorm=I=-18:TP=-2:LRA=9" "$OUT_LOCAL" < /dev/null 2>>"$LOG"; then
    log "  GAGAL proses ffmpeg $name, skip."
    continue
  fi

  docker exec -i "$ADB_CTR" adb -s "$UDID" shell "cat > '$DIR/$halus_name'" < "$OUT_LOCAL"
  SZ_REMOTE="$(docker exec -i "$ADB_CTR" adb -s "$UDID" shell "stat -c%s '$DIR/$halus_name' 2>/dev/null" < /dev/null | tr -d '\r\n')"
  SZ_LOCAL="$(stat -c%s "$OUT_LOCAL" 2>/dev/null)"
  if [ "$SZ_REMOTE" = "$SZ_LOCAL" ]; then
    log "  OK: $halus_name ($SZ_REMOTE bytes, terverifikasi)."
    PROCESSED=$((PROCESSED+1))
  else
    log "  !! ukuran tak cocok ($SZ_LOCAL vs $SZ_REMOTE), hapus hasil gagal."
    docker exec -i "$ADB_CTR" adb -s "$UDID" shell "rm -f '$DIR/$halus_name'" < /dev/null
  fi
  rm -f "$SRC_LOCAL" "$OUT_LOCAL"
done

if [ "$PROCESSED" -gt 0 ]; then
  log "Selesai: $PROCESSED file baru diproses jadi versi halus."
fi
exit 0
