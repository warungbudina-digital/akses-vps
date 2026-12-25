#!/usr/bin/env python3
"""Bundle 1 folder project Remotion utk diserahkan ke AI lain (akun berbeda)
yg akan merevisi/merekonstruksi scene yg belum ditemplate, lalu dikembalikan
siap dirender via input_remotion.html.

Reusable utk job mana pun hasil viral_analyzer (.50) -- bukan khusus job-3.
Kalau scenespec/panduan storyboard belum ada utk job itu, bagian itu
dilewati (bukan error) & BRIEFING.md otomatis bilang "bangun dari nol".

Usage: python3 package_remotion_handoff.py <job-id> [--panduan PATH]
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import sfx_fetch  # (v4) klien Freesound + cache lokal -- lihat plan "v4"
import sfx_rules  # (v4) turunan kategori SFX dari scenespec -- lihat plan "v4"

REMOTION_REPO = Path.home() / "akses-vps/backup/remotion-gha-test"
REPRO_BASE = Path.home() / "akses-vps/viral-pipeline/reproductions"
OUT_BASE = Path.home() / "handoff"

HOUSE_STYLE_MD = """# House style -- motion-design rules (sumber: Drive "Bluprint Studio / Claude Motion", Blueprint Studio V2.html, digali 2026-11-30)

Rule ini dari tool prompt-generator terpisah, TAPI bahasanya cocok persis dgn
nada `panduan-animasi-*.md` -- kemungkinan besar inilah rulebook yg membentuk
gaya storyboard job ini. Pakai sbg acuan baku saat menulis/merevisi template
scene, BUKAN cuma referensi lepas.

## Gerak
- Elemen masuk: ease-out 0,3-0,6 detik, sedikit bounce di akhir bila cocok.
- Elemen dalam 1 beat/scene muncul BERGANTIAN (selisih 0,1-0,2 detik), bukan serentak.
- Objek fokus WAJIB ada gerak idle (napas/goyang kecil/melayang) -- nol elemen diam >0,15 detik sepanjang durasi scene-nya tampil.
- ~0,3 detik jeda diam sebelum beat/scene berganti.
- Transisi antar-beat harus bermotivasi (objek keluar, kamera bergeser, morph), bukan potong mentah.
- 2 detik pertama tiap scene harus langsung ada gerak + 1 titik fokus.
- Variasikan tempo antar beat, jangan 1 efek yg sama dipakai di semua elemen.
- Aksi besar: antisipasi (gerak kecil ke arah berlawanan) -> gerak utama dgn pantulan -> mengendap.
- Gerak sekunder kalau relevan (kain, debu, partikel kecil).

## Shot & cahaya (level storyboard keseluruhan, bukan per-komponen)
- Variasikan ukuran bidikan antar beat (dekat/lebar/dua-objek/insert/reaksi).
- Cahaya sbg penanda alur: netral=biasa, hangat-keemasan=drama/penurunan, biru=penjelasan.
- Lompatan waktu/tempat = kilat putih singkat (~6 frame @30fps).

## Layout (WAJIB)
- Zona tetap: objek di tengah-atas, label tepat di bawah objek, subtitle di bawah dgn tinggi ~18% kanvas.
- Margin aman minimal 6% tiap sisi.
- Maksimal 2 objek tampil bersamaan (objek berikutnya masuk setelah yg lama keluar, ATAU slot terpisah jarak horizontal >=8%). Rule ini utk objek NARATIF (tokoh/benda) -- grid/data-viz (kalender, grid progres) adalah kategori visual berbeda, boleh lebih banyak.
- Label menempel objeknya (1 wadah, bergerak bersama), maksimal 2 kata, lebar <= lebar slot objek.
- Subtitle maksimal 2 baris, auto-wrap, TIDAK boleh terpotong atau menimpa objek.
- Ukuran font subtitle minimal 4% tinggi kanvas.
- SEBELUM nulis kode: buat tabel koordinat (x,y,w,h) per scene & per momen transisi, pastikan nol tumpang-tindih, baru tulis file.

## Anti-slop visual (WAJIB dihindari)
- Gradasi ungu-biru generik.
- Card rounded seragam dgn bayangan abu-abu generik (gaya dashboard AI generik).
- Emoji sbg ilustrasi.
- Fade-in polos di SEMUA elemen (gabungkan dgn scale/translate, jangan opacity doang).
- 1 elemen fokus per scene, gerakan yg menjelaskan sesuatu (bukan dekorasi).
"""

BRIEFING_HEADER = """# BRIEFING -- proyek Remotion ExplainerFromSpec (handoff ke sesi/akun AI lain)

Dokumen ini ditulis oleh Claude Code (sesi lain, akses penuh ke repo+data asli)
utk Claude (atau AI lain) di akun TERPISAH yg menerima folder ini TANPA
riwayat percakapan apa pun. Semua konteks yg kamu perlukan ada di sini DAN di
file-file folder ini -- jangan menebak/mengasumsikan hal yg tak tertulis.

## 1. Apa proyek ini
Composition Remotion **`ExplainerFromSpec`** (file `remotion-project/src/explainer/ExplainerVideo.jsx`)
merender video explainer bergaya motion-graphic dari 2 sumber data pada
frame-space yg SAMA:
- **`<job>.remotion-props.json`** / varian caption-nya -- SELALU dibaca utuh
  apa adanya lewat `captions[]` (timing+teks final, JANGAN diubah -- lihat §4).
