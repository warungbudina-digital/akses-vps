#!/usr/bin/env bash
# install-dashboard-api.sh -- pasang systemd unit utk dashboard_api.py (backend
# form browser-gui.obc-crypto.com/input.html) + reload nginx supaya
# location /input.html dan /api/fb-editor/ di 37-browser-gui.conf aktif.
# Jalankan SEKALI via `!` (butuh sudo, classifier blokir Claude bikin unit
# baru langsung -- lihat memori feedback_automode_classifier_gating, dan
# pola yg sama di viral-pipeline/install-dashboard-api.sh).
set -euo pipefail

UNIT_DST="/etc/systemd/system/fb-dashboard-api.service"

echo "[1/5] tulis unit -> $UNIT_DST"
sudo tee "$UNIT_DST" >/dev/null <<'EOF'
[Unit]
Description=fb-page-editor dashboard input API (isi values.json via web, browser-gui.obc-crypto.com/input.html)
After=network.target

[Service]
User=warungbudina
WorkingDirectory=/home/warungbudina/akses-vps/fb-page-editor
Environment=FB_DASHBOARD_API_BIND=172.19.0.1
Environment=FB_DASHBOARD_API_PORT=8099
ExecStart=/usr/bin/python3 /home/warungbudina/akses-vps/fb-page-editor/dashboard_api.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

echo "[2/5] daemon-reload + enable + start"
sudo systemctl daemon-reload
sudo systemctl enable --now fb-dashboard-api

echo "[3/5] UFW: izinkan nginx (docker app-net) -> 172.19.0.1:8099 (pola sama 8097/8098)"
sudo ufw allow from 172.19.0.0/16 to 172.19.0.1 port 8099 proto tcp comment 'nginx -> fb-dashboard-api (fb-page-editor input)'

echo "[4/5] cek health lokal (lewat gateway docker, bukan localhost)"
sleep 1
curl -sf http://172.19.0.1:8099/api/fb-editor/health && echo " <- OK" || echo " <- GAGAL, cek: sudo journalctl -u fb-dashboard-api -n 50"

echo "[5/5] reload nginx (muat location /input.html + /api/fb-editor/ baru di 37-browser-gui.conf)"
sudo docker exec akses-vps-nginx-1 nginx -t
sudo docker exec akses-vps-nginx-1 nginx -s reload

echo "Selesai. Buka: https://browser-gui.obc-crypto.com/input.html"
echo "Token akses ada di: ~/.config/fb-dashboard/credentials.env (tempel sekali di halaman, tersimpan di browser)"
