#!/usr/bin/env python3
"""Uji code-gen qwen2.5-coder:14b-instruct (tunnel hub->Colab) memakai 3 beat
NYATA dari job-31-short (bukan reuse 28 template ExplainerFromSpec yg sudah
ada -- supaya benar2 menguji generate, bukan copy). Isolated: tulis hasil ke
job-31-eval/, TIDAK menyentuh remotion-project/ asli atau registry TEMPLATES.
num_ctx DIJAGA 16384 konstan di semua call (ganti num_ctx bisa paksa reload
model, cold-load pernah 233dtk > timeout 180dtk lama)."""
import json
import re
import sys
import time
import requests

sys.path.insert(0, "/home/warungbudina/akses-vps/colab-experiments/remotion-coder")
from remotion_coder_client import fix_missing_remotion_imports, strip_fences, TUNNEL_URL, MODEL

ZD = "/tmp/claude-1001/s/649008492196/scratchpad/job31_handoff/job-31-remotion-handoff-20261221T135812Z/remotion-project/src/explainer"
EVAL_DIR = "/home/warungbudina/akses-vps/colab-experiments/remotion-coder/job-31-eval"

def read(path):
    with open(path) as f:
        return f.read()

STAGE_JSX = read(f"{ZD}/Stage.jsx")
MOTION_JS = read(f"{ZD}/motion.js")
BIGSTATEMENT_JSX = read(f"{ZD}/templates/BigStatement.jsx")

SYSTEM_PROMPT = f"""Anda menulis SATU file komponen React baru untuk composition Remotion
"ExplainerFromSpec" (video pipeline produksi nyata, remotion@4.0.290, react@18.3.1).

KONTRAK WAJIB (lihat SCENESPEC.md proyek ini):
- JSX MURNI, bukan TSX.
- Signature fungsi WAJIB: ({{ width, height, durationInFrames, params, palette, characters }}) => {{ ... }}
  -- panggil useCurrentFrame() sendiri di dalam komponen (Remotion otomatis beri frame LOKAL
  lewat <Sequence> pembungkusnya, JANGAN hitung offset manual).
- GENERIK total: NOL teks/warna/nama hardcoded di dalam komponen. SEMUA teks lewat `params`,
  SEMUA warna lewat `palette` (fallback warna netral kalau field palette kosong, pola:
  `palette.text || "#FFFFFF"`). Supaya reusable lintas job lain.
- Animasi HANYA dari useCurrentFrame/interpolate/spring (package "remotion"). NOL CSS
  animation/@keyframes/transition, NOL setTimeout, NOL Math.random() tanpa seed (harus
  deterministik utk render frame-by-frame headless).
- NOL <Audio>/staticFile -- render Remotion ini SENGAJA senyap total, SFX ditempel
  belakangan di luar kode ini.
- Import HANYA dari "remotion", "react", dan file lokal relatif proyek ini (lihat contoh:
  "../Stage.jsx", "../motion.js"). JANGAN import package npm lain.
- Pakai `<Stage>` (wadah resmi, lihat contoh di bawah) utk bungkus isi -- JANGAN bikin
  posisi absolute manual sendiri thd `height`/`width` penuh, Stage sudah urus zona aman.
- Reuse primitif gerak yg SUDAH ADA di motion.js (idleY, idleScale, popAt, fadeAt,
  enterStyle, CLAMP) -- JANGAN reinvent easing dari nol.
- `palette` HANYA py field berikut (lihat SCENESPEC.md): `bg, text, ok, bad, highlight`.
  JANGAN karang nama field lain spt `palette.background`/`palette.accent` dst -- field
  karangan SELALU undefined di scenespec asli, fallback-nya jadi permanen diam2.
- NOL hex/rgb/warna literal LANGSUNG dipakai di style ATAU di SVG (termasuk di dalam
  <stop>/fill/stroke) -- SEMUA warna WAJIB lewat variabel `palette.xxx || fallback-netral`
  yg dideklarasikan di atas, termasuk gradient SVG.
- WAJIB `import {{ sansFont }} from "../../ReproVideo.jsx";` lalu pakai `fontFamily: sansFont`
  utk SEMUA teks. JANGAN `fontFamily: "sans-serif"` generik.
- SEMUA ukuran (termasuk elemen kecil spt garis/titik penunjuk) WAJIB fraksi
  `width`/`height` (mis. `height * 0.01`) -- NOL px literal tetap spt `"10px"`, supaya
  template sama tetap proporsional di resolusi/rasio lain.
- Transisi antar-state (muncul/hilang, A->B) WAJIB kontinu lewat `interpolate`/`spring` --
  NOL ternary on/off sekali-lompat (mis. `opacity: frame < x ? 1 : 0`) di momen penting.
- SETIAP elemen yg sedang jadi FOKUS aktif (bukan cuma judul/kicker) WAJIB tetap dpt
  idleY/idleScale selama ia tampil -- jangan cuma elemen tertentu yg dpt idle, yg lain diam.
- JANGAN duplikat key yg sama di 1 object style (mis. 2x `transform:` di object sama --
  key kedua diam2 menimpa yg pertama). Gabung jadi SATU string kalau butuh >1 transform,
  mis. `transform: \`translateY(-50%) rotate(${{deg}}deg)\``.
- Balas HANYA kode JSX lengkap siap pakai. TANPA markdown fence (```), TANPA penjelasan
  sebelum/sesudah kode.

ATURAN GAYA RUMAH (house-style, WAJIB):
- Elemen masuk: ease-out, bukan fade polos (gabung scale/translate+opacity).
- Elemen dalam 1 scene muncul BERGANTIAN (selisih ~0,1-0,2dtk / 3-6 frame @30fps), bukan
  serentak semua.
- Objek fokus WAJIB ada gerak idle (napas/goyang kecil) sepanjang scene tampil -- NOL
  elemen diam total >0,15dtk (>4-5 frame).
- Maksimal 2 objek naratif tampil bersamaan (bukan kategori grid/data-viz).
- Variasikan tempo, jangan 1 efek sama di semua elemen.
- HINDARI: gradasi ungu-biru generik, card rounded+shadow abu2 generik (gaya dashboard AI),
  EMOJI sbg ilustrasi (kalau perlu ikon, gambar SVG geometris sederhana sendiri).

=== Contoh asli 1: Stage.jsx (wadah WAJIB dipakai) ===
{STAGE_JSX}
=== Contoh asli 2: motion.js (primitif gerak WAJIB di-reuse) ===
{MOTION_JS}
=== Contoh asli 3: templates/BigStatement.jsx (contoh template lengkap, gaya+pola yg harus diikuti) ===
{BIGSTATEMENT_JSX}
"""

