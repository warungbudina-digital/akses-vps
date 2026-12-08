#!/usr/bin/env bash
# install-tts-api.sh — pasang systemd unit utk tts_api.py (backend
# input inputsrt.html, pipeline.obc-crypto.com) + rule UFW baru + reload
# nginx. Scope SAMA PERSIS install-remotion-api.sh/install-manual-fetch-api.sh
# (hanya langkah ber-sudo -- tts_api.py/inputsrt.html/31-pipeline.conf sudah
# ditulis terpisah sbg file biasa, SEBELUM script ini). Jalankan SEKALI via
# `!` (classifier blokir Claude bikin unit+ufw rule langsung -- lihat memori
# feedback_automode_classifier_gating).
set -euo pipefail

UNIT_DST="/etc/systemd/system/viral-tts-api.service"

echo "[1/5] tulis unit -> $UNIT_DST"
sudo tee "$UNIT_DST" >/dev/null <<'EOF'
[Unit]
Description=viral-pipeline TTS generate+push API (inputsrt.html, pipeline.obc-crypto.com)
After=network.target

[Service]
User=warungbudina
WorkingDirectory=/home/warungbudina/akses-vps/viral-pipeline
Environment=TTS_API_BIND=172.19.0.1
Environment=TTS_API_PORT=8101
Environment=PATH=/home/warungbudina/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=/usr/bin/python3 /home/warungbudina/akses-vps/viral-pipeline/tts_api.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

echo "[2/5] daemon-reload + enable + start"
sudo systemctl daemon-reload
sudo systemctl enable --now viral-tts-api

echo "[3/5] cek health lokal (lewat gateway docker, bukan localhost)"
sleep 1
curl -sf http://172.19.0.1:8101/api/tts/health && echo " <- OK" \
  || echo " <- GAGAL, cek: sudo journalctl -u viral-tts-api -n 50"

echo "[4/5] rule UFW baru (8101 -- 8097-8100 sudah dipakai servis lain, jangan dipakai ulang)"
sudo ufw allow from 172.19.0.0/16 to 172.19.0.1 port 8101 proto tcp comment 'nginx -> tts-api'

echo "[5/5] reload nginx (muat location /api/tts/ baru di 31-pipeline.conf)"
sudo docker exec akses-vps-nginx-1 nginx -t
sudo docker exec akses-vps-nginx-1 nginx -s reload

echo "Selesai. Tes dari luar: https://pipeline.obc-crypto.com/api/tts/health"
echo "Halaman: https://pipeline.obc-crypto.com/inputsrt.html"
