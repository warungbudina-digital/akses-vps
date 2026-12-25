# Uji nyata job-31 MAIN (qwen2.5-coder:14b-instruct, Colab GPU T4)

Lanjutan dari `job-31-eval/` (job-31-**short**, portrait 1080x1920, 736 frame).
Round ini: job-31 **MAIN** (landscape 1920x1080, **64.066 frame @30fps ≈ 35m36s**
nyata -- BUKAN "24:06" yang tertulis di story-script; itu durasi video sumber
ASLI sebelum TTS ulang Bahasa Indonesia, timebase-nya beda, lihat
`job-31.remotion-props.json.RAW-STRUCTURAL-ONLY`). Semua uji di bawah pakai
**POTONGAN pendek nyata** dari video ini (lewat `__frameRange`), **BUKAN**
render 64.066 frame penuh -- itu di luar scope round ini, butuh approval
terpisah.

**Metodologi, 1 sampel per sel (seed=0), seperti round sebelumnya**: tiap
kombinasi beat x versi prompt cuma digenerate SEKALI. Angka "0/4 usable" dsb
di bawah adalah hasil 1 sampel, bukan rata-rata banyak percobaan.

## Bagian 1 -- Code-gen 2 template BARU (confirm-gate, variant-gallery)

2 beat baru dari konten job-31 MAIN asli (frame REAL dari timeline TTS baru,
dicocokkan via teks dari babak 9 & 19-20 story-script, bukan timestamp lama
yg sudah tak match):
- **confirm-gate** (frame real 6947-7312): tiruan dialog konfirmasi "lanjut
  otomatis?" -> klik setuju -> indikator proses.
- **variant-gallery** (frame real 17513-17951): 1 spesifikasi poster ->
  beberapa kartu varian (golden retriever/border collie/french bulldog).

Tiap beat digenerate 2x dgn prompt **V2** (identik prompt round job-31-short
ke-2 -- diverifikasi `diff`, cuma beda 1 baris kosong trailing) dan **V3**
(V2 + 5 aturan baru, ditulis dari bukti render NYATA job-31-short: posisi
relatif thd kontainer bukan canvas penuh, elemen fokus jangan opacity 0 penuh,
svg viewBox persegi jangan dipaksa ke kotak non-persegi, defaultkan elemen
"menetap" bukan "muncul-lalu-hilang", `interpolate()` cuma terima angka).

**Cacat metodologi sendiri yg perlu diungkap**: contoh kode di prompt V3
(bagian aturan baru) salah eskape brace Python -- model menerima teks literal
`` `left: ${{x*100}}%` `` (bukan `${x*100}%`). Untungnya kedua file hasil V3
TIDAK meniru sintaks rusak ini (model tampaknya mengabaikannya), tapi ini
tetap cacat uji yg harus diungkap, bukan disembunyikan.

### Hasil checker otomatis (brace-balance, named-export, palette-field,
rgb/rgba, px literal, duplikat `transform:`, `interpolate` warna) -- SUDAH
diperbaiki dari gap round sebelumnya:

| | V2 | V3 |
|---|---|---|
| confirm-gate | 1 temuan (px literal) | **0 temuan** |
| variant-gallery | 1 temuan (CSS transition) | **0 temuan** |

V3 lolos checker 0 temuan di keduanya -- **tapi ini TIDAK berarti kode itu
benar**. Checker nol pernah mem-parse JS/JSX sungguhan (linter `esbuild`
diblokir auto-mode sbg "Undermining Oversight", konsisten round lalu), dan
nol mengecek variabel-tak-terdefinisi atau logika layout. Review manual +
render nyata di bawah membuktikan itu.

### Review manual + VERIFIKASI RENDER NYATA (GitHub Actions, branch eval
`eval/job31-main-templates-test`, commit `1a26504`)

4 dispatch terpisah (1 per varian, supaya crash 1 file tak menggagalkan yg
lain), masing2 `__frameRange` pendek (±50 frame di sekitar scene):