# 3 beat ASLI dari job-31-short (fps 30, total_frames 736, 9:16 1080x1920).
# Dipilih KHUSUS krn tak satupun dari 28 template terdaftar cocok -- supaya
# test ini menguji GENERATE, bukan reuse. Beat 3 DITAHAN (held-out, lihat
# step 5 rencana: dipakai lagi setelah system prompt direvisi dari temuan
# beat 1+2, utk bandingkan before/after).
TASKS = [
    {
        "id": "source-reveal",
        "held_out": False,
        "frame_range": "220-370 (narasi: 'Sulit untuk mempercayai bahwa hal itu berawal dari sekadar sebuah foto.')",
        "user_prompt": """Buat file template baru bernama SourceReveal (export const SourceReveal).

Konsep: 1 objek SUMBER sederhana (ikon kotak foto) berubah/transform jadi 1 objek HASIL
yg lebih "mewah" (ikon kotak film/video dgn sedikit kilau), menekankan betapa besar lompatan
dari sumber sederhana ke hasil akhir yg mengesankan. Bukan cuma morph diam -- butuh anticipation
kecil lalu transform dgn pantulan (spring), baru mengendap jadi idle.

params yg diterima komponen ini (SEMUA via params, JANGAN hardcode nilainya di kode):
{
  sourceLabel: string,   // label di bawah ikon sumber, mis. "1 foto"
  resultLabel: string,   // label di bawah ikon hasil, mis. "hasil akhir"
  transformAt: number,   // frame lokal mulai transform (default kalau kosong: 20)
  note: string?          // 1 baris catatan kecil opsional di bawah, tampil setelah transform
}

Untuk konteks rasa saja (JANGAN taruh teks ini sbg string literal di kode -- harus lewat
params di atas): video ini bicara soal hasil iklan AI yang ternyata cuma berawal dari 1 foto
produk biasa.""",
    },
    {
        "id": "detail-callout",
        "held_out": False,
        "frame_range": "0-203 (narasi: 'Perhatikan saja pergerakan kamera serta pencahayaannya.')",
        "user_prompt": """Buat file template baru bernama DetailCallout (export const DetailCallout).

Konsep: 1 bidang/frame visual sentral (gambar ilustratif sederhana, SVG geometris -- misal
persegi dgn sedikit gradient arah/vignette, BUKAN foto asli, BUKAN gradasi ungu-biru generik),
dengan beberapa TITIK CALLOUT yg muncul satu-per-satu (garis penunjuk pendek + label kecil)
menunjuk ke bagian berbeda dari bidang itu, masing-masing menyorot 1 "detail" yg disebut narasi.

params:
{
  title: string?,
  callouts: [ { label: string, x: number, y: number, at?: number } ],
     // x,y = posisi titik yg ditunjuk, FRAKSI 0..1 relatif Stage (bukan px absolut)
     // at = frame lokal callout ini muncul (default kalau kosong: urut makin besar per index)
  footnote: string?
}

Maksimal 2 callout aktif/menonjol BERSAMAAN sesuai house-style (callout lama boleh meredup
saat yg baru menonjol, bukan hilang total). Konteks rasa saja (JANGAN hardcode): narasi minta
penonton perhatikan "pergerakan kamera" dan "pencahayaan" pada sebuah hasil video.""",
    },
    {
        "id": "rhetorical-qa",
        "held_out": True,
        "frame_range": "370-562 (narasi: 'Seseorang mungkin bertanya-tanya mengapa... Tentu saja mereka bisa melakukannya.')",
        "user_prompt": """Buat file template baru bernama RhetoricalQA (export const RhetoricalQA).

Konsep: 1 baris PERTANYAAN retoris muncul dulu (gaya miring/italic, agak meredup), lalu setelah
jeda, 1 baris JAWABAN singkat & tegas muncul di bawahnya dgn penekanan visual lebih kuat
(lebih besar/lebih terang/warna highlight) -- kesan "pertanyaan ragu -> jawaban percaya diri".

params:
{
  question: string,
  answer: string,
  answerAt: number?   // frame lokal jawaban muncul (default kalau kosong: 24)
}

Konteks rasa saja (JANGAN hardcode): "mengapa pelaku usaha tidak membuat iklan sendiri? tentu
saja mereka bisa."}""",
    },
]

