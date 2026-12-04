#!/usr/bin/env python3
# Watcher auto-klik "Izinkan" pada dialog otorisasi Cloud Shell (+ halaman konsen OAuth).
# Pemakaian:
#   python cdp_authorize.py            -> sekali pindai (klik jika ada dialog)
#   python cdp_authorize.py --watch [--interval=5]  -> loop terus
import json, sys, time, urllib.request
from websocket import create_connection

PORT = 9222
LOG = r"C:\chrome-cdp\cdp_authorize.log"

# (2026-11-12 fix) sebelum ini klik "Sambungkan kembali" diulang TANPA BATAS
# -- reproduksi live 12/11: 1 tab yg sesi Cloud Shell-nya SUDAH mati di sisi
# Google (VM reclaim) menampilkan ulang dialog ini tiap beberapa menit, dan
# loop ini mengklik lagi TIAP KALI, selama 90+ menit nonstop (06:21-07:55),
# tanpa pernah menyerah ATAU memberi tahu siapa pun. Tak ada kerugian teknis
# besar (klik itu sendiri murah), tapi ini PERSIS gejala "macet" yg terlihat
# user di layar -- dan watchdog siang (daytime-watchdog.py) butuh sinyal
# jelas "profil ini nyerah, perlu tab baru", bukan loop diam selamanya.
# Escalasi: hitung klik RECONNECT per-URL dlm jendela 1 jam; lewat ambang ->
# ALERT SEKALI (biar kelihatan di log) lalu STOP klik tab itu (biarkan beku,
# daytime-watchdog yg akan buka tab baru lewat open-and-bootstrap-cs.py).
RECONNECT_WINDOW_SEC = 3600
RECONNECT_ALERT_THRESHOLD = 4
_reconnect_hist = {}
_alerted = set()


def _click_js(allow_reconnect):
    return r'''
(function(){
  function findBtn(scope){
    const btns = Array.from(scope.querySelectorAll('button, [role=button]'));
    return btns.find(function(b){
      const t=(b.innerText||b.textContent||'').trim();
      const a=(b.getAttribute&&b.getAttribute('aria-label'))||'';
      return /^(izinkan|authorize|allow)$/i.test(t) || /^(izinkan|authorize|allow)$/i.test(a);
    });
  }
  const ov  = document.querySelector('.cdk-overlay-container');
  const dlg = document.querySelector('mat-dialog-container[role=dialog], .cdk-overlay-container [role=dialog]');
  const txt = (document.body && document.body.innerText) || '';
  const looksAuth = /Cloud Shell needs permission|grant permission|Izinkan Cloud Shell|use your credentials/i.test(txt);
  let b = findBtn(ov || document);
  if(b && (dlg || looksAuth)){ b.click(); return 'CLICKED_DIALOG'; }
  if(/accounts\.google\.|\/consent/i.test(location.href)){
    b = findBtn(document);
    if(b){ b.click(); return 'CLICKED_OAUTH'; }
  }
  // popup "Sambungan ke Google Cloud Shell Anda terputus" -> klik "Sambungkan kembali"
  var rb = Array.from(document.querySelectorAll('button, [role=button]')).find(function(x){
    var tt=(x.innerText||x.textContent||'').trim();
    return /^(sambungkan kembali|reconnect|sambungkan)$/i.test(tt);
  });
  if(rb){
    if(%s){ rb.click(); return 'CLICKED_RECONNECT'; }
    return 'SUPPRESSED_RECONNECT';
  }
  return 'NONE';
})()
''' % ("true" if allow_reconnect else "false")


def _reconnect_allowed(url):
    """False kalau URL ini sudah melewati ambang klik-reconnect dlm 1 jam
    terakhir -- lihat alasan di atas konstanta RECONNECT_*."""
    now = time.time()
    hist = _reconnect_hist.setdefault(url, [])
    hist[:] = [t for t in hist if now - t < RECONNECT_WINDOW_SEC]
    return len(hist) < RECONNECT_ALERT_THRESHOLD


def _note_reconnect(url):
    _reconnect_hist.setdefault(url, []).append(time.time())
    if len(_reconnect_hist[url]) >= RECONNECT_ALERT_THRESHOLD and url not in _alerted:
        _alerted.add(url)
        log("ALERT: tab @ %s sudah %dx klik Reconnect dlm %dmnt -- sesi Cloud Shell "
            "kemungkinan mati di sisi Google. STOP klik tab ini; menunggu "
            "daytime-watchdog buka tab baru." % (url, RECONNECT_ALERT_THRESHOLD, RECONNECT_WINDOW_SEC // 60))

def targets():
    with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % PORT, timeout=5) as r:
        return json.load(r)

def log(m):
    line = "%s  %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), m)
    print(line)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass

def eval_on(ws_url, js):
    ws = create_connection(ws_url, timeout=12, max_size=None)
    try:
        st = {"mid": 1}
        def send(method, params=None):
            m = {"id": st["mid"], "method": method}
            if params: m["params"] = params
            ws.send(json.dumps(m)); cur = st["mid"]; st["mid"] += 1
            while True:
                r = json.loads(ws.recv())
                if r.get("id") == cur: return r
        send("Runtime.enable")
        return send("Runtime.evaluate", {"expression": js, "returnByValue": True, "awaitPromise": True})
    finally:
        ws.close()

def scan_once():
    acted = False
    for t in targets():
        if t.get("type") != "page": continue
        url = t.get("url", "")
        if not any(k in url.lower() for k in ("shell.cloud.google", "cloud.google.com/devshell", "accounts.google", "/consent")):
            continue
        try:
            allow = _reconnect_allowed(url)
            r = eval_on(t["webSocketDebuggerUrl"], _click_js(allow))
            val = r.get("result", {}).get("result", {}).get("value")
            if val == "CLICKED_RECONNECT":
                _note_reconnect(url)
                log("%s @ %s" % (val, url)); acted = True
            elif val and val not in ("NONE", "SUPPRESSED_RECONNECT"):
                log("%s @ %s" % (val, url)); acted = True
        except Exception as e:
            log("ERR %s: %s" % (url, e))
    return acted

def main():
    if "--watch" in sys.argv:
        interval = 5
        for a in sys.argv:
            if a.startswith("--interval="):
                try: interval = int(a.split("=")[1])
                except: pass
        log("watch start (interval=%ss)" % interval)
        while True:
            try: scan_once()
            except Exception as e: log("loop err: %s" % e)
            time.sleep(interval)
    else:
        if not scan_once():
            log("scan: tak ada dialog Izinkan aktif")

if __name__ == "__main__":
    main()