- **`<job>.scenespec.json`** -- arahan visual: `{version, palette, characters[], scenes[], chapters[]}`.
  `scenes[]` **WAJIB menutup PERSIS 0..total_frames, nol gap/overlap** --
  server render MEMVALIDASI KETAT ini (sejak 19/12, insiden job-26: scenespec
  yg scene-nya cuma menutup sebagian lolos tanpa ditolak, baru ketahuan
  SETELAH render selesai+dipush). Urutkan scene by `from_frame`: scene
  berikutnya harus mulai PERSIS di `from_frame + duration_frames` scene
  sebelumnya, dan scene TERAKHIR harus berakhir PERSIS di `total_frames`.
  JANGAN sisakan rentang kosong di array. Cara paling aman: perpanjang
  `duration_frames` scene SEBELUM/SESUDAH rentang kosong itu sampai menyentuh
  batas scene tetangganya (tanpa mengubah `from_frame`/`template`/`params`
  scene mana pun) -- ini cara yg dipakai+terbukti kerja di job-31.

`ExplainerFromSpec` adalah SIBLING dari composition `ReproFromIR` (video lama,
latar hijau polos utk chroma-key) -- **JANGAN sentuh/ubah apa pun yg terkait
`ReproFromIR`/`ReproVideo.jsx` selain yg sudah ada (export `CaptionLine`/`sansFont`)**,
itu use-case lain yg masih dipakai.

## 2. Pustaka template -- cara kerja & cara nambah
Tiap scene di `scenespec.json` menunjuk 1 `template` (nama string) + `params`
(object bebas sesuai template itu). Daftar template yg ADA sekarang (baca
langsung di `TEMPLATES` registry, `ExplainerVideo.jsx`):
{template_list}

Detail skema tiap template + cara menambah template BARU ada di
`remotion-project/src/explainer/SCENESPEC.md` -- BACA FILE ITU sebelum menulis
kode. Template baru = 1 file baru di `src/explainer/templates/` (parameterized
murni, NOL teks/warna hardcoded) + 1 baris baru di `TEMPLATES` -- tanpa ubah
template lain.

## 3. Status terverifikasi (bukan asumsi -- sudah dirender+dicek frame nyata)
Commit `{repo_head}` di repo `remotion-gha-test` (branch `main`) = kode yg
disertakan di `remotion-project/` folder ini, PERSIS. 4 template di atas +
chapter bar sudah: dirender penuh via GitHub Actions, hasil ditarik ulang dari
perangkat tujuan + `ffprobe` + ekstrak frame nyata, dicek visual manual (font
konsisten, karakter nyata bukan placeholder, chapter bar pindah sorot tepat
waktu). Caption timing/teks TIDAK PERNAH diubah oleh kerja visual ini.

## 4. Yang TIDAK BOLEH diubah (kontrak keras)
- ID composition `ExplainerFromSpec`, nama/shape `inputProps` (`width,height,
  fps,total_frames,captions[],scenespec`).
- `from_frame`/`duration_frames` di caption manapun -- itu timing terkunci dari
  analisis asli, bukan boleh dihitung ulang/ditebak.
- Field WAJIB `_validate_scenespec` di `remotion_api.py` (tak disertakan di
  folder ini, cukup tau): tiap elemen `scenes[]` wajib ada `from_frame`,
  `duration_frames`, `template`, `params`. Field BARU yg kamu tambah ke
  scenespec HARUS opsional (ada default), jangan bikin field lama jadi wajib.
- CLI `render-repro.mjs` dan input workflow GHA (`render-repro.yml`) -- jangan
  diubah kecuali diminta eksplisit.
- Bahasa kode: **JSX biasa (bukan TypeScript/.tsx)** -- seluruh repo ini JS,
  konsisten dgn 4 template yg sudah ada. Jangan konversi ke TS.
- Animasi HANYA dari `useCurrentFrame`/`interpolate`/`spring` (reuse dari
  `remotion` package) -- NOL CSS animation/`setTimeout`/`Math.random` tanpa
  seed (harus deterministik, dirender frame-demi-frame headless).
- **JANGAN tambah `<Audio>`/`staticFile` audio DI KODE REMOTION** kecuali
  file-nya benar-benar ada di `public/` folder ini -- render GHA akan CRASH
  kalau referensi file yg tak ada. Remotion/render TETAP sengaja senyap
  (deterministik, nol file media eksternal dirender). **Video akhir TETAP
  bisa ada SFX** -- itu ditempel di tahap LAIN (pipeline hub, ffmpeg,
  SETELAH render selesai), bukan dari kode yang kamu tulis di sini. Kalau ZIP
  ini punya folder `sfx/` + bagian "## 10." di bawah, kamu BOLEH (opsional)
  terlibat memilih file SFX spesifik -- kalau tidak ada, berarti belum ada
  kandidat tersedia utk job ini, bukan berarti SFX dasar tak jalan.
- Warna/teks SELALU dari `scenespec.palette`/`characters[]`/`params` yg
  dikirim lewat data -- NOL hardcode "Raka"/"Sari"/warna spesifik di kode
  template (prinsip reusability inti proyek ini).

## 5. 2 celah nyata yg SUDAH ditemukan (audit 2026-11-30, kerjakan sambil revisi)
1. **Idle motion hilang di 3 template** (`CounterReveal`, `ChecklistIcons`,
   `GridCells`, + fallback-lingkaran-polos di `CompareSplit`): elemen fokus
   diam total setelah animasi masuk selesai, padahal rule house-style §gerak
   bilang nol elemen diam >0,15 detik. Contoh yg SUDAH benar: `CharacterFigure.jsx`
   punya `bob = Math.sin(frame/15)*height*0.006` -- pola ini tinggal
   diterapkan ke elemen fokus template lain (angka besar, baris checklist,
   sel grid yg sudah terisi).
