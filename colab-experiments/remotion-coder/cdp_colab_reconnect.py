#!/usr/bin/env python3
"""cdp_colab_reconnect.py -- otomasi CDP utk notebook Colab remotion-coder
di tab Chrome .61 (port 9222, HANYA reachable dari loopback .61 sendiri,
makanya skrip ini WAJIB dijalankan DI .61 lewat SSH, bukan dari hub langsung).

Kontrak (dipanggil oleh bring-up-colab-remotion.sh):
  exit 0  -> berhasil klik Sambungkan-kembali + Jalankan-semua, notebook
             sedang eksekusi ulang. VERIFIKASI tunnel beneran hidup TETAP
             tanggung jawab PEMANGGIL dari sisi hub (curl asli), skrip ini
             TIDAK bisa membuktikan itu krn cuma lihat browser, bukan jaringan.
  exit 2  -> GAGAL krn limit GPU Colab (dialog resmi terdeteksi) -- ini
             BUKAN kondisi yg bisa diperbaiki dgn klik ulang, pemanggil
             WAJIB mundur/nunggu (cooldown), bukan retry cepat.
  exit 3  -> sudah tersambung (nol dialog reconnect terdeteksi), nol aksi.
  exit 1  -> gagal lain (tab tak ketemu/ambigu, elemen tak ketemu, dll).

Identifikasi tab yg BENAR: DUA syarat SEKALIGUS (bukan salah satu) --
(a) aria-label akun Google berisi email pemilik (ACCOUNT_EMAIL di bawah),
(b) isi halaman memuat teks unik notebook ini ("colab-remotion-coder").
Kalau nol atau LEBIH DARI SATU tab lolos kedua syarat -> exit 1, JANGAN
menebak/ambil yg pertama (ada tab lama akun lain yg buka notebook SAMA).

Semua cek teks (termasuk tombol) pakai recursive shadow-DOM walker --
`document.body.innerText` TIDAK menembus shadow root, Colab's custom
elements bersarang shadow root lebih dari 1 level.
"""
import asyncio
import json
import sys
import time

import websockets

CDP_BASE = "http://127.0.0.1:9222"
WS_BASE = "ws://127.0.0.1:9222"
ACCOUNT_EMAIL = "warungbudina@gmail.com"
NOTEBOOK_MARK = "colab-remotion-coder"
GPU_LIMIT_TEXT = "Tidak dapat terhubung ke backend GPU"
RECONNECT_TEXT = "Sambungkan kembali"
RUNALL_TEXT = "Jalankan semua"
GRANT_TEXT = "Berikan akses"

_JS_WALK_EXISTS = """
(function(targetText) {
  function walk(root) {
    const all = root.querySelectorAll('*');
    for (const el of all) {
      if (el.shadowRoot && walk(el.shadowRoot)) return true;
      const own = Array.from(el.childNodes).filter(n => n.nodeType === 3)
        .map(n => n.textContent).join('');
      if (own && own.includes(targetText)) return true;
    }
    return false;
  }
  return walk(document);
})(%s)
"""

_JS_WALK_FIND_VISIBLE = """
(function(targetText, exact) {
  function walk(root, results) {
    const all = root.querySelectorAll('*');
    for (const el of all) {
      if (el.shadowRoot) walk(el.shadowRoot, results);
      const own = Array.from(el.childNodes).filter(n => n.nodeType === 3)
        .map(n => n.textContent).join('');
      const txt = own.trim();
      const hit = exact ? (txt === targetText) : (own.includes(targetText));
      if (hit) {
        const r = el.getBoundingClientRect();
        if (r.width > 0 && r.height > 0 && r.x >= 0 && r.y >= 0
            && r.x < window.innerWidth && r.y < window.innerHeight) {
          results.push({x: r.x + r.width / 2, y: r.y + r.height / 2, w: r.width, h: r.height});
        }
      }
    }
  }
  const results = [];
  walk(document, results);
  return JSON.stringify(results);
})(%s, %s)
"""

_JS_ACCOUNT_CHECK = """
(function(email) {
  function walk(root) {
    const all = root.querySelectorAll('*');
    for (const el of all) {
      if (el.shadowRoot && walk(el.shadowRoot)) return true;
      for (const attr of ['aria-label', 'title', 'alt']) {
        const v = el.getAttribute && el.getAttribute(attr);
        if (v && v.includes(email)) return true;
      }
    }
    return false;
  }
  return walk(document);
})(%s)
"""


async def ws_call(ws, method, params=None, id_=1):
    await ws.send(json.dumps({"id": id_, "method": method, "params": params or {}}))
    while True:
        msg = json.loads(await ws.recv())
        if msg.get("id") == id_:
            return msg


def http_get(path):
    import urllib.request
    with urllib.request.urlopen(CDP_BASE + path, timeout=8) as r:
        return json.loads(r.read())


async def page_matches(page_id):
    try:
        async with websockets.connect(WS_BASE + f"/devtools/page/{page_id}", max_size=50_000_000) as ws:
            r1 = await ws_call(ws, "Runtime.evaluate", {
                "expression": _JS_ACCOUNT_CHECK % json.dumps(ACCOUNT_EMAIL),
                "returnByValue": True,
            }, id_=1)
            if not r1["result"]["result"].get("value"):
                return False
            r2 = await ws_call(ws, "Runtime.evaluate", {
                "expression": _JS_WALK_EXISTS % json.dumps(NOTEBOOK_MARK),
                "returnByValue": True,
            }, id_=2)
            return bool(r2["result"]["result"].get("value"))
    except Exception:
        return False


