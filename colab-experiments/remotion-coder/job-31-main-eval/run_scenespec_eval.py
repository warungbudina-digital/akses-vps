#!/usr/bin/env python3
"""Uji TERPISAH dari codegen template: minta model menulis scenespec.json
(pemilihan TEMPLATE + ISI params) utk 1 window kontinu job-31 MAIN nyata,
HANYA pakai 28 template yg SUDAH ADA (bukan nulis komponen baru). Ini lebih
dekat ke pekerjaan nyata BRIEFING (authoring scenespec), bukan code-gen."""
import json
import re
import sys
import time
import requests

sys.path.insert(0, "/home/warungbudina/akses-vps/colab-experiments/remotion-coder")
from remotion_coder_client import TUNNEL_URL, MODEL, strip_fences

ZD = "/tmp/claude-1001/s/649008492196/scratchpad/job31_handoff/job-31-remotion-handoff-20261221T135812Z"
EVAL_DIR = "/home/warungbudina/akses-vps/colab-experiments/remotion-coder/job-31-main-eval"

RAW = json.load(open(ZD + "/job-data/job-31.remotion-props.json.RAW-STRUCTURAL-ONLY"))

WINDOW_LO, WINDOW_HI = 60032, 61893  # rekomendasi advisor: mulai 1 kalimat, ~62dtk nyata

TEMPLATE_TABLE = """| template | params | Cocok untuk |
|---|---|---|
| counter-reveal | {label, target, prefix, suffix, note, decimals} | Angka besar count-up + label |
| compare-split | {left:{characterId?,title,bullets[]}, right:{characterId?,title,bullets[]}} | Perbandingan 2 sisi |
| checklist-icons | {title?, items:[{text, ok:true|false}]} | Rangkuman/syarat/checklist |
| grid-cells | {rows, cols, filled, label?, dotsPerCell?, fillColor?, emptyColor?} | Progres N-unit terisi bertahap |
| step-cards | {title?, cards:[{label, state?, at?}], cta?:{text, at?}, footnote?} | Peta materi, transisi bab, rangkuman |
| formula-steps | {title?, rows:[{at?, parts:[{value, caption?, op?, at?, result?}]}], footnote?} | Rumus atau alur |
| card-pool | {title?, count?, cols?, picks?, pickAt?, countLabel?, footnote?} | Banyak pilihan lalu disaring |
| step-ladder | {title?, steps:[{value, label?, at?}], highlight?:{index, text, at?}, footnote?} | Tingkatan nilai/kesulitan |
| icon-spotlight | {title?, items:[{icon, label, at?}], selections?:[{index, at}], callout?:{term, text, at?}, footnote?} | Pilih kategori. icon: film,music,mic,gamepad,tag,person,sparkle |
| energy-pause | {title?, from?, to?, drainEnd?, badge?, footnote?} | Hampir menyerah |
| line-chart | {title?, yLabel?, xLabel?, points:[{x,y,at}], star?:{x,y,label,at}, notes?:[{text,at}], footnote?} | Grafik ilustratif |
| timeline-cut | {title?, rows:[{label,ok,start,end,at?}], contextStart?, contextLabel?, footnote?} | Potongan salah vs benar |
| level-meters | {title?, meters:[{label,before,after,focus?}], changeAt, beforeLabel, afterLabel, footnote?} | Keseimbangan audio |
| edit-compare | {title?, left:{label}, right:{label}, note?:{text,at}, footnote?} | Ramai efek vs bersih |
| phone-safezone | {zones:{top,bottom,side:{label,at}}, safe:{label,at}, sticker?:{text,badAt,moveAt}, footnote?} | Safe zone |
| chapter-title | {number?, kicker?, title, subtitle?, footnote?} | Kartu pembuka bab/segmen |
| fact-sheet | {title?, rows:[{label,value,at?,emphasis?}], footnote?, focus?} | Lembar fakta (landscape) |
| volume-rows | {title?, rows:[{label,sub?,total,hits?:[indeks],perLine?,tag?,at?,hitAt?,result?:{text,at?,tone?}}], footnote?} | Jumlah percobaan vs hasil |
| segment-bar | {title?, segments:[{label,sub?,note?,weight,at?,tone?:"hi"|"ok"|"bad"|"neutral"}], minShare?, cycle?, footnote?} | Batang terbagi proporsional (mis. porsi 70/30) |
| data-table | {title?, columns:[{label,at?}], rows:[{cells[],at?,highlight?,hiAt?,cellAt?[]}], footnote?} | Tabel/spreadsheet |
| funnel-drop | {title?, stages:[{value,label,at?,share?,goal?}], cta?:{text,at?}, footnote?} | Corong penyusutan |
| phase-roadmap | {title?, phases:[{label,goal?,state?:"active"|"done"|"idle",bullets?:[{text,at?}]}], footnote?} | Roadmap fase berdampingan |
| big-statement | {kicker?, lines:[{text,at?,tone?:"text"|"hi"|"ok"|"bad",size?:"xl"|"l"|"m",strike?}], footnote?} | Klaim utama, pertanyaan retoris, kesimpulan, CTA |
| flow-nodes | {title?, nodes:[{label,sub?,at?,tone?}], links?:"chain"|"converge"|"diverge", edgeLabel?, footnote?} | Simpul+panah mengalir (proses berurutan) |
| event-timeline | {title?, events:[{date,text,at?,tone?}], footnote?} | Garis waktu vertikal (PORTRAIT only) |
| bar-shift | {title?, bars:[{label,from,to,fromLabel,toLabel,tone?}], changeAt, beforeLabel?, afterLabel?, footnote?} | Batang bergeser awal->akhir |
| fact-stack | {title?, rows:[{label,value,at?,emphasis?,tone?}], footnote?} | Fakta vertikal (PORTRAIT only, JANGAN pakai di landscape) |
| dialog-bubbles | {title?, speakers?:{left?:{characterId?,label?}, right?:{characterId?,label?}}, bubbles:[{text,at,side?:"left"|"right",kind?:"quote"|"note",typing?}]} | Gelembung ucapan/kutipan/keraguan muncul 1 per 1 |"""