2. **`CaptionLine` (`ReproVideo.jsx`) tak punya pengaman caption panjang**:
   nol cap jumlah baris/shrink-font otomatis, cuma `maxWidth` CSS wrap biasa.
   Caption yg sangat panjang berisiko wrap 3+ baris & naik tumpang-tindih ke
   zona scene di atasnya (rule house-style: subtitle maks 2 baris).

## 6. Keterbatasan akun kamu (penting, supaya tak buang waktu)
Akun Claude.ai gratis biasanya TIDAK punya akses jaringan keluar/instalasi
paket aktif (pernah dikonfirmasi di sesi lain thd proyek ini) -- artinya kamu
**TIDAK BISA menjalankan `npm install`/render Remotion sungguhan** dari sini.
Itu NORMAL dan DIHARAPKAN -- tugasmu adalah menulis/merevisi KODE+DATA
(`scenespec.json`, file template baru), bukan merender. Verifikasi kamu
cukup: valid JSON, konsisten dgn kontrak §4, konsisten dgn house-style, dan
(kalau bisa) jalankan `node --check` pada file `.mjs` biasa (bukan `.jsx`,
JSX butuh transform jadi tak bisa divalidasi cara ini). Render sungguhan akan
dilakukan di sisi lain (GitHub Actions) setelah hasilmu diterima kembali.

## 7. Format output yg diharapkan (WAJIB, supaya bisa langsung dipakai lagi)
Kembalikan sbg file sungguhan (bukan ditempel di chat -- kemas ZIP kalau bisa):
- **Seluruh folder `remotion-project/src/explainer/`** (semua file template +
  `ExplainerVideo.jsx` + `SCENESPEC.md`), utuh dgn perubahanmu -- bukan diff
  parsial, supaya tak ada file lama yg kelupaan ikut.
- **`job-data/<job>.scenespec.json`** yg sudah diupdate (scene baru + yg lama
  tetap ada, kecuali memang diminta diubah).
- Ringkasan singkat: scene mana yg kamu petakan ke template REUSE vs template
  BARU, dan alasan singkatnya.

---
"""

BRIEFING_JOB_SECTION = """
## 8. Data job ini -- `job-{job_id}`

{job_facts}

### Yang DIMINTA utk job ini
{ask_text}
"""

BRIEFING_BROLL_SECTION = """
## 9. Catatan tambahan -- b-roll SUDAH disiapkan (job-data/job-{job_id}.broll.json)

`job-data/job-{job_id}.broll.json` berisi array `broll` yg SIAP di-paste langsung
jadi nilai `scenespec.json["broll"]` (lihat SCENESPEC.md bagian B-roll) --
sudah di-resolve ke URL CDN publik hidup (Pexels/Pixabay, HTTPS, sudah dicek
resolusi/ukuran file) DAN frame-nya SUDAH disinkronkan ke frame-space
`remotion-props.json` INI (hasil ASR nyata thd audio narasi TTS final, bukan
estimasi/linear-scale dari video sumber lama). JANGAN hitung ulang query/URL
footage-nya -- itu sudah dipilih relevan secara topik thd isi narasi tiap
rentang waktu. Field `query_review` di file itu (kalau ada) cuma metadata
internal, boleh diabaikan/dibuang saat paste ke scenespec.json.

Tiap entri `broll` sudah berisi `from_frame`/`duration_frames` yg pas
berdampingan menutup 0..total_frames (nol gap/overlap) -- scenespec kamu
BOLEH menimpa rentang mana pun dengan scene bertemplate (template scene akan
tampil DI ATAS b-roll itu, lihat BrollLayer.jsx utk urutan layer), tapi kalau
suatu rentang tak kamu beri scene, b-roll inilah yang akan tampil sbg latar
(bukan caption-only polos).
"""

BRIEFING_SFX_SECTION = """
## 10. Sound effect (file nyata disediakan, OPSIONAL utk kamu pakai)

Folder `sfx/` berisi kandidat SFX NYATA dari Freesound (lisensi CC0/Attribution
saja, lihat `sfx/MANIFEST.md` utk daftar+durasi+kreditnya) yang relevan utk
scene yang sudah dipetakan di scenespec job ini. SFX dasar (whoosh di batas
scene/bab, tick+ding di counter-reveal, dst) **SUDAH otomatis ditempel ke
video akhir TANPA kamu perlu lakukan apa pun** -- bagian ini murni OPSIONAL,
cuma kalau kamu mau pilih file SPESIFIK utk momen tertentu.

Kalau mau: tulis **`job-data/job-{job_id}.sfx_cues.json`** -- array
`[{{"scene_index": N, "freesound_id": "<id dari MANIFEST.md>", "category": "..."}}]`
menunjuk scene (indeks 0-based di `scenes[]` scenespec) ke 1 file spesifik.
**DILARANG membuat/merekam/mengunggah file audio sendiri** -- hanya memilih
dari yang disediakan di `sfx/`. Kalau kategori yang kamu perlukan tak ada di
`sfx/`, sebutkan di ringkasanmu (jangan buat file sendiri sbg gantinya).
"""

BRIEFING_SHORT_SECTION = """
## 11. Short <90 detik (job-data/job-{job_id}-short.*) -- komposisi TERPISAH, WAJIB vertikal 9:16

