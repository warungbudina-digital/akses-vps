#!/usr/bin/env python3
"""
broll_query_gemini.py — hasilkan query stock-footage per fase dari
<job>.story-script.md lewat SATU panggilan Gemini (key gratis AI Studio,
lihat gemini_common.py), gantinya query generik 14-label CLIP zero-shot
(semantic_to_query() di stock_common.py) -- itu akar masalah insiden job-3
(0/45 fase direview -> 62% fase cuma dapat 1 keyword sama, lihat
broll_resolve.py docstring).

BUKAN pengganti review manusia (manual-fetch.html) -- ini tier KETIGA:
"otomatis tapi paham konten" (baca babak cerita), beda dari "otomatis generik
CLIP" (job-3) dan "direview manusia" (query_is_override asli). Caller WAJIB
tandai hasil sini dgn field query_source="gemini-auto" di plan JSON (lihat
orchestrator.py fetch_and_push_footage()) -- JANGAN diam-diam dianggap sama
dgn override manusia, supaya count_reviewed() di broll_resolve.py tetap
jujur (lihat memory "Kegagalan menyamar jadi sukses").

Pemakaian:
  python3 broll_query_gemini.py <repro_dir>/job-N --n-phases 12 --out job-N.broll-queries.json

Exit 0 selalu kecuali argumen salah -- kegagalan Gemini (key absen, network,
safety-block, dll) dicatat ke stderr & keluarkan file KOSONG ({}), caller
(orchestrator.py) WAJIB lanjut pakai plan generik lama kalau ini kosong
(sama spt toleransi job-3: b-roll cuma latar redup, nol gagal fatal).
"""
import argparse
import json
import os
import re
import sys

import gemini_common

BABAK_RE = re.compile(r"^### Babak (\d+) [—-] (.*)$", re.MULTILINE)


def parse_story_script(path):
    """{0: (title, body), ...} -- Babak N (1-based) -> index N-1, sama pola
    regex dgn manual_fetch_api.py._parse_story_script (dua tempat baca
    format sama, sengaja tak disatukan modulnya biar nol dependency silang
    dashboard<->orchestrator)."""
    if not os.path.isfile(path):
        return {}
    text = open(path, encoding="utf-8").read()
    matches = list(BABAK_RE.finditer(text))
    out = {}
    for j, m in enumerate(matches):
        n = int(m.group(1))
        title = m.group(2).strip()
        start = m.end()
        end = matches[j + 1].start() if j + 1 < len(matches) else len(text)
        out[n - 1] = (title, text[start:end].strip())
    return out


def load_semantic_hints(job_base):
    """Label semantic (14 genre CLIP) dari plan dry-run yg SUDAH ada -- cuma
    dipakai sbg petunjuk tambahan, bukan sumber utama query."""
    for suf in (".pexels-plan.json", ".pixabay-plan.json"):
        p = job_base + suf
        if os.path.isfile(p):
            try:
                d = json.load(open(p))
            except Exception:
                continue
            return {ph["i"]: ph.get("semantic", "") for ph in d.get("phases", [])}
    return {}


def generate_queries(babak_map, n_phases, semantic_hints, timeout=60):
    """SATU panggilan Gemini utk semua fase (pola sama ir_to_vn.py: 1 call
    batch lebih murah & lebih konsisten gaya drpd N call terpisah)."""
    items = []
    for i in range(n_phases):
        title, body = babak_map.get(i, ("", ""))
        items.append({
            "i": i,
            "babak_title": title,
            "babak_text": body[:500],
            "semantic_hint": semantic_hints.get(i, ""),
        })
    prompt = (
        "Kamu asisten pemilih stock-footage b-roll utk video explainer. Untuk "
        "TIAP fase di array JSON di bawah, buat SATU search query bahasa "
        "INGGRIS (3-6 kata) yg SPESIFIK isi fase itu (baca babak_title + "
        "babak_text) -- BUKAN genre/label generik spt 'laptop typing "
        "technology' atau 'abstract motion background' atau 'office worker'. "
        "Query harus benda/adegan VISUAL konkret yg relevan dgn topik fase "
        "itu (mis. fase bicara roket SpaceX -> 'rocket launch night sky', "
        "BUKAN 'space technology'; fase bicara gugatan hukum -> 'courthouse "
        "gavel closeup', BUKAN 'legal document'). `semantic_hint` cuma "
        "petunjuk KASAR (14 label genre CLIP, boleh diabaikan kalau "
        "babak_text kasih info lebih spesifik). Balas HANYA JSON object "
        '{"<i>": "query", ...} satu entri per fase (total PERSIS '
        f"{n_phases} entri), tanpa teks lain.\n\n"
        + json.dumps(items, ensure_ascii=False)
    )
    api_key, model = gemini_common.load_key()
    raw = gemini_common.generate(prompt, api_key, model, timeout=timeout, json_mode=True)
    data = json.loads(raw)
    out = {}
    for k, v in data.items():
        v = (v or "").strip()
        if v:
            out[int(k)] = v[:200]
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("job_base", help="path <repro_dir>/job-N (tanpa ekstensi)")
    ap.add_argument("--n-phases", type=int, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=float, default=60)
    a = ap.parse_args()

    babak = parse_story_script(a.job_base + ".story-script.md")
    semantic_hints = load_semantic_hints(a.job_base)

    queries = {}
    if a.n_phases > 0:
        try:
            queries = generate_queries(babak, a.n_phases, semantic_hints, a.timeout)
        except Exception as e:
            print(f"[broll_query_gemini] GAGAL generate (lanjut pakai plan generik lama): {e!r}",
                  file=sys.stderr)

    json.dump({str(k): v for k, v in queries.items()}, open(a.out, "w"),
               ensure_ascii=False, indent=2)
    print(f"[broll_query_gemini] {len(queries)}/{a.n_phases} query dihasilkan -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
