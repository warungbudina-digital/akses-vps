# =====================================================================
# run-daily-launch.ps1 -- launcher Cloud Shell harian, DIJALANKAN DI LAPTOP.
#
# PERUBAHAN ARSITEKTUR (2026-08-31, permintaan user):
#   DULU: hub (akses-vps) yang menyetir, lewat cron di jam UTC tetap ->
#         `schtasks /run /tn open-cs-<profil>` via ssh ltap-mini.
#   KINI: laptop dinyalakan MANUAL kapan saja, jadi hub tak bisa lagi
#         menjadwalkan. Pemicu pindah ke sini: At logon + jeda 7 menit.
#         Tahap DEPLOY tetap di hub, ditangani cs-auto-deploy.sh yang
#         memang sudah memeriksa tiap 5 menit dan men-deploy node yang
#         muncul -- jadi tak ada yang hilang.
#
# URUTAN: balibruntattour -> gogobuda -> yuni. SATU PER SATU sampai
# selesai, TIDAK paralel: laptop cuma 2 core/1,4 GHz dan 2026-08-31
# terbukti Chrome tumbang saat menahan beberapa halaman Cloud Shell.
# (ogis sengaja TIDAK ada di sini -- dinonaktifkan hari yang sama.)
#
# PRASYARAT JAM: baterai CMOS mati + listrik dicabut = jam ngaco tiap
# boot. Jam salah -> sertifikat TLS ditolak -> Cloud Shell & login Google
# GAGAL. Maka skrip ini MENOLAK jalan sebelum sync-time.ps1 sukses.
#
# Log: C:\chrome-cdp\daily-launch.log
# =====================================================================
$ErrorActionPreference = 'Continue'
$dir = 'C:\chrome-cdp'
$log = Join-Path $dir 'daily-launch.log'
$okFlag = Join-Path $dir 'time-sync.ok'
$openCs = Join-Path $dir 'open-cs.ps1'
$profiles = @('balibruntattour','gogobuda','yuni')
$startDelaySec = 420    # jeda 7 menit sejak logon (permintaan user)
$timeWaitSec = 600      # tunggu sync waktu maks 10 menit
$gapSec = 60            # jeda antar profil (beri Chrome napas)
# (2026-10-16 fix) lihat catatan sama di shutdown-watchdog.ps1 -- Preferences
# bisa bloat >1GB; patch exit_type di Gerbang 3 di bawah pakai batas ini juga.
$maxPatchBytes = 50MB

function Log($m) {
  $line = "{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m
  Add-Content -Path $log -Value $line
  Write-Output $line
}
try { if ((Test-Path $log) -and ((Get-Item $log).Length -gt 300KB)) {
  Set-Content -Path $log -Value (Get-Content $log -Tail 400)
} } catch {}

Log "=== run-daily-launch MULAI (uptime $([int]([Environment]::TickCount/1000))s) ==="

# ---- Jeda 7 menit sejak logon ----
# Sengaja DI SINI, bukan di trigger Task Scheduler: properti Delay tak
# tersedia di objek trigger PowerShell 4.0 (Win 8.1), dan menaruhnya di skrip
# membuat jedanya terlihat di log serta gampang diubah tanpa menyentuh
# Task Scheduler. Tujuannya memberi Windows waktu menuntaskan boot (CPU 2
# core/1,4 GHz) dan memberi sync-time.ps1 kesempatan selesai lebih dulu.
Log ("jeda {0} detik sejak logon sebelum menyentuh Cloud Shell..." -f $startDelaySec)
Start-Sleep -Seconds $startDelaySec
Log ("jeda selesai (uptime {0} menit)." -f [int]([Environment]::TickCount/60000))

# ---- Gerbang 1: jam WAJIB sudah tersinkron ----
# Tanpa ini launcher akan "jalan" lalu gagal misterius di TLS -- persis
# jenis kegagalan menyesatkan yang sudah memakan banyak waktu 31/8.
$waited = 0
while (-not (Test-Path $okFlag)) {
  if ($waited -ge $timeWaitSec) {
    Log "BATAL: sync waktu tak kunjung sukses dlm ${timeWaitSec}s (penanda time-sync.ok tak ada)."
    Log "       Jam salah = sertifikat TLS ditolak = Cloud Shell PASTI gagal. Cek time-sync.log."
    Log "=== run-daily-launch SELESAI: DIBATALKAN ==="
    exit 2
  }
  if ($waited -eq 0) { Log "menunggu sync-time.ps1 selesai..." }
  Start-Sleep -Seconds 10; $waited += 10
}
Log ("jam tersinkron OK (penanda dibuat {0}); jam sekarang {1}" -f (Get-Content $okFlag -Raw).Trim(), (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))

