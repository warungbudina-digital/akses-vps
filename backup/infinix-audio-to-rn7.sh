#!/usr/bin/env bash
# infinix-audio-to-rn7.sh — transfer hasil rekam app "Audio Recorder"
# (com.dimowner.audiorecorder) dari Infinix LANGSUNG ke RN7 via WiFi lokal
# (scp phone-to-phone, port 8022), BUKAN lewat tunnel WireGuard hub -- sesuai
# permintaan user 19/11 (app lebih kompatibel di Infinix drpd RN7, lihat
# memori project_rn7_audiorecorder_mic_audit.md).
#
# Hub cuma jadi "remote control" (kirim adb command ke KEDUA device via
# WireGuard) -- byte file-nya sendiri jalan Infinix->RN7 LANGSUNG di WiFi
# lokal "ruang tamu" (192.168.60.0/24), nol tergantung uptime hub utk
# transfer itu sendiri.
#
# ARSITEKTUR DUA TAHAP (wajib, terbukti via uji live 19/11):
# 1) STAGING via `adb shell mv` (bukan Termux!) -- folder rekam app
#    (/storage/emulated/0/Android/data/com.dimowner.audiorecorder/...) itu
#    scoped-storage PRIVAT ANDROID 11+; app LAIN (termasuk Termux, yg di
#    Infinix TIDAK rooted/production-build ROM) sama sekali TAK BISA lihat
#    isinya -- dibuktikan live: `ls` dari dalam Termux kosong walau file ADA,
#    sedangkan `adb shell` (uid shell, member grup sdcard_rw yg sama dgn
#    pemilik file) BISA baca+tulis bebas di situ. Makanya tahap pemindahan
#    privat->publik WAJIB lewat adb shell langsung, SEBELUM Termux terlibat.
# 2) SCP dari folder publik (TERTIX_OUTBOX, sudah visible ke Termux krn di
#    luar /Android/data/) -- dikendalikan via UI automation (`input text` +
#    screenshot verifikasi), BUKAN RUN_COMMAND: Infinix ROM stock, `adb root`
#    ditolak ("adbd cannot run as root in production builds"), dan
#    `pm grant com.android.shell com.termux.permission.RUN_COMMAND` kena
#    SecurityException (shell tak pernah declare izin itu) -- beda total dgn
#    RN7 yg custom ROM rooted. `input text` sesekali DROP karakter kalau
#    dikirim sbg satu string panjang -- pecah jadi beberapa `input text`
#    pendek (~10-20 char) + jeda 1dtk terbukti reliable.
#
# Port adb wireless-debugging Infinix GANTI tiap toggle -- scan dulu via
# nmap (pola sama project_infinix_streaming_setup.md).
#
# Verifikasi real (bukan cuma trust exit code): byte size RN7 vs Infinix
# WAJIB sama (shell RN7 bisa `ls -la` bebas krn RN7 rooted).
set -uo pipefail

RN7_IP="${RN7_IP:-10.66.66.6}"
RN7_LAN_IP="${RN7_LAN_IP:-192.168.60.216}"
INFINIX_WG_IP="${INFINIX_WG_IP:-10.66.66.2}"
ADB_CTR="${ADB_CTR:-tool-appium-appium-1}"
SSH_USER="${SSH_USER:-u0_a426}"
SSH_PASS="${SSH_PASS:?Set SSH_PASS= password sshd Termux RN7 (lihat output rn7-setup-ssh-receiver.sh)}"
PRIVATE_SRC="/storage/emulated/0/Android/data/com.dimowner.audiorecorder/files/Music/records"
OUTBOX="/sdcard/Movies/voice-audio-recorder-outbox"
DST_DIR="/sdcard/Movies/voice-audio-recorder"

rn7() { docker exec -i "$ADB_CTR" adb -s "${RN7_IP}:5555" shell "$1"; }

echo "== 1. Scan port adb wireless-debugging Infinix (${INFINIX_WG_IP}) =="
PORT="$(nmap -Pn -p1-65535 --open "$INFINIX_WG_IP" 2>/dev/null | awk -F/ '/tcp open/{print $1}' | head -1)"
if [ -z "$PORT" ]; then
  echo "GAGAL: tak ada port adb terbuka di Infinix. Pastikan Wireless debugging ON + Infinix online di WiFi."
  exit 1
