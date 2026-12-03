param(
  # ⛔ 2026-10-15 (permintaan user): 'ogis' didekomisioning penuh (bukan lagi
  # sekadar dinonaktifkan) -- lihat catatan lengkap di open-and-bootstrap-cs.py.
  [ValidateSet('yuni','balibruntattour','gogobuda')]
  [string]$Profile
)
$ErrorActionPreference = 'Stop'
$dir = 'C:\chrome-cdp'
$log = Join-Path $dir 'open-cs.log'
$py  = 'C:\Program Files\Python311\python.exe'
$script = Join-Path $dir 'open-and-bootstrap-cs.py'
$runLock = Join-Path $dir 'open-cs.runlock'
# (2026-11-12 fix, ikut perbaikan polling bootstrap di open-and-bootstrap-cs.py)
# worst-case 1 profil (CDP recovery+wait_ready+bootstrap+poll marker baru,
# 3x percobaan+backoff) naik ke ~36mnt -- 20mnt lama sudah bisa kepotong
# PADAHAL proses masih sehat, bukan crash. Naikkan margin, bukan hilangkan
# cek basi-nya.
$runLockMaxAgeMin = 40  # lock lebih tua dari ini dianggap basi (proses lama crash)

function Log($m){
  $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
  try { Add-Content -Path $log -Value ("{0}  {1}" -f $ts,$m) } catch {}
}

if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
if (-not (Test-Path $script)) { Log ("ERROR: script tak ditemukan: {0}" -f $script); exit 2 }

# (2026-11-12 fix) SEMUA profil berbagi SATU Chrome/CDP 9222 -- dua profil
# diproses BERSAMAAN (reproduksi live: gogobuda via daytime-watchdog/manual
# masih jalan 11 menit saat balibruntattour dipicu susulan) bisa rebutan
# tulis $log di waktu hampir sama (Add-Content kena file-lock exception ->
# skrip mati TANPA baris log sama sekali, gejala yg persis tampak live) DAN
# CDP-nya sendiri (Page.bringToFront/click/scrape) bisa saling tabrak antar
# tab beda profil. run-daily-launch.ps1 aman krn sekuensial+jeda 60s; yg
# BELUM aman = pemicu LAIN (manual/daytime-watchdog) yg bisa tumpang-tindih
# dgn proses yg masih jalan. Lock file sederhana: kalau ada proses lain yg
# masih pegang lock & belum basi, TUNGGU (bukan langsung gagal) -- profil
# ini penting dicoba, bukan dilewati.
$waitedLock = 0
while (Test-Path $runLock) {
  $age = ((Get-Date) - (Get-Item $runLock).LastWriteTime).TotalMinutes
  if ($age -ge $runLockMaxAgeMin) {
    Log ("WARN: runlock basi (umur {0}mnt) -- diabaikan, proses lama kemungkinan crash." -f [int]$age)
    break
  }
  if ($waitedLock -eq 0) { Log "menunggu giliran (profil lain sedang diproses, CDP 9222 dibagi bersama)..." }
  Start-Sleep -Seconds 10; $waitedLock += 10
  if ($waitedLock -ge 600) { Log "BATAL: runlock tak kunjung lepas dlm 600s."; exit 2 }
}
New-Item -ItemType File -Path $runLock -Force | Out-Null
$exitCode = 0
try {
  if ($Profile) {
    Log ("SOP: menjalankan orkestrator SATU profil ({0}) - dipicu hub, alur bertahap." -f $Profile)
    & $py $script --profile $Profile *>> $log
    $exitCode = $LASTEXITCODE
    Log ("Orkestrator profil {0} selesai (exit={1}); detail baris di atas." -f $Profile,$exitCode)
  } else {
    Log 'SOP: menjalankan orkestrator 3-profil Cloud Shell (open-and-bootstrap-cs.py) - mode LEGACY/manual.'
    & $py $script *>> $log
    Log 'Orkestrator selesai (detail tiap profil ada di baris di atas).'
  }
} finally {
  # (2026-11-12) lock DILEPAS DI SINI, bukan via exit langsung dlm try --
  # exit di PowerShell tak selalu menjamin finally jalan dulu scr konsisten
  # di semua versi/host; pola ini (set var, exit SETELAH blok) tak ambigu.
  Remove-Item $runLock -Force -ErrorAction SilentlyContinue
}
exit $exitCode

