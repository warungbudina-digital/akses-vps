#!/usr/bin/env bash
# rn7-setup-ssh-receiver.sh — siapkan RN7 (Termux) sbg penerima file audio
# dari Infinix via WiFi lokal langsung (tanpa hub), bagian dari revisi
# "pindahkan rekaman voice-over ke Infinix" (permintaan user 19/11).
# Set password SSH Termux + jalankan sshd (port 8022) + tampilkan IP lokal RN7
# supaya Infinix bisa `scp`/`sftp` langsung ke folder
# /sdcard/Movies/voice-audio-recorder (path yang sama yg sudah dipantau
# pipeline hub). Dijalankan manual via ! -- ini set kredensial + expose
# service jaringan, classifier auto-mode blokir ini by design.
set -euo pipefail

RN7_IP="${RN7_IP:-10.66.66.6}"
ADB_CTR="${ADB_CTR:-tool-appium-appium-1}"
adb() { docker exec -i "$ADB_CTR" adb -s "${RN7_IP}:5555" "$@"; }

PASS="${1:-}"
if [ -z "$PASS" ]; then
  PASS="RecAudio$(date +%s | tail -c 6)!"
fi

echo "== Password SSH Termux akan diset ke: $PASS =="
echo "(simpan ini -- dipakai nanti dari sisi Infinix utk scp/sftp)"
echo

adb shell "am startservice --user 0 -n com.termux/com.termux.app.RunCommandService -a com.termux.RUN_COMMAND --es com.termux.RUN_COMMAND_PATH '/data/data/com.termux/files/usr/bin/bash' --esa com.termux.RUN_COMMAND_ARGUMENTS '-lc,set -e; printf \"%s\\n%s\\n\" \"$PASS\" \"$PASS\" | passwd > /data/data/com.termux/files/home/ssh-setup.log 2>&1; mkdir -p /data/data/com.termux/files/home/.ssh /sdcard/Movies/voice-audio-recorder; pkill sshd 2>/dev/null || true; sshd; sleep 1; (netstat -tlnp 2>/dev/null || ss -tlnp 2>/dev/null) | grep 8022 >> /data/data/com.termux/files/home/ssh-setup.log; whoami >> /data/data/com.termux/files/home/ssh-setup.log; echo SETUP_DONE >> /data/data/com.termux/files/home/ssh-setup.log' --ez com.termux.RUN_COMMAND_BACKGROUND true"

sleep 6
echo "== Hasil setup =="
adb shell "cat /data/data/com.termux/files/home/ssh-setup.log 2>/dev/null"
echo
echo "== IP lokal RN7 (WiFi) =="
adb shell "ip addr show wlan0 | grep 'inet '"
echo
echo "Dari Infinix nanti (kalau punya Termux/ssh client), transfer dgn:"
echo "  scp -P 8022 <file> <username-dari-whoami-diatas>@<IP-RN7-diatas>:/sdcard/Movies/voice-audio-recorder/"
echo "Password: isi sesuai yang ditampilkan di atas."