**Catatan render:** video utama dan short ini akan DIPICU RENDER TERPISAH lewat
input_remotion.html, 2x total -- 1x dgn job id `{job_id}` (props+scenespec video
utama §1-9), 1x LAGI dgn job id `{job_id}-short` (props+scenespec short ini).
BUKAN 1x render gabungan. Makanya scene-spec short ini WAJIB berdiri sendiri
sepenuhnya (durasi/caption/frame tercakup penuh) -- tak ada fallback ke video
utama saat render short dipicu.

Selain video utama di atas, job ini PUNYA versi "short": potongan <90 detik
dari bagian paling menarik video sumber, utk YouTube Shorts/FB Reels. Ini
`ExplainerFromSpec` yang SAMA (template/registry §2 identik), TAPI INSTANCE
TERPISAH dengan data sendiri -- JANGAN campur dengan scene-spec video utama:
- **`job-data/job-{job_id}-short.remotion-props.json.RAW-STRUCTURAL-ONLY`** --
  `width=1080 height=1920` (VERTIKAL, bukan landscape seperti video utama di
  atas). `total_frames` SUDAH termasuk beberapa detik "hold" di akhir untuk
  caption CTA penutup ("Untuk video lengkapnya, kunjungi channel ini") yang
  ADA di `captions[]` tapi frame terakhirnya TIDAK otomatis ditutup scene
  manapun -- kamu **WAJIB** beri scene (boleh reuse template apa pun yang
  masuk akal, misalnya scene penutup sederhana) yang menutup rentang frame
  itu, supaya CTA tidak tampil di atas layar kosong/caption-only polos.
- Scene-spec: {short_scenespec_status}
- **Disarankan KERAS** reuse `palette`/`characters[]` dari `job-data/job-{job_id}.scenespec.json`
  video utama (§8) kalau sudah ada -- short ini potongan dari video yang
  SAMA, konsistensi visual penting, bukan video berdiri sendiri.
- **`broll` TIDAK ikut ter-reuse.** `job-data/job-{job_id}.broll.json` (lihat §9,
  kalau ada) itu PUNYA video utama -- `from_frame`/`duration_frames`-nya dihitung
  thd `total_frames` video utama, BUKAN thd `total_frames` short ini (jauh lebih
  kecil). JANGAN disalin mentah ke scenespec short: endpoint render akan MENOLAK
  ("broll[i] rentang frame melampaui total_frames"). Short ini TAK PUNYA file
  broll sendiri -- kalau mau tetap pakai foto/video yang sama sbg latar, kamu
  HARUS tulis ulang `from_frame`/`duration_frames`-nya supaya pas di dalam
  0..total_frames short. Kalau tak yakin, paling aman BUANG field `"broll"`
  sepenuhnya dari scenespec short ini (field itu OPSIONAL, lihat §1).

