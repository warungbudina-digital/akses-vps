#!/usr/bin/env python3
"""sfx_fetch.py — klien Freesound API + cache LOKAL GLOBAL (lintas-job) utk
file sound-effect (SFX) nyata. stdlib-only (reuse stock_common.load_key/
download/make_log -- JANGAN duplikasi).

Kenapa Freesound, bukan Pixabay: Pixabay TAK PUNYA API audio sama sekali
(verified WebSearch 2x, cuma /api/ gambar + /api/videos/ video). Freesound
punya /apiv2/search/text/ beneran, auth cukup API-key (token) -- OAuth2
cuma wajib utk unduh file ORIGINAL kualitas penuh, yang TAK kita perlukan
(preview mp3 lq/hq sudah cukup utk SFX pendek & bisa diambil cuma dgn
token). Lisensi dibatasi CC0 ("Creative Commons 0") + Attribution (CC-BY) --
NONCOMMERCIAL/ND dikeluarkan via pengecekan URL lisensi aktual pasca-fetch
(filter query Freesound dilaporkan kurang presisi utk ini, lihat plan).

Cache GLOBAL (bukan per-job) di `~/akses-vps/viral-pipeline/sfx-cache/` --
kategori umum (whoosh/tick/ding/pop) dipakai hampir semua job, jadi job
pertama yg butuh kategori itu fetch nyata (lambat), job berikutnya baca
cache lokal (instan). Ini mekanisme "makin banyak job jalan, makin banyak
data SFX terkumpul" yg diminta user.

Lihat plan nifty-launching-hamming.md bagian "v4" utk rasional lengkap.
"""
import json
import os
import urllib.parse
import urllib.request

import stock_common as sc

log = sc.make_log("sfx_fetch")

CACHE_DIR = os.path.expanduser("~/akses-vps/viral-pipeline/sfx-cache")
CRED_PATH = "~/.config/freesound/credentials.env"
ENV_VAR = "FREESOUND_API_KEY"

SEARCH_URL = "https://freesound.org/apiv2/search/text/"
FIELDS = "id,name,previews,license,username,duration,tags"

# kategori -> (query text, filter durasi Lucene) -- durasi dibatasi supaya
# tak salah ambil ambience/musik panjang yg kebetulan match kata kunci.
CATEGORY_QUERY_MAP = {
    "whoosh":       ("whoosh transition swipe",   "[0.1 TO 1.5]"),
    "whoosh-long":  ("whoosh riser transition",   "[0.3 TO 3]"),
    "tick":         ("tick click ui",              "[0.02 TO 0.5]"),
    "ding":         ("ding bell notification",     "[0.1 TO 1.5]"),
    "pop":          ("pop click bubble",           "[0.02 TO 0.6]"),
    "impact":       ("impact hit boom",            "[0.1 TO 2]"),
}
DEFAULT_QUERY = ("sound effect", "[0.05 TO 3]")

# Dicek thd field `license` AKTUAL di hasil (bukan cuma percaya filter query
# cocok benar -- forum Freesound melaporkan filter 1-lisensi bisa menutupi
# hasil lisensi lain, jadi verifikasi independen di sisi kita).
_ALLOWED_LICENSE_MARKERS = ("publicdomain/zero", "licenses/by/")


def load_token():
    """Kunci Freesound dari env/`~/.config/freesound/credentials.env` --
    helper tipis di atas stock_common.load_key, biar pemanggil (remotion_api.py,
    package_remotion_handoff.py) tak perlu tau konstanta ENV_VAR/CRED_PATH."""
    return sc.load_key(ENV_VAR, CRED_PATH)


def _license_ok(license_url):
    license_url = license_url or ""
    return any(m in license_url for m in _ALLOWED_LICENSE_MARKERS)


def _do_search(query, token, license_name, duration_filter, n):
    params = {
        "query": query,
        "token": token,
        "fields": FIELDS,
        "filter": f'license:"{license_name}" AND duration:{duration_filter}',
        "sort": "rating_desc",
        "page_size": n,
    }
    url = SEARCH_URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "viral-pipeline/sfx-fetch"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    return data.get("results", [])


def search_category(category, token, n=4):
    """-> list hasil (dict mentah Freesound) gabungan CC0+Attribution, unik
    by id, CC0 diprioritaskan (nol wajib kredit). Gagal per-lisensi dicatat
    & dilewati, BUKAN melempar ke pemanggil (fail-open)."""
    query, duration_filter = CATEGORY_QUERY_MAP.get(category, DEFAULT_QUERY)
    out, seen = [], set()
    for lic in ("Creative Commons 0", "Attribution"):
        try:
            results = _do_search(query, token, lic, duration_filter, n)
        except Exception as e:
            log(f"  search gagal (kategori={category!r} lisensi={lic!r}): {e!r}")
            continue
        for r in results:
            rid = r.get("id")
            if rid is None or rid in seen:
                continue
            if not _license_ok(r.get("license")):
                continue  # jaga-jaga filter query kurang presisi
            seen.add(rid)
            out.append(r)
    return out


