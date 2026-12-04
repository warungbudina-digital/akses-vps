$ErrorActionPreference = 'Stop'
$dir  = 'C:\chrome-cdp'
$log  = Join-Path $dir 'ensure-chrome-cdp.log'
$port = 9222
$chromeShortcut = 'C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Google Chrome.lnk'

if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }

function Log($m){
  $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
  Add-Content -Path $log -Value ("{0}  {1}" -f $ts,$m)
}

function Test-CDP {
  try {
    $c = New-Object System.Net.Sockets.TcpClient
    $iar = $c.BeginConnect('127.0.0.1',$port,$null,$null)
    $ok = $iar.AsyncWaitHandle.WaitOne(3000,$false)
    $connected = $ok -and $c.Connected
    $c.Close()
    return $connected
  } catch { return $false }
}

try { if ((Test-Path $log) -and ((Get-Item $log).Length -gt 200KB)) {
  $tail = Get-Content $log -Tail 300; Set-Content -Path $log -Value $tail
} } catch {}

if (Test-CDP) { Log 'OK: CDP 9222 sudah listening; tidak ada aksi.'; exit 0 }

Log 'CDP 9222 TIDAK listening -> mulai recovery.'
$existing = @(Get-Process chrome -ErrorAction SilentlyContinue)
if ($existing.Count -gt 0) {
  Log ("Chrome jalan ({0} proc) tapi CDP mati; hentikan utk kembalikan debug port." -f $existing.Count)
  $existing | Stop-Process -Force -ErrorAction SilentlyContinue
  Start-Sleep -Seconds 3
}
if (-not (Test-Path $chromeShortcut)) { Log ("ERROR: shortcut Chrome tak ditemukan di {0}" -f $chromeShortcut); exit 2 }
Log 'SOP: meluncurkan Chrome via shortcut resmi (bukan chrome.exe manual).'
Start-Process -FilePath $chromeShortcut
for ($i=0; $i -lt 12; $i++) {
  Start-Sleep -Seconds 2
  if (Test-CDP) { Log 'RECOVERED: CDP 9222 kini listening.'; exit 0 }
}
Log 'WARN: CDP 9222 masih mati setelah relaunch.'
exit 1