fi
echo "Port ditemukan: $PORT"
INFI="${INFINIX_WG_IP}:${PORT}"

echo "== 2. Connect adb ke Infinix =="
docker exec -i "$ADB_CTR" adb connect "$INFI"
if ! docker exec -i "$ADB_CTR" adb devices | grep -q "^${INFI}[[:space:]]device"; then
  echo "GAGAL connect (mungkin perlu pairing ulang -- lihat pairing code di Infinix: Settings > Developer options >"
  echo "Wireless debugging > Pair device with pairing code, lalu: docker exec -i $ADB_CTR adb pair ${INFINIX_WG_IP}:<port-pairing> <kode>)"
  exit 1
fi

infi() { docker exec -i "$ADB_CTR" adb -s "$INFI" shell "$1"; }

echo "== 3. STAGING: pindah file privat -> folder publik (via adb shell, bukan Termux) =="
infi "mkdir -p $OUTBOX"
infi "shopt -s nullglob 2>/dev/null; cd $PRIVATE_SRC 2>/dev/null && mv *.wav *.m4a *.3gp $OUTBOX/ 2>/dev/null"

echo "== 4. Manifest file outbox (nama+ukuran, via adb shell -- ground truth sebelum transfer) =="
MANIFEST="$(infi "cd $OUTBOX 2>/dev/null && for f in *; do [ -f \"\$f\" ] && stat -c '%n %s' \"\$f\"; done")"
MANIFEST="$(echo "$MANIFEST" | tr -d '\r' | sed '/^$/d')"
if [ -z "$MANIFEST" ]; then
  echo "TAK ADA FILE BARU di Infinix -- selesai, no-op."
  exit 0
fi
echo "$MANIFEST"
TOTAL_MB=$(( $(echo "$MANIFEST" | awk '{s+=$2} END{print s+0}') / 1000000 ))
echo "Total: $(echo "$MANIFEST" | wc -l) file, ~${TOTAL_MB}MB"

echo "== 5. Buka Termux + scp seluruh isi outbox (UI automation) =="
infi "am start -n com.termux/com.termux.app.TermuxActivity"
sleep 3

type_text() { infi "input text '$1'"; sleep 1; }
enter() { infi "input keyevent 66"; sleep 1; }

type_text "cd"; enter
type_text "cd%s${OUTBOX}"; enter
type_text "scp%s-P%s8022%s-o%sStrictHostKeyChecking=no%s*%s${SSH_USER}@${RN7_LAN_IP}:${DST_DIR}/"; enter
sleep 2
type_text "$SSH_PASS"; enter
# tunggu transfer -- dinamis berdasar ukuran (asumsi WiFi lokal >=2MB/s, lantai 8dtk)
WAIT=$(( TOTAL_MB / 2 + 8 ))
echo "Menunggu ${WAIT}dtk utk transfer selesai..."
sleep "$WAIT"

echo "== 6. Verifikasi per-file (byte size RN7 vs Infinix) + auto-hapus yang cocok =="
DELETED=0
KEPT=0
while read -r name size; do
  [ -z "$name" ] && continue
  rn7_size="$(rn7 "stat -c%s \"$DST_DIR/$name\" 2>/dev/null" | tr -d '\r\n ')"
  if [ "$rn7_size" = "$size" ]; then
    infi "rm \"$OUTBOX/$name\""
    echo "  OK  $name ($size bytes match) -> dihapus dari outbox Infinix."
    DELETED=$((DELETED+1))
  else
    echo "  !!  $name (lokal=$size, RN7=${rn7_size:-tidak-ada}) -> TAK cocok, DIBIARKAN di outbox (coba lagi run berikutnya)."
    KEPT=$((KEPT+1))
  fi
done <<< "$MANIFEST"

echo "== Ringkasan =="
echo "Terverifikasi+terhapus: $DELETED file. Dibiarkan (belum cocok): $KEPT file."
if [ "$KEPT" -gt 0 ]; then
  echo "Kemungkinan transfer belum selesai/gagal sebagian -- jalankan skrip ini lagi, file yg tersisa akan dicoba ulang"
  echo "(scp menimpa file yg sama, aman diulang)."
fi