# ---- Gerbang 2: jam masuk akal? (jaring pengaman kalau penanda basi) ----
if ((Get-Date).Year -lt 2026) {
  Log ("BATAL: tahun sistem {0} jelas salah -- sync gagal diam-diam." -f (Get-Date).Year)
  exit 2
}

# ---- Gerbang 3: pastikan Chrome tak akan memulihkan profil ogis sendiri ----
# INI PENYEBAB KEGAGALAN 31/8, ditemukan USER lewat pengamatan langsung.
# Menonaktifkan ogis di PROFILES/task/hub TIDAK cukup: Chrome punya daftarnya
# sendiri di Local State ("last_active_profiles") dan memulihkan jendela profil
# itu saat start. Hari itu isinya ["Profile 11","Profile 29","Profile 26",
# "Profile 10"] dgn Profile 11 (ogis) PALING AWAL dan exit_type "Crashed",
# sehingga laptop 2 core/1,4 GHz memuat 4 tab Cloud Shell -- bukan 3.
# Akibatnya `yuni` (jadi tab KEEMPAT) selalu gagal & Chrome selalu crash,
# termasuk pada boot yang benar-benar bersih.
# Dicek DI SINI, sebelum Chrome disentuh, supaya perbaikannya sempat berlaku.
$chromeBase = 'C:\Users\warungbudina\AppData\Local\Google\Chrome\User Data'
$lsPath = Join-Path $chromeBase 'Local State'
if (Test-Path $lsPath) {
  try {
    $ls = Get-Content $lsPath -Raw
    $m = [regex]::Match($ls, '"last_active_profiles"\s*:\s*\[([^\]]*)\]')
    if ($m.Success -and $m.Groups[1].Value -match 'Profile 11') {
      $items = $m.Groups[1].Value -split ',' | Where-Object { $_ -notmatch 'Profile 11' }
      $newArr = '"last_active_profiles":[' + ($items -join ',') + ']'
      Set-Content -Path $lsPath -Value ($ls.Remove($m.Index, $m.Length).Insert($m.Index, $newArr)) -NoNewline -Encoding UTF8
      Log ("PERBAIKAN: Profile 11 (ogis) masih terdaftar di last_active_profiles -> dikeluarkan. Sisa: [{0}]" -f ($items -join ','))
    } else { Log "last_active_profiles bersih dari Profile 11 (ogis tak akan dipulihkan Chrome)." }
  } catch { Log ("WARN gagal memeriksa last_active_profiles: {0}" -f $_.Exception.Message) }
}
# exit_type "Crashed" yang tertinggal juga memicu restore tab lama -> paksa Normal.
foreach ($t in @('Profile 10','Profile 26','Profile 29','Profile 11')) {
  $pf = Join-Path $chromeBase "$t\Preferences"
  if (Test-Path $pf) {
    try {
      $pfLen = (Get-Item -LiteralPath $pf).Length
      if ($pfLen -gt $maxPatchBytes) {
        Log ("  WARN {0}: Preferences {1}MB > batas {2}MB -- SKIP patch (dicurigai bloat)." -f $t, [math]::Round($pfLen/1MB), [math]::Round($maxPatchBytes/1MB))
      } else {
        $raw = Get-Content $pf -Raw
        $new = $raw -replace '"exit_type"\s*:\s*"[^"]+"', '"exit_type":"Normal"'
        $new = $new -replace '"exited_cleanly"\s*:\s*(true|false)', '"exited_cleanly":true'
        if ($new -ne $raw) { Set-Content -Path $pf -Value $new -NoNewline -Encoding UTF8; Log ("  {0}: exit_type dipatch Normal (cegah restore tab lama)." -f $t) }
      }
    } catch {}
  }
}