| Varian | Render | Temuan nyata (dari frame yg diekstrak, bukan dugaan) |
|---|---|---|
| **confirm-gate-V2** | ✅ sukses | Dialog **tak pernah menutup** -- `fadeAt()` adalah fade-IN (0->1), dipakai terbalik sbg "fade out", jadi sejak `confirmAt` opacity-nya PERMANEN 1. Di `cgv2_430.png` (jauh di fase "Memproses...") pertanyaan+2 tombol masih full terlihat. Tombol "Setuju" sempat `scale(0)` TEPAT 1 frame di `confirmAt` (dari `popAt` yg START di 0, bukan dari 1) -- transien, pulih di frame berikutnya (`cgv2_320.png`). Titik proses **genuinely berdenyut** (`frame%10`) -- sempat saya kira mati krn 2 sampel awal (320, 430) kebetulan jatuh persis di titik siklus 0; `cgv2_325.png` membuktikan berdenyut benar. |
| **confirm-gate-V3** | ✅ sukses | **2 tombol tumpang-tindih parah** -- `buttonX=(boxW-buttonW-buttonGap)/2` cuma kurangi 1x lebar tombol (harusnya 2x) utk \"centering\" 2 tombol, jadi "Setuju" (hijau) nyaris tertutup total "Batal" (abu). **Tombol JUGA menimpa teks pertanyaan** -- `bottom: buttonY` pakai `boxH*0.7` yg itu nilai fraksi-dari-ATAS dipakai sbg offset-dari-BAWAH, jadi tombol mendarat di ~30% dari atas kotak, persis di tengah kalimat pertanyaan (`cgv3_200.png`, sangat jelas). Dialog **justru BENAR menutup** (lebih baik dari V2) tapi opacity-nya mulai turun dari **frame 0** (bukan dekat `confirmAt`), jadi sudah pudar signifikan jauh sebelum tombol ditekan. 3 titik proses nyala penuh di frame ~50 lalu **beku permanen** (tak berdenyut) -- kebalikan dari V2. |
| **variant-gallery-V2** | ✅ sukses (render), ❌ konsep gagal | Tiap kartu lebar `width*0.84` (~84% lebar Stage) ditaruh di 1 BARIS flex yg sendiri auto-width (tak dibatasi Stage krn `alignItems:center` di parent) -- 3 kartu total >250% lebar Stage, baris flex melebar ke luar kanvas dan DICENTER, jadi cuma kartu PALING TENGAH (indeks ke-2, "Border Collie") yg kebagian ruang visible; kartu pertama+terakhir terdorong habis ke luar frame kiri/kanan. Terbukti `vgv2_160.png` (baris KOSONG -- kartu pertama sudah lewat batas kanan visible sebelum sempat kelihatan) dan `vgv2_320`/`vgv2_400` (cuma "Border Collie" yg pernah tampak, sepanjang scene). |
| **variant-gallery-V3** | ❌ **GAGAL build** | `ReferenceError: on is not defined` -- transform pakai variabel `on` yg tak pernah dideklarasikan di mana pun. Checker brace-balance lolos (sintaks valid), tapi referensi-tak-terdefinisi ini TERKONFIRMASI via log render GHA nyata (run `50973790153`), persis prediksi dari baca kode. Bonus bug lain (tak sempat teruji krn render gagal total): variabel `enter` (hasil `enterStyle`) dihitung tapi TAK PERNAH dipakai di transform final -- kartu jadinya tak akan dpt animasi masuk sama sekali, langsung tampil penuh dari frame 0. |

**Kesimpulan bagian 1**: 0/4 varian usable apa adanya. V3 (prompt yg sudah
diperkaya 5 aturan dari bukti nyata) **TIDAK terbukti lebih baik** dari V2 --
masing2 0/2, dan salah satu hasil V3 justru gagal build total (crash),
sementara V2 tak pernah crash. Checker otomatis yg melaporkan V3 "0 temuan"
jangan dibaca sbg sinyal kualitas -- ia buta thd variabel-tak-terdefinisi dan
matematika layout, 2 sumber bug TERBESAR di round ini.

## Bagian 2 -- Scenespec authoring (pemilihan TEMPLATE, bukan kode baru)

Berbeda dari bagian 1: di sini model TAK menulis kode sama sekali, cuma
memilih template MANA (dari 28 yg sudah ada+teruji) dan mengisi `params`-nya,
utk 1 window kontinu job-31 MAIN **frame 60032-61893 (~62 detik nyata)** --
mencakup demo "upload foto ruangan kosong -> pilih gaya mewah -> hasil",
"belajar bikin app AI makan 2-3 bulan", dan porsi kerja "AI 70% / manusia
30%". Ini lebih dekat ke pekerjaan asli yg diminta BRIEFING (authoring
scenespec.json) ketimbang menulis komponen baru.

Validator terprogram (nama template harus dari 28 yg sah, bentuk `params`
cocok tabel SCENESPEC.md, frame tak tumpang-tindih, `at` lokal & naik & <
duration_frames, nol template portrait-only di video landscape ini) **lolos
di percobaan PERTAMA, 0 pelanggaran** -- retry kedua tak diperlukan.

**Tapi lolos validasi struktural ≠ pilihan template yang baik.** Review
manual isi JSON-nya:

