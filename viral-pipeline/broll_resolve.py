#!/usr/bin/env python3
"""
broll_resolve.py — resolver b-roll DI SAAT DISPATCH render (bukan plan-time).

Baca <job>.pexels-plan.json + <job>.pixabay-plan.json yang SUDAH ADA (video,
dibuat orchestrator.py --dry-run), lalu per 45 fase:

  1. Kandidat video = fase pexels kalau status "planned", else fase pixabay.
  2. Kalau clip_dur kandidat >= dur_sec fase: HEAD-check link SEKARANG (bukan
     pakai asumsi dari plan lama) -> kind="video". Link mati -> coba provider
     LAIN utk fase yg sama -> masih mati -> coba foto -> coba still -> none.
  3. Kalau clip_dur < dur_sec (klip lebih pendek dari fase -- looping video
     janggal): cari FOTO live (Pexels dulu baru Pixabay) dgn query yg SAMA
     dari plan -> HEAD-check -> kind="photo". Foto gagal -> kind="still"
     (freeze video pendek yg ada, drpd buang kandidat yg sudah ketemu).

Kenapa resolve LIVE (bukan simpan "photo-plan.json" statis spt video): link
gambar Pixabay didokumentasikan sementara (lihat catatan di bawah) -- link
yg ditangkap saat plan-time bisa mati saat render-time kalau keduanya terpisah
hari. HEAD-check + search di sini terjadi TEPAT sebelum dipakai.

Output: <job>.broll.json berisi array siap tempel ke scenespec["broll"]
SEBELUM encode payload GHA -- TIDAK PERNAH ditulis ke <job>.scenespec.json
(file itu hand-edited AI lain, field tak dikenal bisa diam2 hilang kalau
ditimpa ir_to_remotion.py/sesi lain -- lihat SCENESPEC.md §B-roll).

Pemakaian:
  python3 broll_resolve.py <repro_dir>/job-N --out job-N.broll.json
  [--fps 30] [--max-items 0] [--timeout 8]

Exit: 0 (selalu -- kegagalan per-fase cuma skip diam2, nol error fatal
kecuali kedua plan file tak ada sama sekali).

(2026-12-04) PERINGATAN QUERY BELUM DI-REVIEW: plan .pexels-plan.json/
.pixabay-plan.json defaultnya berisi query OTOMATIS dari semantic_to_query()
-- cuma 14 label genre CLIP zero-shot (lihat SEMANTIC_QUERY_MAP di
stock_common.py), BUKAN paham isi narasi. Insiden nyata job-3: 0/45 fase
di-review manual -> 62% fase cuma dapat 1 keyword sama ("laptop typing
technology"), footage generik/berulang. Resolver ini SEKARANG mencatat
status review (field "query_review" di output + warning log) tapi TETAP
lanjut (kontrak exit=0 di atas tak berubah) -- b-roll cuma latar redup,
bukan konten utama, jadi "generik tapi masuk akal" dianggap cukup kecuali
user sengaja mau akurasi lebih baik via manual-fetch.html dulu.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

from stock_common import load_key, make_log

log = make_log("broll_resolve")

HEAD_TIMEOUT = 8
PEXELS_PHOTO_API = "https://api.pexels.com/v1/search"
PIXABAY_PHOTO_API = "https://pixabay.com/api/"
# B-roll cuma latar DI-DIM, bukan konten utama -- 1080p sudah lebih dari
# cukup (lihat catatan advisor). Plan video lama dipilih utk Jalur A/C
# (konsumen BEDA, cap 1920 di sana), jadi di sini perlu cap ULANG lebih
# ketat drpd percaya link yg sudah tersimpan -- beberapa job nyata ternyata
# py 2560x1440 (QHD), lolos cap lama tapi berlebihan utk layer blur.
MAX_BROLL_VIDEO_H = 1080
# Insiden nyata 4/12: render job-3 gagal -- delayRender() OffthreadVideo di
# GHA timeout 28s fetch 1 klip video b-roll. Akar bug: HEAD-check cuma
# verifikasi link HIDUP, nol cek UKURAN FILE -- 4 dari 26 video item ternyata
# 116-671MB (sumber mentah berdurasi sangat panjang, cuma potongan kecil yg
# dipakai), vs populasi sehat job-3 yg mayoritas 4-16MB (maks wajar 48MB).
# Proxy-fetch Remotion di 1 frame render tak sanggup tarik file sebesar itu
# dlm window delayRender. Cap longgar di atas populasi sehat, ketat di bawah
# outlier -- berlaku utk video DAN still (dua2nya bungkus OffthreadVideo).
MAX_BROLL_VIDEO_BYTES = 60_000_000


def head_info(url, timeout=HEAD_TIMEOUT):
    """Kayak head_ok lama tapi juga kembalikan Content-Length (None kalau tak
    ada/gagal diparse). HEAD dulu (hemat), GET range-0 kalau server tolak HEAD
    (sebagian CDN begitu) -- bukan unduh penuh, cuma byte pertama."""
    req = urllib.request.Request(url, method="HEAD",
                                  headers={"User-Agent": "viral-pipeline/broll_resolve"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ok = 200 <= r.status < 300
            size_hdr = r.headers.get("Content-Length")
            return ok, (int(size_hdr) if size_hdr else None)
    except urllib.error.HTTPError as e:
        if e.code == 405:  # method not allowed -> coba GET ringan
            try:
                req2 = urllib.request.Request(
                    url, headers={"User-Agent": "viral-pipeline/broll_resolve", "Range": "bytes=0-0"})
                with urllib.request.urlopen(req2, timeout=timeout) as r:
                    ok = 200 <= r.status < 300 or r.status == 206
                    cr = r.headers.get("Content-Range")  # "bytes 0-0/<total>"
                    size = int(cr.rsplit("/", 1)[-1]) if cr and "/" in cr else None
                    return ok, size
            except Exception:
                return False, None
        return False, None
    except Exception:
        return False, None


def head_ok(url, timeout=HEAD_TIMEOUT):
    ok, _ = head_info(url, timeout)
    return ok


def pexels_photo_search(query, timeout=HEAD_TIMEOUT):
    key = load_key("PEXELS_API_KEY", "~/.config/pexels/credentials.env")
    if not key:
        return []
    params = {"query": query, "per_page": 15, "orientation": "landscape"}
    url = PEXELS_PHOTO_API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": key,
                                                "User-Agent": "viral-pipeline/broll_resolve"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        log(f"  pexels photo search '{query}' gagal: {e}")
        return []
    out = []
    for p in data.get("photos", []):
        src = p.get("src", {}).get("large")
        if src:
            out.append({"src": src, "photographer": p.get("photographer"), "provider": "pexels"})
    return out


def pixabay_photo_search(query, timeout=HEAD_TIMEOUT):
    key = load_key("PIXABAY_API_KEY", "~/.config/pixabay/credentials.env")
    if not key:
        return []
    params = {"key": key, "q": query, "image_type": "photo",
              "orientation": "horizontal", "per_page": 15, "safesearch": "true"}
    url = PIXABAY_PHOTO_API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "viral-pipeline/broll_resolve"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        log(f"  pixabay photo search '{query}' gagal: {e}")
        return []
    out = []
    for h in data.get("hits", []):
        src = h.get("largeImageURL")
        if src:
            out.append({"src": src, "photographer": h.get("user"), "provider": "pixabay"})
    return out


def find_photo(query, used_urls):
    """Pexels dulu (lisensi dianjurkan atribusi, kualitas kurasi lebih baik di
    pengalaman proyek ini -- lihat pexels_fetch.py), fallback Pixabay. Hindari
    URL yg sudah dipakai fase lain SELAMA run ini (query sama antar-fase ->
    hasil teratas sama -> foto berulang tanpa dedup, sama alasan `used_ids`
    di stock_common.py utk video)."""
    fresh_fallback = None
    for fn in (pexels_photo_search, pixabay_photo_search):
        for cand in fn(query):
            if not head_ok(cand["src"]):
                continue
            if cand["src"] not in used_urls:
                used_urls.add(cand["src"])
                return cand
            if fresh_fallback is None:
                fresh_fallback = cand  # semua kandidat segar abis -> pakai ulang drpd nol
    return fresh_fallback


def to_frame(sec, fps):
    return round((sec or 0) * fps)


def count_reviewed(pe_phases, pi_phases, n):
    """Berapa fase sudah pakai query MANUAL (override via manual-fetch.html
    ATAU hand-edit langsung spt job-20/21/22), bukan semantic_to_query()
    otomatis dari 14 label zero-shot CLIP (lihat SEMANTIC_QUERY_MAP di
    stock_common.py). query_is_override ditulis sama persis di
    pexels-plan.json & pixabay-plan.json oleh pexels_fetch.py/
    pixabay_fetch.py -- cukup cek salah satu True. SENGAJA tak hitung fase
    query_source=="gemini-auto" (lihat count_gemini_auto()) -- override
    mekanis itu TAK SAMA dgn direview manusia, jangan dicampur supaya
    count_reviewed() tetap jujur (lihat memory "Kegagalan menyamar jadi
    sukses")."""
    def is_human_reviewed(entry):
        return bool(entry) and entry.get("query_is_override") and entry.get("query_source") != "gemini-auto"
    return sum(
        1 for i in range(n)
        if is_human_reviewed(pe_phases.get(i)) or is_human_reviewed(pi_phases.get(i))
    )


def count_gemini_auto(pe_phases, pi_phases, n):
    """Berapa fase pakai query otomatis-TAPI-paham-konten (broll_query_gemini.py,
    baca babak cerita) -- tier TENGAH antara generik CLIP (job-3) & review
    manusia asli. Lihat count_reviewed() di atas."""
    def is_gemini_auto(entry):
        return bool(entry) and entry.get("query_is_override") and entry.get("query_source") == "gemini-auto"
    return sum(
        1 for i in range(n)
        if is_gemini_auto(pe_phases.get(i)) or is_gemini_auto(pi_phases.get(i))
    )


def resolve_phase(i, pexels_entry, pixabay_entry, fps, timeout, used_photo_urls):
    """1 fase -> dict broll item ATAU None (nol kandidat layak)."""
    for entry, provider in ((pexels_entry, "pexels"), (pixabay_entry, "pixabay")):
        if not entry or entry.get("status") != "planned":
            continue
        dur_sec = entry.get("dur_sec") or 0
        clip_dur = entry.get("clip_dur") or 0
        file_info = entry.get("file") or {}
        link = file_info.get("link")
        too_big = (file_info.get("h") or 0) > MAX_BROLL_VIDEO_H
        query = entry.get("query") or entry.get("semantic") or "cinematic b roll background"
        start_sec = entry.get("start") or 0
        if too_big:
            log(f"  fase{i} ({provider}): klip {file_info.get('w')}x{file_info.get('h')} "
                f"> {MAX_BROLL_VIDEO_H}p -- lewati video, coba foto/still")
        # 1 HEAD-check dipakai utk dua jalur (video DAN still) -- link yg
        # kebesaran didiskualifikasi dari KEDUANYA sekaligus (lihat catatan
        # MAX_BROLL_VIDEO_BYTES di atas).
        link_ok = False
        if link:
            link_ok, link_size = head_info(link, timeout)
            if link_ok and link_size is not None and link_size > MAX_BROLL_VIDEO_BYTES:
                log(f"  fase{i} ({provider}): file {link_size/1e6:.0f}MB > "
                    f"{MAX_BROLL_VIDEO_BYTES/1e6:.0f}MB -- lewati video+still, coba foto")
                link_ok = False
        if not too_big and clip_dur >= dur_sec and link_ok:
            return {
                "from_frame": to_frame(start_sec, fps),
                "duration_frames": to_frame(dur_sec, fps),
                "kind": "video",
                "src": link,
                "_provider": provider, "_phase": i,
            }
        # klip ada tapi lebih pendek dari fase -> coba foto dulu
        photo = find_photo(query, used_photo_urls)
        if photo:
            return {
                "from_frame": to_frame(start_sec, fps),
                "duration_frames": to_frame(dur_sec, fps),
                "kind": "photo",
                "src": photo["src"],
                "_provider": photo["provider"], "_phase": i,
            }
        # foto gagal tapi klip pendek MASIH hidup (dan bukan kebesaran) -> still drpd buang kandidat
        if link_ok:
            freeze_at = max(5, min(20, round(clip_dur * fps * 0.25)))
            return {
                "from_frame": to_frame(start_sec, fps),
                "duration_frames": to_frame(dur_sec, fps),
                "kind": "still",
                "src": link,
                "freeze_at": freeze_at,
                "_provider": provider, "_phase": i,
            }
    return None


def main():
    ap = argparse.ArgumentParser(description="Resolve broll[] live saat dispatch render.")
    ap.add_argument("job_base", help="path <repro_dir>/job-N (tanpa ekstensi)")
    ap.add_argument("--out", help="default <job_base>.broll.json")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--timeout", type=float, default=HEAD_TIMEOUT)
    ap.add_argument("--max-items", type=int, default=0, help="0 = semua fase")
    a = ap.parse_args()

    pexels_path = a.job_base + ".pexels-plan.json"
    pixabay_path = a.job_base + ".pixabay-plan.json"
    if not os.path.isfile(pexels_path) and not os.path.isfile(pixabay_path):
        log(f"GAGAL: dua2nya tak ada: {pexels_path} , {pixabay_path}")
        return 2

    pexels = json.load(open(pexels_path)) if os.path.isfile(pexels_path) else {"phases": []}
    pixabay = json.load(open(pixabay_path)) if os.path.isfile(pixabay_path) else {"phases": []}
    pe_phases = {p["i"]: p for p in pexels.get("phases", [])}
    pi_phases = {p["i"]: p for p in pixabay.get("phases", [])}
    n = max(max(pe_phases, default=-1), max(pi_phases, default=-1)) + 1

    # Insiden nyata 4/12 (job-3): b-roll live dipasang pakai plan yg 0/45 fase
    # di-review manual -- query 100% dari semantic_to_query() otomatis (14
    # label genre CLIP zero-shot, lihat SEMANTIC_QUERY_MAP stock_common.py),
    # hasilnya 62% fase job-3 nyatanya CUMA dapat 1 keyword yg sama ("laptop
    # typing technology"). Ini akar masalah yg SAMA persis dgn kenapa
    # orchestrator.py sudah mematikan fetch otomatis permanen 4/11 -- tapi
    # broll_resolve.py lolos krn baca plan APA ADANYA tanpa cek status review.
    # Keputusan user (4/12): job-3 TAK diulang (cuma latar redup, dampak kecil),
    # tapi pengaman ini WAJIB ada supaya job depan tak kejadian diam-diam lagi.
    n_reviewed = count_reviewed(pe_phases, pi_phases, n)
    n_gemini_auto = count_gemini_auto(pe_phases, pi_phases, n)
    n_generic = n - n_reviewed - n_gemini_auto
    if n_reviewed == n:
        log(f"✅ semua {n} fase sudah pakai query manual (ter-review).")
    elif n_generic == 0:
        log(f"ℹ️  {n_gemini_auto}/{n} fase pakai query Gemini-otomatis (paham konten "
            f"babak cerita, BUKAN direview manusia -- lihat broll_query_gemini.py), "
            f"{n_reviewed}/{n} ter-review manual. Cukup baik utk latar b-roll, tapi "
            f"kalau mau akurasi maksimal tetap bisa direview manual via "
            f"manual-fetch.html.")
    else:
        log(f"⚠️  PERINGATAN: {n_generic}/{n} fase MASIH query generik CLIP "
            f"(semantic_to_query(), 14 label genre, lihat "
            f"stock_common.SEMANTIC_QUERY_MAP) -- {n_gemini_auto}/{n} Gemini-otomatis, "
            f"{n_reviewed}/{n} ter-review manual. Footage generik KEMUNGKINAN "
            f"berulang (job-3 nyata: 62% fase cuma dapat 1 keyword sama). Review via "
            f"manual-fetch.html kalau mau relevansi lebih baik.")

    broll = []
    kinds_count = {"video": 0, "photo": 0, "still": 0}
    used_photo_urls = set()
    for i in range(n):
        if a.max_items and len(broll) >= a.max_items:
            break
        item = resolve_phase(i, pe_phases.get(i), pi_phases.get(i), a.fps, a.timeout, used_photo_urls)
        if not item:
            log(f"  fase{i}: nol kandidat layak (skip)")
            continue
        kinds_count[item["kind"]] += 1
        log(f"  fase{i}: {item['kind']} ({item['_provider']}) {item['src'][:70]}")
        del item["_provider"], item["_phase"]
        broll.append(item)

    out_path = a.out or (a.job_base + ".broll.json")
    json.dump({"broll": broll,
               "query_review": {"reviewed": n_reviewed, "gemini_auto": n_gemini_auto, "total": n}},
               open(out_path, "w"), ensure_ascii=False, indent=2)
    log(f"SELESAI: {len(broll)}/{n} fase dapat broll "
        f"(video={kinds_count['video']} photo={kinds_count['photo']} still={kinds_count['still']}) -> {out_path}")
    if n_generic > 0:
        log(f"⚠️  INGAT: {n_generic}/{n} query masih generik (nol review/Gemini) -- lihat peringatan di atas.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
