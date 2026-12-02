#!/usr/bin/env bash
# install-remotion-api.sh — pasang systemd unit utk remotion_api.py (backend
# input_remotion.html, pipeline.obc-crypto.com) + rule UFW baru + reload nginx.
# Scope SAMA PERSIS install-manual-fetch-api.sh (hanya langkah ber-sudo --
# remotion_api.py/input_remotion.html/31-pipeline.conf sudah ditulis terpisah
# sbg file biasa, SEBELUM script ini). Jalankan SEKALI via `!` (classifier
# blokir Claude bikin unit+ufw rule langsung -- lihat memori
# feedback_automode_classifier_gating). Lihat plan nifty-launching-hamming.md
# bagian "v2".
set -euo pipefail

UNIT_DST="/etc/systemd/system/viral-remotion-api.service"

echo "[1/5] tulis unit -> $UNIT_DST"
sudo tee "$UNIT_DST" >/dev/null <<'EOF'
[Unit]
Description=viral-pipeline remotion render+push API (input_remotion.html, pipeline.obc-crypto.com)
After=network.target

[Service]
User=warungbudina
WorkingDirectory=/home/warungbudina/akses-vps/viral-pipeline
Environment=REMOTION_API_BIND=172.19.0.1
Environment=REMOTION_API_PORT=8100
Environment=PATH=/home/warungbudina/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=/usr/bin/python3 /home/warungbudina/akses-vps/viral-pipeline/remotion_api.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

echo "[2/5] daemon-reload + enable + start"
sudo systemctl daemon-reload
sudo systemctl enable --now viral-remotion-api

echo "[3/5] cek health lokal (lewat gateway docker, bukan localhost)"
sleep 1
curl -sf http://172.19.0.1:8100/api/remotion/health && echo " <- OK" \
  || echo " <- GAGAL, cek: sudo journalctl -u viral-remotion-api -n 50"

echo "[4/5] rule UFW baru (8100 -- 8099 SUDAH dipakai fb-dashboard-api, jangan dipakai ulang)"
sudo ufw allow from 172.19.0.0/16 to 172.19.0.1 port 8100 proto tcp comment 'nginx -> remotion-api'

echo "[5/5] reload nginx (muat location /api/remotion/ baru di 31-pipeline.conf)"
sudo docker exec akses-vps-nginx-1 nginx -t
sudo docker exec akses-vps-nginx-1 nginx -s reload

echo "Selesai. Tes dari luar: https://pipeline.obc-crypto.com/api/remotion/health"
echo "Halaman: https://pipeline.obc-crypto.com/input_remotion.html"