- **8 dari 9 scene memakai `big-statement`** -- model pada dasarnya
  menyalin-tempel tiap kalimat caption apa adanya jadi 1 baris "pernyataan
  besar", nyaris tak beda dari fallback caption-only gratis yg SCENESPEC.md
  sendiri bilang aman dipakai kalau scene kosong. Melewatkan kecocokan jelas:
  "ruangan kosong -> gaya mewah" cocok `compare-split` (2 sisi
  before/after), "bikin app cepat VS testing makan waktu" cocok
  `compare-split`/`checklist-icons` (dikotomi cepat-vs-lambat), "belajar 2-3
  bulan" cocok `counter-reveal`/`step-ladder` -- semua dilewatkan, dipukul
  rata jadi `big-statement`.
- **1 dari 9 scene (porsi 70/30) memilih `segment-bar` dengan BENAR** --
  satu-satunya pilihan template yang genuinely memanfaatkan variasi visual,
  dan field `weight:70/30` + label "AI"/"Pengembangan" akurat thd narasi.
- **Duplikasi konten antar-scene**: footnote scene `segment-bar` berisi
  kalimat PERSIS sama dgn isi scene `big-statement` SEBELUMNYA ("waktu
  adalah pengujian, memperbaiki berbagai kendala..."), dan kalimat "30 persen
  sisanya..." muncul DUA KALI (sekali di footnote segment-bar, sekali lagi
  sbg scene big-statement terpisah sesudahnya) -- dikonfirmasi visual di
  `render_verification/scenespec/sstest_contact.png`.

**Verifikasi render nyata** (branch sama, run `50975364309`, sukses,
`__frameRange=[60000,61949]`): karena HANYA memakai template produksi yg
sudah teruji (big-statement, segment-bar -- nol kode baru), hasilnya
**render bersih tanpa crash/tumpang-tindih sama sekali** -- kontras total
dgn bagian 1. Segment-bar-nya sendiri tampil rapi (bar kuning/hijau
proporsional, judul, footnote). Masalah round ini murni soal **pilihan
konten/template yg malas/repetitif**, bukan bug render.

**Kesimpulan bagian 2**: model BISA menyusun scenespec yg valid secara
struktur dan RENDER tanpa gagal -- tapi kualitas pemilihan template masih
jauh dari manusia (default ke template generik, melewatkan kecocokan yg
jelas, duplikasi konten). Validator otomatis tak bisa mendeteksi ini --
butuh review manusia/LLM yang lebih kuat per isi.

## Rekomendasi

1. **Jangan pakai hasil code-gen bagian 1 apa adanya** (0/4, termasuk 1 yg
   gagal build total) -- konsisten dgn temuan job-31-eval/ round sebelumnya.
2. **Prompt V3 tidak terbukti lebih baik dari V2** utk code-gen template
   baru -- jangan lanjutkan ke V4, 3 versi prompt berturut-turut cuma
   memindah lokasi bug, bukan menghilangkannya.
3. **Arah yang lebih menjanjikan** (per bagian 2): pakai model ini utk
   **mengisi scenespec dgn template yg SUDAH ADA**, bukan menulis komponen
   baru -- risiko crash jauh lebih rendah (nol kode baru = nol
   ReferenceError/layout-math-bug), tapi kualitas pemilihan template PERLU
   diperketat via prompt (mis. minta eksplisit "jangan pakai 1 template yg
   sama >2x berturut-turut", "sebutkan alasan tiap pemilihan template"), dan
   tetap WAJIB direview manusia sebelum dipakai -- jangan auto-accept.
4. Scope round ini: potongan pendek saja (confirm-gate/variant-gallery ~400
   frame, scenespec ~1900 frame). Render 64.066 frame penuh BELUM dilakukan,
   BELUM diminta, dan butuh approval terpisah kalau mau dijalankan.

## Berkas

- `run_eval.py` -- harness code-gen V2/V3 (confirm-gate, variant-gallery).
- `run_scenespec_eval.py` -- harness scenespec authoring + validator + retry.
- `raw/`, `fixed/` -- output mentah & hasil linter-import-fix.
- `prompts/` -- prompt persis yg dikirim (user prompt per task, system
  prompt scenespec).
- `build_and_dispatch.py` -- builder `props.json`+`scenespec.json` per
  varian + dispatch `gh workflow run`.
- `render_verification/<varian>/` -- `repro.mp4` + frame PNG yg diekstrak +
  (utk yg gagal) `FAILED.txt` berisi error persis.

## Koreksi dari round job-31-eval/ (job-31-SHORT) sebelumnya

Ditemukan saat recheck `f230.png` round ini: temuan "label `source-reveal`
terlepas dari ikon" di `job-31-eval/SUMMARY.md` **TERBUKTI BENAR** (jarak
~600px antara ikon berakhir ~y=690 dan label di ~y=1320) -- draft SUMMARY
round itu sempat salah menulis "TAK terlalu kentara", sudah dikoreksi di
file aslinya.