### Yang DIMINTA untuk short job ini
{short_ask_text}
"""


def sh(cmd, **kw):
    return subprocess.run(cmd, check=True, text=True, capture_output=True, **kw)


def extract_templates(explainer_video_path):
    text = explainer_video_path.read_text()
    m = re.search(r"TEMPLATES\s*=\s*\{([^}]*)\}", text)
    if not m:
        return "(tak terbaca otomatis -- cek TEMPLATES di ExplainerVideo.jsx langsung)"
    entries = re.findall(r'"([a-z0-9-]+)"\s*:\s*(\w+)', m.group(1))
    lines = []
    for key, comp in entries:
        lines.append(f'- `"{key}"` -> `{comp}` (`templates/{comp}.jsx`)')
    return "\n".join(lines) if lines else "(kosong)"


def copy_if_exists(src, dst):
    if src.exists():
        shutil.copy2(src, dst)
        return True
    return False


def _narration_duration_sec(mp3_path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", str(mp3_path)],
                            capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip())
    except (subprocess.SubprocessError, ValueError, TypeError, OSError):
        return None


def _timing_mismatch(label, props_path, mp3_path):
    """✅2026-12-23 (insiden job-35 main + job-36-short + "ZIP pertama" --
    permintaan user "tahan/beri label DRAFT pada ZIP pertama itu sampai
    realign selesai"): di pipeline ini trigger_auto_tts() SELALU dipicu
    otomatis utk SETIAP job begitu analisa selesai (bukan opsional) -- jadi
    "narasi belum ada" bukan keadaan permanen, itu keadaan SEMENTARA sebelum
    TTS sempat jalan. ZIP yg dibangun orchestrator.py SEBELUM TTS/realign
    sempat jalan (kasus "ZIP pertama" tiap job baru) HARUS DRAFT jg, bukan
    cuma kasus mismatch -- else persis gejala yg dikeluhkan user: ZIP pertama
    lolos ditandai final, lalu jadi basi diam2 begitu narasi belakangan
    ditambahkan tapi tak sempat ter-realign. Job yg MEMANG tak akan pernah
    dapat narasi pakai --tanpa-narasi (lihat main()) utk skip gerbang ini.
    TOLERANSI SAMA PERSIS (0,5dtk) dgn guard 409 di remotion_api.py /render,
    supaya "final" di sini = pasti juga lolos submit render."""
    if not props_path.is_file():
        return f"{label}: {props_path.name} tak ketemu, tak bisa cek timing"
    if not mp3_path.is_file():
        return f"{label}: narasi TTS belum ada ({mp3_path.name}), timing masih sementara"
    adur = _narration_duration_sec(mp3_path)
    if adur is None:
        return f"{label}: gagal baca durasi {mp3_path.name} via ffprobe"
    try:
        props = json.loads(props_path.read_text())
    except Exception:
        return f"{label}: {props_path.name} tak bisa diparse"
    fps = props.get("fps") or 30
    total_frames = props.get("total_frames") or props.get("totalFrames")
    if not total_frames:
        return f"{label}: total_frames tak ketemu di props, tak bisa cek timing"
    expected_sec = total_frames / fps
    diff = abs(expected_sec - adur)
    if diff > 0.5:
        return (f"{label}: props bertempo {expected_sec:.1f}dtk, narasi {mp3_path.name} "
                f"durasinya {adur:.1f}dtk (selisih {diff:.1f}dtk >0,5dtk)")
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("job_id")
    ap.add_argument("--panduan", help="path panduan-animasi-*.md kalau tak otomatis ketemu")
    ap.add_argument("--tanpa-narasi", action="store_true",
                     help="job ini MEMANG tak akan pernah dapat narasi TTS -- skip cek kecocokan "
                          "timing narasi sepenuhnya, ZIP selalu final (bukan DRAFT)")
    ap.add_argument("--dest", help="folder tujuan file ZIP (default ~/handoff/) -- "
                     "dipakai orchestrator.py utk taruh ZIP LANGSUNG di reproductions/job-<id>/ "
                     "supaya ikut ter-push ke raw-template oleh push_reproduction_template()")
    args = ap.parse_args()
    job = args.job_id
    # ✅2026-12-21: sama persis fix remotion_api.py/tts_api.py/narration_realign.py
    # -- job_id "<id>-short" (dipanggil narration_realign.py sendiri stlh narasi
    # short selesai, lihat HANDOFF_SCRIPT di situ) TAK dapat folder repro
    # terpisah; file-nya (job-<id>-short.*) ada DI DALAM folder job utama.
    repro_base_id = job[:-len("-short")] if job.endswith("-short") else job
    # ✅2026-12-23 (insiden job-31/job-35, audit sebelum handoff ke Claude lain):
    # dulu variabel `job` dibiarkan "<id>-short" apa adanya saat dipanggil begitu
    # (narration_realign.py step 4b) -- ZIP yg dihasilkan jadi berdiri sendiri,
    # job id = "<id>-short", lewat jalur §8 GENERIK (bukan BRIEFING_SHORT_SECTION/
    # §11), jadi KEHILANGAN instruksi "WAJIB vertikal 9:16" + "scene penutup hold
    # CTA" + "reuse palette/characters[] dari scenespec utama" -- 3 hal yg cuma
    # ada di §11. Akibatnya job sama berakhir dgn 2 ZIP terpisah (main + short)
    # alih-alih 1 ZIP gabungan spt job yg has_short-nya kebetulan ketahuan di
    # invocation PERTAMA. Fix: SELALU normalisasi ke base id di sini -- apa pun
    # argumen CLI-nya ("31" atau "31-short"), hasilnya SELALU 1 ZIP gabungan
    # job-<base>-remotion-handoff-*.zip dgn §11 (kalau short ada), nol variasi
    # tergantung urutan/timing narasi mana yg lebih dulu selesai.
    job = repro_base_id
    repro_dir = REPRO_BASE / f"job-{repro_base_id}"
    if not repro_dir.is_dir():
        sys.exit(f"ERROR: folder job tak ketemu: {repro_dir}")

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    # Scratch SELALU terpisah dari tujuan akhir ZIP -- dest (reproductions/job-<id>/
    # saat dipanggil orchestrator) tak boleh kemasukan folder mentah uncompressed,
    # cuma file .zip jadi.
    work = Path(tempfile.mkdtemp(prefix=f"remotion-handoff-job{job}-"))
    (work / "remotion-project").mkdir(parents=True)
    (work / "job-data").mkdir()
    (work / "analysis").mkdir()

    # 1. repo via git archive -- persis isi commit HEAD, nol file untracked/ignored ikut
    head = sh(["git", "-C", str(REMOTION_REPO), "rev-parse", "--short", "HEAD"]).stdout.strip()
    archive = work / "repo.tar"
    sh(["git", "-C", str(REMOTION_REPO), "archive", "HEAD", "-o", str(archive)])
    sh(["tar", "-xf", str(archive), "-C", str(work / "remotion-project")])
    archive.unlink()

    # 2. job-data: props canonical + raw + scenespec (kalau ada)
    canon_candidates = [
        f"job-{job}.remotion-edukasi-pemula.json",
        f"job-{job}.remotion-professional.json",
        f"job-{job}.remotion-edited.json",
    ]
    canon_name = None
    for c in canon_candidates:
        if copy_if_exists(repro_dir / c, work / "job-data" / c):
            canon_name = c
            break
    raw_copied = copy_if_exists(
        repro_dir / f"job-{job}.remotion-props.json",
        work / "job-data" / f"job-{job}.remotion-props.json.RAW-STRUCTURAL-ONLY",
    )
    scenespec_src = repro_dir / f"job-{job}.scenespec.json"
    has_scenespec = copy_if_exists(scenespec_src, work / "job-data" / f"job-{job}.scenespec.json")
    scenespec_obj = None
    if has_scenespec:
        try:
            scenespec_obj = json.loads(scenespec_src.read_text())
        except Exception:
            scenespec_obj = None
    # b-roll sudah di-resolve (lihat broll_resolve.py / narration_realign.py) --
    # kalau ada, sertakan APA ADANYA supaya Claude lain tinggal paste ke
    # scenespec.json["broll"], nol kerja ulang resolve URL/query (lihat
    # BRIEFING_BROLL_SECTION di bawah).
    has_broll = copy_if_exists(
        repro_dir / f"job-{job}.broll.json",
        work / "job-data" / f"job-{job}.broll.json",
    )

    panduan_dst = work / "job-data" / f"panduan-animasi-job-{job}.md"
    has_panduan = False
    if args.panduan:
        has_panduan = copy_if_exists(Path(args.panduan), panduan_dst)
    else:
        for cand in REPRO_BASE.parent.glob(f"**/panduan-animasi-job-{job}.md"):
            has_panduan = copy_if_exists(cand, panduan_dst)
            if has_panduan:
                break

    # 3. analysis/ -- bahan mentah hasil .50
    analysis_files = [
        "Title.md", f"job-{job}.ir.json", f"job-{job}.srt",
        f"job-{job}.segments.json", f"job-{job}.story-script.md", f"job-{job}.cutlist.txt",
    ]
    copied_analysis = [f for f in analysis_files if copy_if_exists(repro_dir / f, work / "analysis" / f)]

    # 3b. job-data+analysis utk SHORT (job-{job}-short.*, lihat ir_to_vn.py
    # pick_short_window()/build_short_ir()) -- mirror PERSIS blok di atas,
    # tapi opsional total: kebanyakan job tak (lagi) punya short (Gemini bisa
    # return None, atau video sumber <=90dtk) -- has_short=False berarti
    # §11 BRIEFING dilewati sepenuhnya, ZIP tetap valid spt sebelum fitur ini.
    short_job = f"{job}-short"
    has_short = (repro_dir / f"job-{short_job}.ir.json").is_file()
    has_scenespec_short = False
    scenespec_short_obj = None
    copied_analysis_short = []
    if has_short:
        copy_if_exists(
            repro_dir / f"job-{short_job}.remotion-props.json",
            work / "job-data" / f"job-{short_job}.remotion-props.json.RAW-STRUCTURAL-ONLY",
        )
        scenespec_short_src = repro_dir / f"job-{short_job}.scenespec.json"
        has_scenespec_short = copy_if_exists(scenespec_short_src, work / "job-data" / f"job-{short_job}.scenespec.json")
        if has_scenespec_short:
            try:
                scenespec_short_obj = json.loads(scenespec_short_src.read_text())
            except Exception:
                scenespec_short_obj = None
        analysis_files_short = [
            f"job-{short_job}.ir.json", f"job-{short_job}.srt", f"job-{short_job}.segments.json",
            f"job-{short_job}.story-script.md", f"job-{short_job}.cutlist.txt",
        ]
        copied_analysis_short = [f for f in analysis_files_short if copy_if_exists(repro_dir / f, work / "analysis" / f)]

    # ✅2026-12-23 (insiden job-35 main + job-36-short + "ZIP pertama", lihat
    # _timing_mismatch()): ZIP ini TAK BOLEH ditandai final selama narasi TTS
    # belum ada ATAU sudah ada tapi props belum/gagal direalign thd durasi
    # narasi sungguhan -- trigger_auto_tts() di orchestrator.py SELALU
    # memicu narasi utk tiap job begitu analisa selesai, jadi "ZIP pertama"
    # (dibangun SEBELUM itu sempat jalan) juga provisional, bukan cuma kasus
    # mismatch. Dulu zip begini lolos ditandai "selesai" (nama normal) walau
    # timing-nya masih/jadi basi, Claude lain bangun scenespec thd frame
    # salah, baru ketahuan di 409 render SETELAH scenespec jadi. --tanpa-narasi
    # override utk job yg MEMANG tak pernah akan dapat narasi (lihat argparse
    # di atas).
    draft_reasons = []
    if not args.tanpa_narasi:
        err = _timing_mismatch("main", repro_dir / f"job-{job}.remotion-props.json",
                                repro_dir / "tts" / f"job-{job}-narration-gemini.mp3")
        if err:
            draft_reasons.append(err)
        if has_short:
            err = _timing_mismatch("short", repro_dir / f"job-{short_job}.remotion-props.json",
                                    repro_dir / "tts" / f"job-{short_job}-narration-gemini.mp3")
            if err:
                draft_reasons.append(err)
    is_draft = bool(draft_reasons)

    # 4. house-style.md
    (work / "house-style.md").write_text(HOUSE_STYLE_MD)

    # 4b. sfx/ -- file SFX NYATA (Freesound) relevan utk job ini, kalau
    # scenespec sudah ada. Best-effort: kegagalan fetch (token kosong/
    # Freesound down) TAK pernah menggagalkan packaging ZIP -- cuma sfx/
    # jadi kosong & BRIEFING.md §10 tak disertakan (lihat §4 kontrak keras,
    # SFX tetap otomatis ditempel di render lewat jalur LAIN/remotion_api.py
    # terlepas dari ZIP ini ada isinya atau tidak).
    sfx_entries_by_cat = {}
    # ✅2026-12-21: union kebutuhan kategori main+short (kalau short-scenespec
    # sudah ada) -- 1 folder sfx/ bersama, kategori tetaplah kategori terlepas
    # komposisi mana yg memakainya.
    needed = set()
    if scenespec_obj:
        needed |= set(sfx_rules.needed_categories(scenespec_obj))
    if scenespec_short_obj:
        needed |= set(sfx_rules.needed_categories(scenespec_short_obj))
    if needed:
        try:
            token = sfx_fetch.load_token()
            sfx_fetch.ensure_cached(needed, token, n=4)  # 4/kategori -- utk AI MEMILIH
            sfx_dir = work / "sfx"
            manifest_lines = [
                "# SFX -- kandidat nyata dari Freesound (CC0/Attribution)", "",
                "Pilih salah satu per scene lewat `job-data/job-<id>.sfx_cues.json` "
                "(opsional, lihat BRIEFING.md §10) -- JANGAN buat/unggah file audio sendiri.", "",
                "| kategori | file | durasi | lisensi | kreator | link |",
                "|---|---|---|---|---|---|",
            ]
            for cat in sorted(needed):
                entries = sfx_fetch.list_cached(cat, n=4)
                if not entries:
                    continue
                cat_dir = sfx_dir / cat
                cat_dir.mkdir(parents=True, exist_ok=True)
                for e in entries:
                    dst = cat_dir / f"{e['id']}.mp3"
                    if copy_if_exists(Path(e["cached_path"]), dst):
                        lic_label = ("CC0 (bebas pakai)" if "zero" in (e.get("license") or "")
                                     else "CC-BY (WAJIB kredit)")
                        manifest_lines.append(
                            f"| {cat} | `{cat}/{e['id']}.mp3` | {e.get('duration', '?')}s | "
                            f"{lic_label} | {e.get('username', '?')} | {e.get('freesound_url', '')} |"
                        )
                        sfx_entries_by_cat.setdefault(cat, []).append(e)
            if sfx_entries_by_cat:
                sfx_dir.mkdir(exist_ok=True)
                (sfx_dir / "MANIFEST.md").write_text("\n".join(manifest_lines) + "\n")
        except Exception as e:
            print(f"WARNING: sfx fetch/bundle gagal (dilewati, ZIP tetap jadi): {e!r}", file=sys.stderr)

    # 5. BRIEFING.md
    template_list = extract_templates(REMOTION_REPO / "src/explainer/ExplainerVideo.jsx")
    briefing = BRIEFING_HEADER.replace("{template_list}", template_list).replace("{repo_head}", head)

    job_facts_lines = [f"- Props caption kanonik: `job-data/{canon_name}`" if canon_name
                        else "- ⚠️ Tak ada varian caption edukasi/professional/edited -- cuma file RAW (lihat bawah)."]
    if raw_copied:
        job_facts_lines.append(
            f"- `job-data/job-{job}.remotion-props.json.RAW-STRUCTURAL-ONLY` = sumber timing ASLI "
            "(fps/width/height/total_frames/phases/cuts) -- JANGAN dipakai utk teks caption kalau ada varian kanonik di atas, "
            "cuma rujukan struktur."
        )
    job_facts_lines.append(
        f"- Scene-spec: {'SUDAH ada, `job-data/job-' + job + '.scenespec.json` -- berisi scene yg sudah dipetakan, LANJUTKAN dari situ (jangan hapus scene lama).' if has_scenespec else 'BELUM ADA -- bangun dari nol, mulai dari `analysis/' + f'job-{job}.story-script.md' + '` + panduan storyboard.'}"
    )
    job_facts_lines.append(
        f"- Panduan storyboard kreatif: {'ADA, `job-data/panduan-animasi-job-' + job + '.md` -- ini sumber kebenaran arahan visual per-beat.' if has_panduan else 'TAK ADA utk job ini -- rancang sendiri pembagian beat/scene dari `analysis/' + f'job-{job}.story-script.md' + '` (atau `.srt`), konsisten dgn house-style.md.'}"
    )
    if copied_analysis:
        job_facts_lines.append(f"- File analisis mentah hasil .50 tersedia di `analysis/`: {', '.join(copied_analysis)}.")
    if has_broll:
        job_facts_lines.append(
            f"- B-roll SUDAH diresolve & frame-nya sinkron thd props ini: `job-data/job-{job}.broll.json` (lihat §9)."
        )
    if sfx_entries_by_cat:
        n_files = sum(len(v) for v in sfx_entries_by_cat.values())
        job_facts_lines.append(
            f"- SFX nyata tersedia: {n_files} file lintas {len(sfx_entries_by_cat)} kategori "
            f"di `sfx/` (lihat §10 + `sfx/MANIFEST.md`) -- opsional, SFX dasar sudah otomatis."
        )

    ask_text = (
        "Petakan beat/scene storyboard yg BELUM punya entry di `scenes[]` (cek frame mana yg masih fallback "
        "caption-only) -- utk tiap beat, putuskan REUSE 1 template yg sudah ada (kalau bentuk visualnya cocok) "
        "atau BANGUN 1 template baru (kalau tak ada yg cocok), ikuti house-style.md + §4-5 briefing ini. "
        "WAJIB: begitu selesai, `scenes[]` harus menutup PERSIS 0..total_frames tanpa gap/overlap -- nol "
        "fallback caption-only tersisa (lihat §1), karena endpoint render MENOLAK scenespec yg masih berlubang. "
        "Sekaligus perbaiki 2 celah di §5 pada template yg kamu sentuh."
        if has_scenespec else
        "Belum ada scene-spec sama sekali utk job ini -- bangun dari nol: baca `analysis/` + panduan (kalau ada), "
        "bagi jadi beat/scene, tulis `job-data/job-" + job + ".scenespec.json` yg `scenes[]`-nya menutup PERSIS "
        "0..total_frames tanpa gap/overlap (lihat §1 -- endpoint render MENOLAK scenespec yg berlubang) + "
        "template React yg diperlukan, ikuti house-style.md + §4 briefing ini."
    )
    briefing += (
        BRIEFING_JOB_SECTION.replace("{job_id}", job)
        .replace("{job_facts}", "\n".join(job_facts_lines))
        .replace("{ask_text}", ask_text)
    )
    if has_broll:
        briefing += BRIEFING_BROLL_SECTION.replace("{job_id}", job)
    if sfx_entries_by_cat:
        briefing += BRIEFING_SFX_SECTION.replace("{job_id}", job)
    if has_short:
        short_scenespec_status = (
            f"SUDAH ada, `job-data/job-{short_job}.scenespec.json` -- LANJUTKAN dari situ "
            "(jangan hapus scene lama)."
            if has_scenespec_short else
            f"BELUM ADA -- bangun dari nol, mulai dari `analysis/job-{short_job}.story-script.md`."
        )
        short_ask_text = (
            "Petakan beat/scene yang BELUM punya entry, TERMASUK scene penutup untuk hold CTA "
            "(lihat di atas). Ikuti house-style.md + §4-5 briefing ini, canvas VERTIKAL (bukan landscape). "
            "WAJIB: `scenes[]` harus menutup PERSIS 0..total_frames tanpa gap/overlap begitu selesai (lihat "
            "§1 -- endpoint render MENOLAK scenespec yg berlubang)."
            if has_scenespec_short else
            f"Bangun scene-spec dari nol untuk short ini: baca `analysis/job-{short_job}.story-script.md`, "
            "bagi jadi beat/scene VERTIKAL, JANGAN lupa scene penutup untuk hold CTA (lihat di atas), tulis "
            f"`job-data/job-{short_job}.scenespec.json` yg `scenes[]`-nya menutup PERSIS 0..total_frames tanpa "
            "gap/overlap (lihat §1 -- endpoint render MENOLAK scenespec yg berlubang)."
        )
        briefing += (
            BRIEFING_SHORT_SECTION.replace("{job_id}", job)
            .replace("{short_scenespec_status}", short_scenespec_status)
            .replace("{short_ask_text}", short_ask_text)
        )
    if is_draft:
        banner = (
            "# ⚠️ DRAFT -- JANGAN mulai scenespec dulu\n\n"
            "Timing props di ZIP ini BELUM final:\n\n"
            + "\n".join(f"- {r}" for r in draft_reasons) + "\n\n"
            "Scene-spec yang dibangun thd frame count SEKARANG akan BERGESER lagi begitu "
            "narasi TTS digenerate/disamakan durasinya (`narration_realign.py` akan menulis "
            "ulang `total_frames`), dan render AKAN DITOLAK (409) kalau tetap dipaksa pakai "
            "timing ini. Tunggu ZIP berikutnya tanpa label DRAFT sebelum mulai kerja.\n\n---\n\n"
        )
        briefing = banner + briefing
    (work / "BRIEFING.md").write_text(briefing)

    # 6. zip -- ke --dest kalau diberi (mis. outdir orchestrator), else ~/handoff/
    dest_dir = Path(args.dest) if args.dest else OUT_BASE
    dest_dir.mkdir(parents=True, exist_ok=True)
    # ✅2026-12-23: "DRAFT-" ikut masuk bagian "*" di glob cleanup di bawah,
    # jadi transisi DRAFT->final (atau sebaliknya, harusnya tak pernah terjadi)
    # otomatis menghapus versi lama -- nol perubahan pola glob diperlukan.
    name_ts = f"DRAFT-{ts}" if is_draft else ts
    zip_path = dest_dir / f"job-{job}-remotion-handoff-{name_ts}.zip"
    arc_root = f"job-{job}-remotion-handoff-{name_ts}"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(work.rglob("*")):
            if p.is_file():
                zf.write(p, f"{arc_root}/{p.relative_to(work)}")
    shutil.rmtree(work)

    # (2026-12-19, permintaan user) hapus ZIP handoff LAMA job ini di dest_dir --
    # tiap rebuild (TTS/narration_realign/dll) bikin ZIP baru tanpa pernah
    # menghapus yg lama, jadi folder menumpuk banyak ZIP basi + bikin org yg
    # menyiapkan upload (manusia atau Claude lain) bingung mana yg final.
    # Pola nama persis job ini saja -- tak menyentuh file/ZIP job lain.
    removed_old = []
    for old in dest_dir.glob(f"job-{job}-remotion-handoff-*.zip"):
        if old != zip_path:
            old.unlink()
            removed_old.append(old.name)
    # ✅2026-12-23: ZIP "-short" berdiri sendiri dari SEBELUM fix normalisasi di
    # atas (job-<base>-short-remotion-handoff-*.zip) -- kini selalu superseded
    # begitu ZIP gabungan job-<base> ini dibangun ulang, hapus juga biar nol
    # org bingung ada 2 ZIP padahal sekarang cuma 1 yg valid.
    for old in dest_dir.glob(f"job-{job}-short-remotion-handoff-*.zip"):
        old.unlink()
        removed_old.append(old.name)

    print(f"{'DRAFT' if is_draft else 'OK'}: {zip_path} ({zip_path.stat().st_size} bytes)")
    if is_draft:
        for r in draft_reasons:
            print(f"  DRAFT reason: {r}")
    if removed_old:
        print(f"ZIP lama dihapus: {', '.join(removed_old)}")
    print(f"repo HEAD: {head}, canon_props={canon_name}, scenespec={has_scenespec}, panduan={has_panduan}, "
          f"analysis_files={len(copied_analysis)}, short={has_short}"
          + (f" (scenespec_short={has_scenespec_short}, analysis_files_short={len(copied_analysis_short)})" if has_short else ""))


if __name__ == "__main__":
    main()