# (2026-12-04 fix, insiden yuni/.50) Chrome punya ProfileShortcutManager sendiri yang
# "memperbaiki" shortcut Desktop milik tiap profil kalau nama/avatar profil itu berubah
# (gaia_name/gaia_picture) -- diamati live: Profile 10 (yuni) avatar+ikon berubah
# 2026-12-03 08:25:54, dan 1 detik sebelumnya shortcut "Cloud Shell - yuni.lnk" ditimpa
# jadi cuma --profile-directory="Profile 10" (URL+flag CDP HILANG). Akibatnya setiap klik
# shortcut cuma buka tab kosong (chrome://newtab/), bukan Cloud Shell -> filter
# shell_target_ids() di open-and-bootstrap-cs.py tak pernah cocok -> "tab baru tak
# terdeteksi" 3x percobaan, profil mati. Chrome bisa menimpa ini lagi kapan saja avatar/nama
# berubah -- maka args shortcut DITEGASKAN ULANG di sini tiap boot, sama spt exit_type di atas.
$shortcutSpecs = @(
  @{ Name = 'Cloud Shell - yuni.lnk';         Profile = 'Profile 10' }
  @{ Name = 'Cloud Shell - balibruntat.lnk';  Profile = 'Profile 29' }
  @{ Name = 'Cloud Shell - gogobuda.lnk';     Profile = 'Profile 26' }
)
$chromeExe = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
$chromeAppDir = 'C:\Program Files\Google\Chrome\Application'
$desktop = Join-Path $env:USERPROFILE 'Desktop'
$wsh = New-Object -ComObject WScript.Shell
foreach ($spec in $shortcutSpecs) {
  $lnkPath = Join-Path $desktop $spec.Name
  $wantArgs = ('--remote-debugging-port=9222 --remote-debugging-address=127.0.0.1 --profile-directory="{0}" "https://shell.cloud.google.com/?ephemeral=true"' -f $spec.Profile)
  try {
    if (-not (Test-Path $lnkPath)) {
      Log ("  WARN {0}: shortcut tak ditemukan, SKIP guard." -f $spec.Name)
      continue
    }
    $lnk = $wsh.CreateShortcut($lnkPath)
    if ($lnk.TargetPath -ne $chromeExe -or $lnk.Arguments -ne $wantArgs -or $lnk.WorkingDirectory -ne $chromeAppDir) {
      $bak = $lnkPath + ('.bak-{0}-shortcut-guard' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
      Copy-Item -LiteralPath $lnkPath -Destination $bak -ErrorAction SilentlyContinue
      $lnk.TargetPath = $chromeExe
      $lnk.Arguments = $wantArgs
      $lnk.WorkingDirectory = $chromeAppDir
      $lnk.Save()
      Log ("  PERBAIKAN: {0} args tak sesuai (kemungkinan ditimpa Chrome ProfileShortcutManager) -> ditegaskan ulang. Backup: {1}" -f $spec.Name, (Split-Path $bak -Leaf))
    }
  } catch {
    Log ("  WARN gagal cek/perbaiki shortcut {0}: {1}" -f $spec.Name, $_.Exception.Message)
  }
}

# ---- Jalankan tiap profil, SATU PER SATU sampai tuntas ----
if (-not (Test-Path $openCs)) { Log "BATAL: $openCs tak ditemukan."; exit 2 }
$hasil = @()
foreach ($p in $profiles) {
  Log "--- profil $p : mulai ---"
  $t0 = Get-Date
  try {
    & powershell -NoProfile -ExecutionPolicy Bypass -File $openCs -Profile $p | Out-Null
    $rc = $LASTEXITCODE
  } catch { $rc = -1; Log ("  exception: {0}" -f $_.Exception.Message) }
  $dur = [int]((Get-Date) - $t0).TotalSeconds
  # Catatan: exit code open-cs.ps1 cuma indikasi KASAR (lihat catatan di
  # open-and-bootstrap-cs.py). Kebenaran sesungguhnya = node reachable dari
  # hub; itu diverifikasi cs-auto-deploy.sh, bukan di sini.
  Log ("--- profil {0} : selesai (exit={1}, {2}s) ---" -f $p, $rc, $dur)
  $hasil += ("{0}=exit{1}/{2}s" -f $p, $rc, $dur)
  if ($p -ne $profiles[-1]) {
    Log "jeda ${gapSec}s sebelum profil berikutnya (beri Chrome napas)."
    Start-Sleep -Seconds $gapSec
  }
}

Log ("=== run-daily-launch SELESAI: {0} ===" -f ($hasil -join ', '))
Log "    Status SEBENARNYA ditentukan hub (cs-auto-deploy.sh tiap 5 menit), bukan exit code di atas."
exit 0