def call_model(system_prompt, user_prompt, seed=0, num_ctx=16384, temperature=0.2, timeout=400):
    t0 = time.time()
    options = {"num_ctx": num_ctx, "temperature": temperature, "seed": seed}
    r = requests.post(TUNNEL_URL, json={
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "options": options,
    }, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    dur = round(time.time() - t0, 2)
    return data, dur


def structural_checks(code, expected_export):
    issues = []
    if f"export const {expected_export}" not in code:
        issues.append(f"named export '{expected_export}' tidak ditemukan")
    if "useCurrentFrame" not in code:
        issues.append("tak memanggil useCurrentFrame() sama sekali")
    if re.search(r"\bsetTimeout\s*\(", code):
        issues.append("pakai setTimeout (dilarang, non-deterministik)")
    if re.search(r"Math\.random\s*\(", code):
        issues.append("pakai Math.random() (dilarang tanpa seed)")
    if re.search(r"<Audio[\s/>]", code) or "staticFile(" in code:
        issues.append("pakai <Audio>/staticFile (dilarang di scene silent)")
    if re.search(r"@keyframes|\btransition\s*:|\banimation\s*:", code):
        issues.append("pakai CSS animation/@keyframes/transition (dilarang)")
    imp = re.findall(r'import\s+.*?from\s+[\'"]([^\'"]+)[\'"]', code)
    bad_imports = [m for m in imp if m not in ("remotion", "react") and not m.startswith(".")]
    if bad_imports:
        issues.append(f"import package luar: {bad_imports}")
    if "Stage" not in code:
        issues.append("tak memakai <Stage> wadah resmi")
    if "sansFont" not in code:
        issues.append("tak pakai sansFont (font rumah) -- diduga fontFamily generik")
    # hex literal di luar pola fallback deklarasi "const x = palette.y || \"#HEX\""
    hex_lines = [ln for ln in code.splitlines() if re.search(r"#[0-9A-Fa-f]{3,8}\b", ln)]
    stray_hex = [ln for ln in hex_lines if not re.search(r'palette\.\w+\s*\|\|\s*"#[0-9A-Fa-f]', ln)]
    if stray_hex:
        issues.append(f"hex literal di luar fallback palette: {stray_hex[:3]}")
    # field palette yg dikarang (bukan bg/text/ok/bad/highlight)
    palette_fields = set(re.findall(r"palette\.(\w+)", code))
    bad_fields = palette_fields - {"bg", "text", "ok", "bad", "highlight"}
    if bad_fields:
        issues.append(f"field palette dikarang (tak ada di SCENESPEC.md): {sorted(bad_fields)}")
    # px literal tetap
    px_literals = re.findall(r'"\d+px"', code)
    if px_literals:
        issues.append(f"px literal tetap (bukan fraksi width/height): {px_literals[:5]}")
    # duplikat key 'transform:' dlm 1 object style literal
    for m in re.finditer(r"style=\{\{([\s\S]*?)\}\}", code):
        if len(re.findall(r"\btransform\s*:", m.group(1))) > 1:
            issues.append("duplikat key 'transform:' dlm 1 object style (yg kedua menimpa diam2)")
            break
    # brace/paren balance -- proxy murah utk deteksi output terpotong
    for a, b, name in [("{", "}", "kurung kurawal"), ("(", ")", "kurung biasa")]:
        if code.count(a) != code.count(b):
            issues.append(f"{name} tak seimbang ({code.count(a)} vs {code.count(b)}) -- diduga output terpotong")
    if not code.rstrip().endswith("};") and not code.rstrip().endswith("}"):
        issues.append("file tak diakhiri '}'/'};'-- diduga terpotong")
    return issues


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--include-held-out", action="store_true")
    args = ap.parse_args()
    tasks = TASKS if args.include_held_out else [t for t in TASKS if not t["held_out"]]

    results = []
    for i, task in enumerate(tasks):
        print(f"--- [{i+1}/{len(TASKS)}] {task['id']} (held_out={task['held_out']}) ---", file=sys.stderr)
        with open(f"{EVAL_DIR}/prompts/{task['id']}.txt", "w") as f:
            f.write(task["user_prompt"])
        try:
            data, dur = call_model(SYSTEM_PROMPT, task["user_prompt"], seed=0)
        except Exception as e:
            print(f"GAGAL call model: {e}", file=sys.stderr)
            results.append({"id": task["id"], "error": str(e)})
            continue

        msg = data.get("message", {}).get("content", "")
        raw = strip_fences(msg)
        fixed, linter_fired = fix_missing_remotion_imports(raw)
        export_name = "".join(w.capitalize() for w in task["id"].split("-"))
        issues_raw = structural_checks(raw, export_name)
        issues_fixed = structural_checks(fixed, export_name)

        with open(f"{EVAL_DIR}/raw/{task['id']}.jsx", "w") as f:
            f.write(raw + "\n")
        with open(f"{EVAL_DIR}/fixed/{task['id']}.jsx", "w") as f:
            f.write(fixed + "\n")

        record = {
            "id": task["id"],
            "held_out": task["held_out"],
            "frame_range": task["frame_range"],
            "dur_detik": dur,
            "prompt_eval_count": data.get("prompt_eval_count"),
            "eval_count": data.get("eval_count"),
            "eval_duration_ns": data.get("eval_duration"),
            "done": data.get("done"),
            "done_reason": data.get("done_reason"),
            "linter_fired": linter_fired,
            "issues_raw": issues_raw,
            "issues_fixed": issues_fixed,
            "raw_chars": len(raw),
        }
        results.append(record)
        print(json.dumps(record, ensure_ascii=False, indent=2), file=sys.stderr)

    mode = "results_full.jsonl" if args.include_held_out else "results.jsonl"
    with open(f"{EVAL_DIR}/{mode}", "w") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"\nSelesai. {len(results)} hasil ditulis ke {EVAL_DIR}/{mode}", file=sys.stderr)


if __name__ == "__main__":
    main()
