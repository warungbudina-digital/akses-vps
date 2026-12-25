#!/usr/bin/env bash
# Cron entrypoint auto-discover video YouTube (trending+search niche, YouTube
# Data API v3) -> trend.youtube_discovery_* -> laporan HARIAN ke Telegram.
#
# Beda dari social-trend-cron.sh (laporan MINGGUAN, akun watchlist): video
# viral basi dlm hitungan hari, jadi laporan di sini HARIAN (lihat docstring
# youtube_discover_report.py). Dipanggil beberapa kali/hari supaya data
# trending/search tetap segar; laporan Telegram cuma dikirim 1x/hari (run
# pertama yg melihat tanggal baru, pola sama last_ok_day social-trend-cron.sh).
set -uo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
LOG="$HOME/youtube-discover.log"
STATE="$HOME/.local/state/youtube-discover"
mkdir -p "$STATE"
TODAY="$(TZ=Asia/Makassar date +%F)"
ts() { date -u +%FT%TZ; }

exec 9>"$STATE/lock"
flock -n 9 || { echo "[$(ts)] run lain masih jalan -- lewati" >>"$LOG"; exit 0; }

# Lindungi disk hub (pernah 93% penuh, lihat social-trend-cron.sh).
if [ "$(df --output=avail -m / | tail -1)" -lt 300 ]; then
  echo "[$(ts)] disk hub <300MB -- lewati" >>"$LOG"; exit 0
fi

python3 "$DIR/youtube_discover.py" >>"$LOG" 2>&1

# Laporan harian, 1x/hari (run pertama yg lihat tanggal WITA baru).
if [ "$(cat "$STATE/last_report_day" 2>/dev/null)" != "$TODAY" ]; then
  python3 "$DIR/youtube_discover_report.py" --hours 24 --telegram >>"$LOG" 2>&1 \
    && echo "$TODAY" >"$STATE/last_report_day"
fi
echo "[$(ts)] cron selesai" >>"$LOG"

# Batasi ukuran log.
tail -n 3000 "$LOG" >"$LOG.tmp" && mv "$LOG.tmp" "$LOG"
exit 0
