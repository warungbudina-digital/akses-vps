#!/usr/bin/env bash
# stb-proxy-watchdog.sh (hub) — ensures the STB's WireGuard tunnel + SOCKS5
# proxy are up, by running the idempotent ensure-script on the STB itself
# via Pi4B's ADB bridge (Pi4B is on the same office LAN, 192.168.1.0/24, so
# this works independently of whether the STB's own WG tunnel is currently
# up -- no circular dependency on the tunnel we're trying to fix).
#
# ADB auto-unwedge (added 2026-12-02): a device stuck reporting "offline"
# needs a FULL daemon reset (disconnect+kill-server+connect) on Pi4B --
# plain `adb connect` (the old behavior here) does NOT recover it. Without
# this, a wedged ADB silently blocked the inner watchdog from ever running
# at all -- the chicken-egg where the watchdog's own control path is what's
# broken (recurred 27/11, 28/11, 30/11, 2/12, each time needing a human to
# run the reset manually). Now detected+fixed automatically here, every
# tick, before the inner watchdog runs.
set -uo pipefail

LOG="$HOME/stb-proxy-watchdog.log"
STB="192.168.1.38:5555"
LOCK="/tmp/stb-proxy-watchdog.lock"
SSH="ssh -o ConnectTimeout=10 pi4b"

exec 9>"$LOCK"
flock -n 9 || exit 0   # tick sebelumnya masih jalan (ssh/adb macet) -- lewati, jangan tumpuk

{
  echo "=== $(date '+%F %T %Z') ==="

  STATE=$(timeout 20 $SSH "adb connect $STB >/dev/null 2>&1; adb -s $STB get-state" 2>&1)

  if [ "$STATE" != "device" ]; then
    echo "[unwedge] ADB state='$STATE' (bukan 'device') -- reset daemon penuh..."
    timeout 30 $SSH "adb disconnect $STB >/dev/null 2>&1; adb kill-server >/dev/null 2>&1; sleep 2; adb connect $STB >/dev/null 2>&1; sleep 2" >/dev/null 2>&1
    STATE=$(timeout 20 $SSH "adb -s $STB get-state" 2>&1)
    echo "[unwedge] state pasca-reset='$STATE'"
  fi

  if [ "$STATE" = "device" ]; then
    timeout 30 $SSH "adb -s $STB shell 'sh /data/local/tmp/watchdog-inner.sh'" 2>&1
  else
    echo "[unwedge] GAGAL -- ADB tetap '$STATE' pasca reset daemon. Kemungkinan sudah butuh power-cycle fisik STB (bukan lagi wedge software biasa)."
  fi
} >> "$LOG" 2>&1

# keep the log from growing unbounded
tail -c 200000 "$LOG" > "$LOG.tmp" 2>/dev/null && mv "$LOG.tmp" "$LOG"
