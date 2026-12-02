#!/usr/bin/env python3
"""ir_to_remotion.py — PENERJEMAH IR (viral_analyzer) -> props Remotion untuk
composition "ReproFromIR" (repo remotion-gha-test). Sibling ir_to_vn.py, baca
IR yang SAMA, tapi target konsumen beda (Remotion render, bukan VN-on-phone).

Target = FIDELITY STRUKTURAL (timing caption + urutan fase), BUKAN pixel-identik
— prinsip sama dengan ir_to_vn.py. Latar render ReproFromIR selalu flat
green-screen (lihat ReproVideo.jsx) jadi `phases` di sini CUMA dipakai utk flag
`hook` (fase pertama = perlakuan visual beda di CAPTION), BUKAN warna latar.

KONTRAK LOCK (penting kalau file output ini mau direvisi model/orang lain nanti):
field from_frame/duration_frames/total_frames DITURUNKAN LANGSUNG dari timing IR
asli. Revisi TAMPILAN (warna/font/animasi) aman dilakukan di ReproVideo.jsx tanpa
menyentuh file ini sama sekali. Kalau file props JSON ini sendiri yang direvisi,
JANGAN ubah field timing itu -- itu yang menjaga video hasil render tetap sama
panjang & sama urutan dengan video sumber.

Output: <out>.remotion-props.json

Pakai: ir_to_remotion.py <ir.json> [--out DIR/basename] [--min-phase-sec 6] [--max-words-per-line 5]
"""
import json, sys, os, argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ir_to_vn import phases  # reuse -- JANGAN duplikasi logika merge-fase

FPS = 30  # konvensi CarouselVideo.jsx, bukan fps sumber IR


def to_frame(t):
    return round((t or 0) * FPS)


def split_into_lines(text, max_words):
    words = text.split()
    if not words:
        return []
    return [" ".join(words[i:i + max_words]) for i in range(0, len(words), max_words)]


def build_captions(subs, max_words):
    """subtitle_segments asli -> baris pendek (pola caption short-form), durasi
    tiap baris proporsional jumlah kata x durasi segmen asli. Boundary dihitung
    KUMULATIF (bukan per-baris independen) supaya kontigu & total persis cocok
    rentang segmen asli -- pola sama dgn fix "frame kontigu" di watchdog session
    lain, hindari gap/overlap dari rounding berulang."""
    out = []
    for seg in subs:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        start, end = seg.get("start", 0) or 0, seg.get("end", 0) or 0
        if end <= start:
            continue
        lines = split_into_lines(text, max_words)
        if not lines:
            continue
        seg_from = to_frame(start)
        seg_frames = max(len(lines), to_frame(end) - seg_from)  # >=1 frame/baris
        word_counts = [len(l.split()) for l in lines]
        total_words = sum(word_counts)
        boundaries = [0]
        cum = 0
        for w in word_counts:
            cum += w
            boundaries.append(max(boundaries[-1] + 1, round(seg_frames * cum / total_words)))
        boundaries[-1] = max(boundaries[-1], seg_frames)  # baris terakhir tutup pas di akhir segmen
        for i, line in enumerate(lines):
            f0, f1 = boundaries[i], boundaries[i + 1]
            if f1 <= f0:
                f1 = f0 + 1
            out.append({"from_frame": seg_from + f0, "duration_frames": f1 - f0, "text": line})
    return out


def build_phases(scenes, min_phase_sec):
    """phases() dari ir_to_vn -> frame boundary + flag hook (fase pertama saja --
    hook_strength per-scene terbukti noisy, ~37% scene strong_hook di data nyata,
    bukan sinyal "3 detik pembuka" yang bersih)."""
    ph = phases(scenes, min_phase_sec)
    out = []
    for i, p in enumerate(ph):
        f0, f1 = to_frame(p["start"]), to_frame(p["end"])
        out.append({
            "from_frame": f0,
            "duration_frames": max(1, f1 - f0),
            "semantic": p["semantic"],
            "hook": i == 0,
        })
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ir")
    ap.add_argument("--out")
    ap.add_argument("--min-phase-sec", type=float, default=6.0)
    ap.add_argument("--max-words-per-line", type=int, default=5)
    a = ap.parse_args()

    d = json.load(open(a.ir))
    scenes = d.get("scene_analysis") or []
    subs = d.get("subtitle_segments") or []

    captions = build_captions(subs, a.max_words_per_line)
    phase_list = build_phases(scenes, a.min_phase_sec)
    cuts = [to_frame(s.get("start", 0)) for s in scenes]
    strong_hook_ts = [round(s.get("start", 0) or 0, 2) for s in scenes if s.get("hook_strength") == "strong_hook"]

    width = d.get("width") or 1080
    height = d.get("height") or 1920
    duration_sec = d.get("duration_sec") or (scenes[-1].get("end", 0) if scenes else 0)
    total_frames = max(1, to_frame(duration_sec))

    props = {
        "fps": FPS,
        "width": width,
        "height": height,
        "total_frames": total_frames,
        "captions": captions,
        "phases": phase_list,
        "cuts": cuts,
        "strong_hook_timestamps_sec": strong_hook_ts,
    }

    base = a.out or os.path.splitext(a.ir)[0]
    out_path = base + ".remotion-props.json"
    with open(out_path, "w") as f:
        json.dump(props, f, ensure_ascii=False, indent=2)

    print(f"video: {d.get('video')}")
    print(f"duration_sec={duration_sec} total_frames={total_frames} fps={FPS} aspect={width}x{height}")
    print(f"captions: {len(captions)} baris (dari {len(subs)} subtitle_segments asli, max {a.max_words_per_line} kata/baris)")
    print(f"phases: {len(phase_list)} (min_phase_sec={a.min_phase_sec}, fase-0 = hook)")
    print(f"cuts: {len(cuts)}  strong_hook scenes: {len(strong_hook_ts)}")
    print(f"-> {out_path}")


if __name__ == "__main__":
    main()