EXAMPLE_SCENE_OUTSIDE_WINDOW = """Contoh 1 scene (dari bagian LAIN job ini, BUKAN dari window yg diminta --
cuma contoh bentuk, isi beda total):
{
  "from_frame": 54156, "duration_frames": 927, "template": "counter-reveal",
  "params": { "label": "Total omzet produk digital", "target": 23, "prefix": "$", "suffix": " juta", "note": "butuh proses bertahun-tahun" }
}"""

SYSTEM_PROMPT = f"""Anda menulis POTONGAN "scenespec.json" (bukan kode) utk composition Remotion
"ExplainerFromSpec" -- video explainer job-31 (1920x1080 landscape, 30fps).

Tugas: isi array `scenes[]` utk SATU rentang frame real berdasarkan caption asli
(disediakan di user prompt), HANYA memakai template yg SUDAH ADA di tabel ini
(JANGAN karang nama template baru, JANGAN tulis kode komponen):

{TEMPLATE_TABLE}

ATURAN WAJIB:
- Balas HANYA JSON valid: {{"scenes": [...]}} -- TANPA markdown fence, TANPA penjelasan.
- `scenes[].template` WAJIB salah satu nama persis dari tabel di atas.
- `scenes[].params` WAJIB sesuai bentuk kolom params template itu (field opsional `?` boleh
  dikosongkan, field wajib HARUS diisi).
- `scenes[].from_frame`/`duration_frames` dalam FRAME GLOBAL (bukan detik), TIDAK TUMPANG
  TINDIH antar scene, berurutan naik, dan sebaiknya mulai/berakhir di batas caption (jangan
  motong di tengah 1 caption kalau bisa dihindari).
- Field `at` (dan sejenisnya: pickAt/changeAt/badAt/moveAt/drainEnd/hitAt/dst) WAJIB frame
  LOKAL (frame global dikurangi `from_frame` scene itu sendiri), WAJIB urut naik dalam 1
  scene, dan HARUS lebih kecil dari `duration_frames` scene itu.
- SEMUA angka/klaim/istilah di `params` WAJIB benar-benar disebut di caption yang diberikan
  (JANGAN karang angka baru, JANGAN karang klaim yang tak ada di caption).
- video ini LANDSCAPE -- JANGAN pakai `event-timeline`/`fact-stack` (keduanya portrait-only).
- Scene TIDAK WAJIB mencakup 100% rentang -- caption yg tak tercakup otomatis fallback
  caption-only (aman, nol error), jadi lebih baik skip drpd maksa template yang tak cocok.

{EXAMPLE_SCENE_OUTSIDE_WINDOW}
"""


