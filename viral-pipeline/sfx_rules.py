#!/usr/bin/env python3
"""sfx_rules.py — turunan OTOMATIS kategori+cue sound effect (SFX) dari
<job>.scenespec.json. Dipakai DUA sisi (nol logic ganda): remotion_api.py
(berapa banyak & kategori apa yang perlu di-mux ke render) dan
package_remotion_handoff.py (kategori apa yang perlu disediakan di ZIP
handoff supaya AI lain bisa memilih). stdlib-only.

Lihat plan nifty-launching-hamming.md bagian "v4" utk rasional lengkap
tiap keputusan di bawah (kenapa boundary whoosh, kenapa registry template
kecil sengaja, dll).
"""

MIN_SCENE_FRAMES = 45       # 1.5dtk @30fps -- scene lebih pendek dilewati (cegah banjir bunyi)
MIN_CUE_GAP_FRAMES = 15     # cue berjarak lebih dekat dari ini dari cue SEBELUMNYA dibuang


def _counter_reveal_cues(from_frame, duration_frames, params):
    """tick tersebar di 60% awal durasi (fase "hitung naik") + 1 ding tepat
    di akhir scene (reveal angka final)."""
    cues = []
    count_span = max(1, int(duration_frames * 0.6))
    n_ticks = max(1, min(6, count_span // 10))
    for i in range(n_ticks):
        f = from_frame + int(count_span * (i + 1) / (n_ticks + 1))
        cues.append({"frame": f, "category": "tick", "intensity": 1})
    cues.append({"frame": from_frame + duration_frames - 1, "category": "ding", "intensity": 2})
    return cues


def _step_cards_cues(from_frame, duration_frames, params):
    """1 pop di tiap cards[].at terisi (field lokal-ke-scene, sudah ada di
    skema StepCards -- lihat SCENESPEC.md)."""
    cues = []
    for card in (params.get("cards") or []):
        at = card.get("at")
        if isinstance(at, (int, float)):
            cues.append({"frame": from_frame + int(at), "category": "pop", "intensity": 1})
    return cues


# Registry KECIL sengaja (fase 1) -- template yg BELUM terdaftar di sini
# dilewati diam-diam (boundary whoosh scene tetap jalan terlepas dari ini).
# Nambah template baru = nambah 1 entry, nol migrasi yg sudah ada.
TEMPLATE_SFX = {
    "counter-reveal": _counter_reveal_cues,
    "step-cards": _step_cards_cues,
    "energy-pause": lambda *_: [],   # eksplisit "none" -- jeda sengaja, nol bunyi
}


def derive_cues(scenespec, props_meta=None):
    """-> list[{frame, category, intensity, scene_index}], frame ABSOLUT
    (frame-space sama dgn captions/scenes -- bukan lokal-ke-scene).
    `scene_index` = indeks scene asal (0-based di `scenes[]`, cocok dgn
    `sfx_cues.json` override -- lihat SCENESPEC.md §Sound effect) atau None
    utk cue asal-chapter (bukan scene tertentu). `props_meta` diterima tapi
    belum dipakai fase 1 (reserved utk aturan berbasis fps/durasi total di
    fase 2 -- lihat non-goals di plan)."""
    if not isinstance(scenespec, dict):
        return []
    scenes = scenespec.get("scenes") or []
    chapters = scenespec.get("chapters") or []
    cues = []

    for scene_idx, s in enumerate(scenes):
        if not isinstance(s, dict):
            continue
        try:
            ff = int(s["from_frame"])
            dur = int(s["duration_frames"])
        except (KeyError, TypeError, ValueError):
            continue
        if dur < MIN_SCENE_FRAMES:
            continue
        cues.append({"frame": ff, "category": "whoosh", "intensity": 1, "scene_index": scene_idx})
        fn = TEMPLATE_SFX.get(s.get("template"))
        if fn:
            for c in fn(ff, dur, s.get("params") or {}):
                c["scene_index"] = scene_idx
                cues.append(c)

    for i, c in enumerate(chapters):
        if i == 0 or not isinstance(c, dict):
            continue  # bab pertama @frame 0 -- video belum mulai apa pun, nol whoosh
        try:
            ff = int(c["from_frame"])
        except (KeyError, TypeError, ValueError):
            continue
        cues.append({"frame": ff, "category": "whoosh-long", "intensity": 2, "scene_index": None})

    cues.sort(key=lambda c: c["frame"])
    filtered = []
    for c in cues:
        if filtered and c["frame"] - filtered[-1]["frame"] < MIN_CUE_GAP_FRAMES:
            continue
        filtered.append(c)
    return filtered


def needed_categories(scenespec):
    """-> {kategori: jumlah_dipakai} dari scenespec -- dipanggil SEBELUM
    ensure_cached() utk tau apa yg perlu disediakan."""
    counts = {}
    for c in derive_cues(scenespec):
        counts[c["category"]] = counts.get(c["category"], 0) + 1
    return counts


if __name__ == "__main__":
    import json
    import sys

    spec = json.load(open(sys.argv[1]))
    cats = needed_categories(spec)
    cues = derive_cues(spec)
    print(f"kategori dibutuhkan: {cats}")
    print(f"total cue: {len(cues)}")
    for c in cues:
        print(" ", c)