def _manifest_path(cache_dir):
    return os.path.join(cache_dir, "manifest.json")


def _load_manifest(cache_dir):
    p = _manifest_path(cache_dir)
    if os.path.isfile(p):
        try:
            return json.load(open(p))
        except Exception:
            return {}
    return {}


def _save_manifest(cache_dir, manifest):
    os.makedirs(cache_dir, exist_ok=True)
    json.dump(manifest, open(_manifest_path(cache_dir), "w"), ensure_ascii=False, indent=2)


def ensure_cached(categories, token, cache_dir=CACHE_DIR, n=3):
    """categories: dict kategori->jumlah (jumlah diabaikan, cuma dipakai
    caller spt package_remotion_handoff.py utk tau apa yg perlu disediakan)
    ATAU list/set kategori. Target: `n` file ter-cache per kategori -- kalau
    sudah cukup, SKIP (idempoten, nol panggilan jaringan). Fail-open PENUH:
    kegagalan 1 kategori (nol hasil/network error/rate limit/token kosong)
    TAK melempar exception, kategori lain tetap lanjut."""
    cats = list(categories.keys()) if isinstance(categories, dict) else list(categories)
    if not token:
        log("  FREESOUND_API_KEY kosong -- semua kategori dilewati (nol fetch)")
        return _load_manifest(cache_dir)

    manifest = _load_manifest(cache_dir)
    for cat in cats:
        have = [e for e in manifest.values() if e.get("category") == cat]
        shortfall = n - len(have)
        if shortfall <= 0:
            continue
        try:
            results = search_category(cat, token, n=max(shortfall, n))
        except Exception as e:
            log(f"  ensure_cached: kategori '{cat}' gagal total (dilewati): {e!r}")
            continue
        added = 0
        for r in results:
            if added >= shortfall:
                break
            fid = str(r.get("id"))
            if fid in manifest:
                continue
            previews = r.get("previews") or {}
            preview_url = previews.get("preview-hq-mp3") or previews.get("preview-lq-mp3")
            if not preview_url:
                continue
            dest = os.path.join(cache_dir, cat, f"{fid}.mp3")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            try:
                size = sc.download(preview_url, dest, per_clip_cap_mb=20)
            except Exception as e:
                log(f"  unduh gagal id={fid} kategori={cat!r} (dilewati): {e!r}")
                continue
            manifest[fid] = {
                "id": fid, "category": cat, "name": r.get("name"),
                "license": r.get("license"), "username": r.get("username"),
                "duration": r.get("duration"), "freesound_url": f"https://freesound.org/s/{fid}/",
                "cached_path": dest, "size_bytes": size,
            }
            _save_manifest(cache_dir, manifest)
            added += 1
            log(f"  cached: {cat}/{fid}.mp3 {r.get('name')!r} (lisensi={r.get('license')})")
    return manifest


def get_cached_path(freesound_id, cache_dir=CACHE_DIR):
    """-> path file ter-cache utk 1 id Freesound SPESIFIK (dipakai utk honor
    override `sfx_cues.json` dari AI lain -- lihat SCENESPEC.md §Sound
    effect), atau None kalau id itu belum ter-cache sama sekali."""
    manifest = _load_manifest(cache_dir)
    e = manifest.get(str(freesound_id))
    if e and os.path.isfile(e.get("cached_path") or ""):
        return e["cached_path"]
    return None


def pick_cached(category, cache_dir=CACHE_DIR):
    """-> path file mp3 ter-cache utk kategori itu (file PERTAMA/rating
    tertinggi yg masih ada di disk), atau None kalau belum pernah ke-cache."""
    manifest = _load_manifest(cache_dir)
    for e in manifest.values():
        if e.get("category") == category and os.path.isfile(e.get("cached_path") or ""):
            return e["cached_path"]
    return None


def list_cached(category, cache_dir=CACHE_DIR, n=None):
    """-> list entry manifest (dict) utk kategori itu, file yg masih ada di
    disk saja -- dipakai package_remotion_handoff.py utk ambil beberapa
    kandidat (bukan cuma 1) ke ZIP."""
    manifest = _load_manifest(cache_dir)
    out = [e for e in manifest.values()
           if e.get("category") == category and os.path.isfile(e.get("cached_path") or "")]
    return out[:n] if n else out


if __name__ == "__main__":
    import sys

    token = load_token()
    if len(sys.argv) < 2:
        sys.exit("usage: sfx_fetch.py <kategori1> [kategori2 ...]")
    result = ensure_cached(sys.argv[1:], token, n=3)
    print(json.dumps(result, ensure_ascii=False, indent=2))