def build_user_prompt():
    caps = [c for c in RAW["captions"] if WINDOW_LO <= c["from_frame"] < WINDOW_HI]
    lines = [f'frame {c["from_frame"]}-{c["from_frame"]+c["duration_frames"]}: "{c["text"]}"' for c in caps]
    return (
        f"Window: frame {WINDOW_LO} s/d {WINDOW_HI} (job-31 MAIN, 30fps). Caption asli "
        f"berurutan di window ini:\n\n" + "\n".join(lines) +
        "\n\nTulis scenespec.scenes[] utk window ini (boleh skip bagian yg tak cocok "
        "template manapun)."
    )


def call_model(system_prompt, user_prompt, feedback=None, seed=0, num_ctx=16384, timeout=400):
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    if feedback:
        messages.append({"role": "assistant", "content": feedback["prev_raw"]})
        messages.append({"role": "user", "content": feedback["errors_text"]})
    t0 = time.time()
    r = requests.post(TUNNEL_URL, json={
        "model": MODEL, "messages": messages, "stream": False, "format": "json",
        "options": {"num_ctx": num_ctx, "temperature": 0.2, "seed": seed},
    }, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    return data, round(time.time() - t0, 2)


VALID_TEMPLATES = {
    "counter-reveal", "compare-split", "checklist-icons", "grid-cells", "step-cards",
    "formula-steps", "card-pool", "step-ladder", "icon-spotlight", "energy-pause",
    "line-chart", "timeline-cut", "level-meters", "edit-compare", "phone-safezone",
    "dialog-bubbles", "chapter-title", "fact-sheet", "volume-rows", "segment-bar",
    "data-table", "funnel-drop", "phase-roadmap", "big-statement", "flow-nodes",
    "event-timeline", "bar-shift", "fact-stack",
}
LANDSCAPE_BANNED = {"event-timeline", "fact-stack"}


def validate(obj, caption_text_all):
    errors = []
    scenes = obj.get("scenes") if isinstance(obj, dict) else None
    if not isinstance(scenes, list) or not scenes:
        return ["'scenes' tidak ada / bukan list / kosong"]
    prev_end = None
    for i, sc in enumerate(scenes):
        tag = f"scene[{i}]"
        tpl = sc.get("template")
        if tpl not in VALID_TEMPLATES:
            errors.append(f"{tag}: template '{tpl}' tak dikenal (bukan dari 28 template)")
            continue
        if tpl in LANDSCAPE_BANNED:
            errors.append(f"{tag}: template '{tpl}' portrait-only, dilarang di video landscape ini")
        ff = sc.get("from_frame")
        df = sc.get("duration_frames")
        if not isinstance(ff, int) or not isinstance(df, int) or df <= 0:
            errors.append(f"{tag}: from_frame/duration_frames tak valid ({ff}, {df})")
            continue
        if ff < WINDOW_LO or ff + df > WINDOW_HI:
            errors.append(f"{tag}: rentang [{ff},{ff+df}) keluar window [{WINDOW_LO},{WINDOW_HI})")
        if prev_end is not None and ff < prev_end:
            errors.append(f"{tag}: from_frame={ff} tumpang tindih dgn scene sebelumnya (berakhir {prev_end})")
        prev_end = ff + df
        ats = []

        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if k == "at" or k.endswith("At") or k in ("drainEnd", "changeAt"):
                        if isinstance(v, (int, float)):
                            ats.append(v)
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(sc.get("params", {}))
        if ats:
            if any(a >= df for a in ats):
                errors.append(f"{tag}: ada 'at' >= duration_frames scene ({max(ats)} >= {df})")
            if ats != sorted(ats):
                errors.append(f"{tag}: nilai 'at' tak urut naik di dalam scene ini")
        numbers_in_params = re.findall(r'"\s*:\s*"?(-?\d+(?:[.,]\d+)?)', json.dumps(sc.get("params", {})))
        for n in numbers_in_params:
            n_clean = n.replace(",", "")
            if n_clean not in caption_text_all and n.replace(".", "") not in caption_text_all:
                pass  # longgar: angka kecil (indeks/at) wajar tak match caption, cuma info
    return errors


def main():
    caps = [c for c in RAW["captions"] if WINDOW_LO <= c["from_frame"] < WINDOW_HI]
    caption_text_all = " ".join(c["text"] for c in caps)
    user_prompt = build_user_prompt()
    with open(f"{EVAL_DIR}/prompts/scenespec-user.txt", "w") as f:
        f.write(user_prompt)
    with open(f"{EVAL_DIR}/prompts/scenespec-system.txt", "w") as f:
        f.write(SYSTEM_PROMPT)

    data, dur = call_model(SYSTEM_PROMPT, user_prompt, seed=0)
    msg = data.get("message", {}).get("content", "")
    raw = strip_fences(msg)
    print(f"attempt1: dur={dur}s prompt_eval_count={data.get('prompt_eval_count')} "
          f"eval_count={data.get('eval_count')} done_reason={data.get('done_reason')}", file=sys.stderr)
    with open(f"{EVAL_DIR}/raw/scenespec-attempt1.json", "w") as f:
        f.write(raw)

    try:
        obj1 = json.loads(raw)
        errors1 = validate(obj1, caption_text_all)
    except json.JSONDecodeError as e:
        obj1 = None
        errors1 = [f"JSON tak valid: {e}"]
    print("errors attempt1:", json.dumps(errors1, ensure_ascii=False, indent=2), file=sys.stderr)

    final_obj, final_errors, attempt = obj1, errors1, 1
    if errors1:
        errors_text = "Validator menemukan masalah berikut di JSON kamu, PERBAIKI dan balas ULANG " \
            "HANYA JSON scenespec yang sudah benar (JANGAN ulangi penjelasan):\n" + "\n".join(f"- {e}" for e in errors1)
        data2, dur2 = call_model(SYSTEM_PROMPT, user_prompt, feedback={"prev_raw": raw, "errors_text": errors_text}, seed=0)
        msg2 = data2.get("message", {}).get("content", "")
        raw2 = strip_fences(msg2)
        print(f"attempt2: dur={dur2}s prompt_eval_count={data2.get('prompt_eval_count')} "
              f"eval_count={data2.get('eval_count')}", file=sys.stderr)
        with open(f"{EVAL_DIR}/raw/scenespec-attempt2.json", "w") as f:
            f.write(raw2)
        try:
            obj2 = json.loads(raw2)
            errors2 = validate(obj2, caption_text_all)
        except json.JSONDecodeError as e:
            obj2 = None
            errors2 = [f"JSON tak valid: {e}"]
        print("errors attempt2:", json.dumps(errors2, ensure_ascii=False, indent=2), file=sys.stderr)
        final_obj, final_errors, attempt = obj2, errors2, 2

    with open(f"{EVAL_DIR}/fixed/scenespec-final.json", "w") as f:
        json.dump({"attempt_used": attempt, "errors_remaining": final_errors, "scenespec": final_obj}, f,
                  ensure_ascii=False, indent=2)
    print(f"\nSelesai, attempt dipakai={attempt}, errors_remaining={len(final_errors)}", file=sys.stderr)


if __name__ == "__main__":
    main()
