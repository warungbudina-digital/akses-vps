#!/usr/bin/env python3
"""Uji code-gen qwen2.5-coder:14b-instruct utk job-31 MAIN (1920x1080, 64066
frame @30fps, 1089 caption nyata) -- 2 beat BARU (confirm-gate, variant-
gallery), masing2 dites 2x: V2 (prompt sama persis dgn job-31-short round 2,
sbg baseline) dan V3 (prompt baru, isi 5 perbaikan konkret dari bukti render
nyata job-31-short -- lihat job-31-eval/SUMMARY.md bagian "Verifikasi visual
NYATA"). Isolated dari job-31-eval/ (folder terpisah, nol overwrite hasil lama)."""
import re
import sys
import json
import time
import requests

sys.path.insert(0, "/home/warungbudina/akses-vps/colab-experiments/remotion-coder")
from remotion_coder_client import fix_missing_remotion_imports, strip_fences, TUNNEL_URL, MODEL

ZD = "/tmp/claude-1001/s/649008492196/scratchpad/job31_handoff/job-31-remotion-handoff-20261221T135812Z/remotion-project/src/explainer"
EVAL_DIR = "/home/warungbudina/akses-vps/colab-experiments/remotion-coder/job-31-main-eval"

def read(path):
    with open(path) as f:
        return f.read()

STAGE_JSX = read(f"{ZD}/Stage.jsx")
MOTION_JS = read(f"{ZD}/motion.js")
BIGSTATEMENT_RAW = read(f"{ZD}/templates/BigStatement.jsx")

# Perbaiki 1 bug yg TERBUKTI ikut disalin model (laporan job-31-eval round 2):
# kicker BigStatement.jsx asli override `transform` enterStyle diam2 krn ditulis
# SETELAH `...enterStyle(...)` di object literal yg sama -- gabung jadi 1 string
# di SALINAN contoh ini (file produksi asli TAK disentuh, cuma contoh di prompt).
BIGSTATEMENT_FIXED = BIGSTATEMENT_RAW.replace(
    '''          style={{
            ...enterStyle(frame, 0, fps, 14),
            transform: `translateY(${idleY(frame, height, 9, 0.004)}px)`,
            color: hi,''',
    '''          style={{
            ...enterStyle(frame, 0, fps, 14),
            transform: `${enterStyle(frame, 0, fps, 14).transform} translateY(${idleY(frame, height, 9, 0.004)}px)`,
            color: hi,'''
)
assert BIGSTATEMENT_FIXED != BIGSTATEMENT_RAW, "pola kicker tak ketemu -- cek teks persis"

SYSTEM_PROMPT_V2 = f"""Anda menulis SATU file komponen React baru untuk composition Remotion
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
  mis. `transform: \\`translateY(-50%) rotate(${{deg}}deg)\\``.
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
{BIGSTATEMENT_RAW}
"""

# V3 = V2 + 5 perbaikan KONKRET dari bukti render nyata job-31-short (bukan
# dugaan baca-kode lagi -- ini sudah DIKONFIRMASI gagal di video sungguhan):
V3_EXTRA_RULES = """
PERBAIKAN WAJIB dari bukti render NYATA (ronde uji sebelumnya, job-31-short --
5 poin ini masing2 TERKONFIRMASI jadi bug visual nyata di video, bukan dugaan):
- Elemen anak di DALAM sebuah kontainer/kartu yg py ukuran sendiri (mis. lebar
  `width*0.8`, tinggi `height*0.6`) WAJIB posisinya dihitung PERSEN THD UKURAN
  KONTAINER ITU SENDIRI (mis. `left: ${{x*100}}%` relatif parent), BUKAN
  `x * width`/`y * height` memakai width/height PROPS KOMPONEN (canvas penuh).
  Bug nyata yg pernah terjadi: titik di y=0,6 dihitung jadi `0,6*height`=1152px,
  PAS di luar kartu yg cuma tinggi 1152px -- elemen hilang total ter-clip.
- Elemen yg "kalah fokus"/"sudah lewat" WAJIB tetap opacity > 0 (mis. ~0,6),
  JANGAN turun ke 0 penuh -- 0 penuh = elemen itu HILANG TOTAL dari layar,
  cuma valid kalau memang dimaksudkan utk pindah scene/transisi, BUKAN utk
  "meredup krn ada elemen baru yg lebih disorot".
- JANGAN pakai `<svg viewBox="0 0 N N">` (persegi) utk mengisi kontainer yg
  BUKAN persegi (mis. kartu lebar!=tinggi) -- default `preserveAspectRatio`
  bikin isi svg ter-letterbox (pita kosong di atas/bawah ATAU kiri/kanan).
  Kalau cuma butuh gradient/warna latar, pakai `background: "linear-gradient(...)"`
  CSS biasa di div, BUKAN svg -- svg cuma utk bentuk/path yg genuinely rumit.
- SEBELUM menulis animasi "elemen X muncul lalu...", TENTUKAN DULU: apakah X
  memang harus PERSISTEN (tetap terlihat sampai scene berakhir -- default utk
  klaim/jawaban/hasil utama) atau TRANSIEN (sengaja hilang krn digantikan
  elemen lain)? Default ke PERSISTEN (opacity settle di 1, bukan balik ke 0)
  kecuali diminta eksplisit "lalu hilang"/"pindah ke". Bug nyata yg pernah
  terjadi: `interpolate(frame,[a,b,c],[0,1,0])` dipakai utk elemen yg
  SEHARUSNYA menetap -- hasilnya elemen itu pudar permanen ~85% sisa durasi
  scene, Stage jadi kosong total.
- `interpolate()` Remotion HANYA menerima outputRange berupa ANGKA (lempar
  Error kalau isinya string, termasuk string warna hex) -- utk interpolasi
  WARNA pakai `interpolateColors` (sudah ada di import whitelist), BUKAN
  `interpolate` biasa dgn array warna.
"""