async def find_target_page():
    tabs = http_get("/json/list")
    candidates = [t for t in tabs if t.get("type") == "page" and "colab.research.google.com" in t.get("url", "")]
    matched = []
    for t in candidates:
        if await page_matches(t["id"]):
            matched.append(t["id"])
    if len(matched) != 1:
        print(f"GAGAL: {len(matched)} tab cocok (harus persis 1) utk akun={ACCOUNT_EMAIL} "
              f"+ marker={NOTEBOOK_MARK!r}. Candidates diperiksa: {[t['id'] for t in candidates]}",
              file=sys.stderr)
        return None
    return matched[0]


async def text_exists(ws, text):
    r = await ws_call(ws, "Runtime.evaluate", {
        "expression": _JS_WALK_EXISTS % json.dumps(text), "returnByValue": True,
    }, id_=int(time.time() * 1000) % 1000000)
    return bool(r["result"]["result"].get("value"))


async def click_text(ws, text, exact=False):
    r = await ws_call(ws, "Runtime.evaluate", {
        "expression": _JS_WALK_FIND_VISIBLE % (json.dumps(text), "true" if exact else "false"),
        "returnByValue": True,
    }, id_=int(time.time() * 1000) % 1000000)
    val = r["result"]["result"].get("value")
    if not val:
        return False
    hits = json.loads(val)
    if not hits:
        return False
    x, y = hits[0]["x"], hits[0]["y"]
    idbase = int(time.time() * 1000) % 1000000
    await ws_call(ws, "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y}, id_=idbase + 1)
    await ws_call(ws, "Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1}, id_=idbase + 2)
    await ws_call(ws, "Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1}, id_=idbase + 3)
    return True


async def main():
    max_wait = int(sys.argv[1]) if len(sys.argv) > 1 else 600
    detect_only = len(sys.argv) > 2 and sys.argv[2] == "--detect-only"

    page_id = await find_target_page()
    if not page_id:
        sys.exit(1)
    print(f"tab ditemukan (tunggal, tervalidasi akun+marker): {page_id}")

    async with websockets.connect(WS_BASE + f"/devtools/page/{page_id}", max_size=50_000_000) as ws:
        disconnected = await text_exists(ws, RECONNECT_TEXT)
        gpu_limited = await text_exists(ws, GPU_LIMIT_TEXT)
        print(f"status awal: disconnected={disconnected} gpu_limit_dialog_open={gpu_limited}")

        if not disconnected:
            print("sudah tersambung, nol aksi perlu.")
            sys.exit(3)

        if detect_only:
            print("--detect-only: berhenti sebelum klik apa pun.")
            sys.exit(0)

        clicked = await click_text(ws, RECONNECT_TEXT)
        if not clicked:
            print("GAGAL: tombol 'Sambungkan kembali' terdeteksi teksnya tapi nol rect "
                  "visible ditemukan (mungkin tersembunyi di belakang elemen lain).", file=sys.stderr)
            sys.exit(1)
        print("klik 'Sambungkan kembali' terkirim, poll hasil...")

        # Poll max 40s. "Sambungkan kembali" sempat HILANG sesaat selagi status
        # "Menghubungkan..." (transient) SEBELUM dialog limit muncul -- jangan
        # anggap itu "reconnected" dari 1 cek instan. Syaratkan SETTLED: absen
        # teks reconnect DI 3 cek berturut (2dtk) DAN nol dialog limit selama itu.
        t0 = time.time()
        outcome = None
        stable_absent = 0
        while time.time() - t0 < 40:
            await asyncio.sleep(2)
            if await text_exists(ws, GPU_LIMIT_TEXT):
                outcome = "gpu_limit"
                break
            if await text_exists(ws, RECONNECT_TEXT):
                stable_absent = 0
                continue
            stable_absent += 1
            if stable_absent >= 3:
                outcome = "reconnected"
                break
        if outcome is None:
            print("GAGAL: 40s berlalu, status reconnect tak jelas/tak settled (bukan "
                  "limit, bukan tersambung stabil) -- cek manual.", file=sys.stderr)
            sys.exit(1)

        if outcome == "gpu_limit":
            print("GAGAL: dialog limit GPU Colab terdeteksi -- BUKAN kondisi yg bisa "
                  "diperbaiki dgn klik ulang. Tunggu limit reset / beli compute unit.")
            await click_text(ws, "Tutup", exact=True)  # rapikan, best-effort
            sys.exit(2)

        print("reconnect diterima backend -> lanjut klik 'Jalankan semua'.")
        clicked_runall = await click_text(ws, RUNALL_TEXT)
        if not clicked_runall:
            print("PERINGATAN: tombol 'Jalankan semua' tak ketemu visible (mungkin sudah "
                  "auto-run, atau selector berubah).", file=sys.stderr)
        else:
            print("klik 'Jalankan semua' terkirim.")

        # poll sampai max_wait utk dialog akses-secret WG_PRIVATE_KEY, klik "Berikan
        # akses" begitu muncul (aman: cuma grant akses notebook, BUKAN baca isi secret).
        t0 = time.time()
        granted = False
        while time.time() - t0 < max_wait:
            if not granted and await text_exists(ws, GRANT_TEXT):
                if await click_text(ws, GRANT_TEXT, exact=True):
                    print(f"[{int(time.time()-t0)}s] klik 'Berikan akses' utk WG_PRIVATE_KEY.")
                    granted = True
            if await text_exists(ws, GPU_LIMIT_TEXT):
                print(f"[{int(time.time()-t0)}s] GAGAL: limit GPU muncul di tengah eksekusi.", file=sys.stderr)
                await click_text(ws, "Tutup", exact=True)  # rapikan, best-effort
                sys.exit(2)
            await asyncio.sleep(10)

        print(f"selesai polling {max_wait}s (verifikasi tunnel beneran hidup = tanggung jawab pemanggil).")
        sys.exit(0)


if __name__ == "__main__":
    asyncio.run(main())
