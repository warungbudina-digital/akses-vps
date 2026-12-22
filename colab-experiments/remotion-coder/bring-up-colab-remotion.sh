#!/usr/bin/env bash
# =====================================================================
# bring-up-colab-remotion.sh -- reconnect notebook Colab qwen2.5-coder
# (remotion-coder) kalau tunnel WireGuard-nya mati, via CDP ke Chrome .61
# (port 9222, tab notebook sudah terbuka di sana -- skrip ini TIDAK
# membuka tab baru/login baru, cuma klik tombol UI notebook yg sudah ada).
#
# Dijalankan MANUAL oleh user (bukan cron -- lihat alasan di bawah).
# Reuse CS_SSHOPTS/reachable_cs dari lib-cs-deploy.sh (host-key Cloud
# Shell .61 berganti tiap VM di-recycle, pola SAMA persis dgn .50/.60).
#
# ⚠️ SENGAJA TIDAK didaftarkan ke cs-auto-deploy.sh (cron */5mnt):
#   1. Limit GPU Colab BUKAN kondisi yg sembuh krn ditunggu beberapa
#      menit -- klik ulang tiap 5mnt cuma percuma + berisiko menambah
#      pola pemakaian yg dianggap mencurigakan oleh anti-abuse Colab.
#   2. Kuota tampaknya mengikuti lama runtime TERSAMBUNG (wall-clock),
#      BUKAN cuma lama kerja aktif -- auto-reconnect tanpa sepengetahuan
#      user bisa bikin GPU nyala lebih lama dari yg sebenarnya dibutuhkan.
#   3. Lihat juga reference_colab_remotion_tos_risk (memori) -- pola
#      tunnel+API-server di notebook ini sendiri berpotensi melanggar
#      larangan resmi Colab ("bypassing the notebook UI to interact
#      primarily via a web UI"), independen dari soal kuota ini.
#
# Exit: 0 = tunnel TERVERIFIKASI hidup dari sisi HUB (curl asli, bukan
#           cuma log notebook) · 1 = gagal lain · 2 = limit GPU Colab
#           (lihat pesan + cooldown stamp di $COOLDOWN_FILE).
# =====================================================================
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
G_HOST="${G_HOST:-gogobuda65@10.66.66.61}"
TUNNEL_URL="${TUNNEL_URL:-http://127.0.0.1:17494/api/tags}"
WG_PEER_PUBKEY="${WG_PEER_PUBKEY:-fSCneB9QcC3KOVU1LMzjkewqs+MpP6Vc7E/U6FhjF2s=}"
COOLDOWN_FILE="${COOLDOWN_FILE:-$HOME/.colab-remotion-gpu-limit-cooldown}"
COOLDOWN_SECS="${COOLDOWN_SECS:-1800}"
MAX_WAIT="${MAX_WAIT:-600}"

# shellcheck disable=SC1091
. "$HOME/akses-vps/backup/lib-cs-deploy.sh"

log(){ echo "[bring-up-colab-remotion $(date -u +%H:%M:%S)Z] $*"; }

tunnel_alive(){ curl -m8 -sf "$TUNNEL_URL" >/dev/null 2>&1; }

# ── 0. cooldown aktif dari limit GPU sebelumnya? ───────────────────────
if [ -f "$COOLDOWN_FILE" ]; then
  since=$(( $(date +%s) - $(cat "$COOLDOWN_FILE" 2>/dev/null || echo 0) ))
  if [ "$since" -lt "$COOLDOWN_SECS" ]; then
    log "cooldown limit-GPU aktif ($since/${COOLDOWN_SECS}s) -> skip, jangan spam klik reconnect."
    exit 2
  fi
fi

# ── 1. fast path: tunnel sudah hidup? verifikasi NYATA (curl, bukan log) ──
if tunnel_alive; then
  log "tunnel SUDAH hidup (curl $TUNNEL_URL sukses) -> nol aksi perlu."
  rm -f "$COOLDOWN_FILE"
  exit 0
fi
log "tunnel TAK terjawab ($TUNNEL_URL) -> cek .61 + notebook."

# ── 2. .61 reachable? (host-key auto, StrictHostKeyChecking=no, SAMA pola) ──
if ! reachable_cs "$G_HOST"; then
  log "GAGAL: $G_HOST tak reachable sama sekali ($CS_LAST_SSH_ERR)."
  exit 1
fi
log "$G_HOST reachable -> jalankan CDP reconnect di notebook."

# ── 3. jalankan cdp_colab_reconnect.py DI .61 (port 9222 loopback-only) ──
rc=0
ssh "${CS_SSHOPTS[@]}" "$G_HOST" "timeout $((MAX_WAIT + 60)) python3 -" \
  "$MAX_WAIT" < "$HERE/cdp_colab_reconnect.py" || rc=$?

case "$rc" in
  3)
    log "CDP lapor 'sudah tersambung' tapi curl tunnel GAGAL -- kontradiksi, "
    log "kemungkinan runtime hidup tapi wireproxy/tunnel belum/tak lagi jalan. Cek manual."
    exit 1
    ;;
  2)
    date +%s > "$COOLDOWN_FILE"
    log "GAGAL: limit GPU Colab terkonfirmasi CDP. Cooldown ${COOLDOWN_SECS}s diset -> $COOLDOWN_FILE."
    exit 2
    ;;
  1)
    log "GAGAL: cdp_colab_reconnect.py exit 1 (lihat stderr di atas)."
    exit 1
    ;;
  0) : ;;
  *)
    log "GAGAL: exit code CDP tak dikenal ($rc)."
    exit 1
    ;;
esac

# ── 4. verifikasi dari sisi HUB, poll sampai MAX_WAIT (bukan percaya CDP) ──
log "CDP lapor reconnect+Jalankan-semua terkirim -> poll tunnel dari HUB sampai ${MAX_WAIT}s."
t0=$(date +%s)
while [ $(( $(date +%s) - t0 )) -lt "$MAX_WAIT" ]; do
  if tunnel_alive; then
    log "SUKSES: tunnel terverifikasi hidup (curl $TUNNEL_URL) setelah $(( $(date +%s) - t0 ))s."
    hs=$(sudo wg show wg0 dump 2>/dev/null | awk -v k="$WG_PEER_PUBKEY" '$1==k{print $5}')
    log "handshake epoch peer colab (.14): ${hs:-<nol wg0/butuh sudo>}"
    rm -f "$COOLDOWN_FILE"
    exit 0
  fi
  sleep 15
done
log "GAGAL: $MAX_WAIT s berlalu, tunnel TETAP tak terjawab dari hub meski CDP lapor jalan."
exit 1