SYSTEM_PROMPT_V3 = SYSTEM_PROMPT_V2.replace(BIGSTATEMENT_RAW, BIGSTATEMENT_FIXED).replace(
    "ATURAN GAYA RUMAH (house-style, WAJIB):",
    V3_EXTRA_RULES + "\nATURAN GAYA RUMAH (house-style, WAJIB):",
)
assert SYSTEM_PROMPT_V3 != SYSTEM_PROMPT_V2

TASKS = [
    {
        "id": "confirm-gate",
        "export_name": "ConfirmGate",
        "frame_range_real": "6947-7312 (babak 9, job-31 MAIN asli)",
        "user_prompt": """Buat file template baru bernama ConfirmGate (export const ConfirmGate).

Konsep: tiruan UI sebuah KOTAK DIALOG KONFIRMASI (bukan foto asli, gambar bentuk
geometris sederhana) berisi 1 pertanyaan + 2 tombol ("lanjut otomatis" / batal),
lalu salah satu tombol ditekan (sorotan+pop), kotak dialog menutup/menghilang,
diganti indikator "sedang diproses" (mis. titik-titik berdenyut bergantian atau
cincin berputar) yg tetap jalan sampai scene berakhir.

params:
{
  question: string,       // isi pertanyaan di kotak dialog
  confirmLabel: string,   // teks tombol yg ditekan (mis. "Setuju")
  confirmAt: number,      // frame lokal tombol ditekan
  processingLabel: string? // teks kecil di bawah indikator proses, opsional
}

Konteks rasa saja (JANGAN hardcode): sistem bertanya apakah proses lanjut
otomatis, pengguna klik setuju, sistem mulai bekerja.""",
    },
    {
        "id": "variant-gallery",
        "export_name": "VariantGallery",
        "frame_range_real": "17513-17951 (babak 19-20, job-31 MAIN asli)",
        "user_prompt": """Buat file template baru bernama VariantGallery (export const VariantGallery).

Konsep: 1 label "spesifikasi/prompt sumber" di atas, lalu beberapa KARTU VARIAN
HASIL muncul satu-per-satu berjajar (masing2 cuma bentuk geometris sederhana +
label teks pendek di bawahnya, BUKAN gambar asli) -- menekankan "1 permintaan
menghasilkan beberapa variasi berbeda", bukan "memilih dari yg sudah ada".
Kartu yg baru muncul disorot sesaat lalu idle bersama kartu lain (BUKAN memudar
hilang -- di akhir, SEMUA kartu yg sudah muncul tetap terlihat berjajar).

params:
{
  sourceLabel: string,          // label spesifikasi/prompt sumber
  variants: [ { label: string, at?: number } ],  // tiap entri = 1 kartu varian
  footnote: string?
}

Maks 2 kartu TAMPIL BERGANTIAN (satu per beberapa frame, bukan semua sekaligus)
spt house-style, tapi SEMUA yg sudah muncul tetap kelihatan sampai akhir scene.
Konteks rasa saja (JANGAN hardcode): 1 desain poster dibuat jadi beberapa versi
untuk ras anjing berbeda (golden retriever, border collie, french bulldog).""",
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
    return r.json(), round(time.time() - t0, 2)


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
        issues.append("tak pakai sansFont (font rumah)")
    # hex literal di luar pola fallback deklarasi "const x = palette.y || \"#HEX\""
    hex_lines = [ln for ln in code.splitlines() if re.search(r"#[0-9A-Fa-f]{3,8}\b", ln)]
    stray_hex = [ln.strip() for ln in hex_lines if not re.search(r'palette\.\w+\s*\|\|\s*"#[0-9A-Fa-f]', ln)]
    if stray_hex:
        issues.append(f"hex literal di luar fallback palette: {stray_hex[:3]}")
    # rgb()/rgba() literal (celah checker lama -- ditutup di sini)
    rgb_lines = [ln.strip() for ln in code.splitlines() if re.search(r"rgba?\(\s*\d", ln)]
    if rgb_lines:
        issues.append(f"rgb()/rgba() literal (warna hardcoded): {rgb_lines[:3]}")
    palette_fields = set(re.findall(r"palette\.(\w+)", code))
    bad_fields = palette_fields - {"bg", "text", "ok", "bad", "highlight"}
    if bad_fields:
        issues.append(f"field palette dikarang (tak ada di SCENESPEC.md): {sorted(bad_fields)}")
    # px literal TETAP, termasuk negatif & di dalam template-string (celah checker lama)
    px_literals = re.findall(r'[\'"`][^\'"`]*?(-?\d+px)[^\'"`]*?[\'"`]', code)
    if px_literals:
        issues.append(f"px literal tetap (bukan fraksi width/height): {px_literals[:5]}")
    for m in re.finditer(r"style=\{\{([\s\S]*?)\}\}", code):
        if len(re.findall(r"\btransform\s*:", m.group(1))) > 1:
            issues.append("duplikat key 'transform:' dlm 1 object style (yg kedua menimpa diam2)")
            break
    # interpolate() dgn outputRange string warna -- bug spesifik yg terbukti crash
    for m in re.finditer(r"interpolate\([^)]*\[([^\]]*)\][^)]*\)", code):
        if re.search(r'["\']#[0-9A-Fa-f]{3,8}', m.group(1)) or "palette." in m.group(1):
            issues.append("interpolate() dgn outputRange warna -- Remotion cuma terima angka, pakai interpolateColors")
            break
    for a, b, name in [("{", "}", "kurung kurawal"), ("(", ")", "kurung biasa")]:
        if code.count(a) != code.count(b):
            issues.append(f"{name} tak seimbang ({code.count(a)} vs {code.count(b)}) -- diduga output terpotong")
    return issues


def main():
    results = []
    for task in TASKS:
        for version, sysprompt in [("V2", SYSTEM_PROMPT_V2), ("V3", SYSTEM_PROMPT_V3)]:
            key = f"{task['id']}-{version}"
            print(f"--- {key} ---", file=sys.stderr)
            with open(f"{EVAL_DIR}/prompts/{key}.txt", "w") as f:
                f.write(task["user_prompt"])
            try:
                data, dur = call_model(sysprompt, task["user_prompt"], seed=0)
            except Exception as e:
                print(f"GAGAL call model: {e}", file=sys.stderr)
                results.append({"id": key, "error": str(e)})
                continue
            msg = data.get("message", {}).get("content", "")
            raw = strip_fences(msg)
            fixed, linter_fired = fix_missing_remotion_imports(raw)
            issues_raw = structural_checks(raw, task["export_name"])
            issues_fixed = structural_checks(fixed, task["export_name"])
            with open(f"{EVAL_DIR}/raw/{key}.jsx", "w") as f:
                f.write(raw + "\n")
            with open(f"{EVAL_DIR}/fixed/{key}.jsx", "w") as f:
                f.write(fixed + "\n")
            record = {
                "id": key, "frame_range_real": task["frame_range_real"],
                "dur_detik": dur, "prompt_eval_count": data.get("prompt_eval_count"),
                "eval_count": data.get("eval_count"), "done_reason": data.get("done_reason"),
                "linter_fired": linter_fired, "issues_raw": issues_raw, "issues_fixed": issues_fixed,
                "raw_chars": len(raw),
            }
            results.append(record)
            print(json.dumps(record, ensure_ascii=False, indent=2), file=sys.stderr)

    with open(f"{EVAL_DIR}/results.jsonl", "w") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"\nSelesai. {len(results)} hasil -> {EVAL_DIR}/results.jsonl", file=sys.stderr)


if __name__ == "__main__":
    main()
