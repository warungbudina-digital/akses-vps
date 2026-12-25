# Uji code-gen qwen2.5-coder:14b-instruct pakai konten job-31-short
(revisi KEDUA -- draft pertama & kedua sama2 sempat melebih-lebihkan hasil,
lihat riwayat koreksi di tiap poin. 1 sampel per sel, seed=0, NOL render
piksel, NOL parser JS sungguhan -- lihat batasan di bawah.)

Tujuan: uji kode Remotion nyata yg bisa dihasilkan model lokal (tunnel Colab
GPU T4) thd kontrak produksi ExplainerFromSpec, pakai 3 beat ASLI dari
job-31-short (bukan reuse 28 template yg sudah terdaftar). Isolated: nol
file production/registry disentuh.

## Headline jujur: 0 dari 3 template usable apa adanya, di KEDUA versi prompt

System-prompt V2 (prompt asli + 7 aturan baru, bukan 6 spt sempat tersalah
hitung) menaikkan kepatuhan ATURAN KONTRAK di sebagian kasus, tapi 2 dari 3
file V2 (source-reveal, detail-callout) tetap punya regresi PERILAKU nyata
dibanding V1; beat ke-3 (rhetorical-qa) gagal di KEDUA versi dgn cara
berbeda (V1 crash saat render, V2 tak crash tp blank) -- bukan regresi,
krn V1-nya sendiri tak pernah benar2 jalan. Lihat
`eval_log_defective_outputs.jsonl` utk prompt (sudah ter-isi penuh, bukan
template `{STAGE_JSX}` mentah) + kode mentah + kode terlinter, 6 generasi
(3 beat x V1/V2). **File ini log evaluasi berisi contoh NEGATIF (semua 6
output punya bug) -- BUKAN seed dataset siap fine-tune, krn tak ada target
yg sudah diperbaiki; fine-tune langsung di atasnya akan mengajarkan bug yg
sama.**

Dari 7 aturan baru di V2, cuma 3 yg benar2 konsisten di SEMUA 3 file:
nama field palette, pakai `sansFont`, nol duplikat key `transform`. 4
sisanya (nol hex/rgb hardcode, nol px literal tetap, transisi kontinu, idle
motion di elemen aktif) masing2 tetap gagal di MINIMAL 1 dari 3 file.

## Per file

### source-reveal -- REGRESI V1->V2 (bukan "lolos total" spt draft awal)
- V1: `resultScale` interpolate 0,8->1 (pantulan kasat mata), label nempel
  di DALAM container ikon masing2 (ikut tampil/hilang bersama ikonnya).
- V2: `transformProgress` dihitung tapi TAK DIPAKAI (dead code); scale
  pantulan cuma 1 + 0,015*springProgress (~1,5%, nyaris tak kasat mata);
  opacity tetap ternary cut mendadak; label dipindah jadi 1 div BERSAMA di
  luar kedua container ikon -- Stage (flex+gap) tetap mereservasi ruang
  utk ikon yg sedang tak kelihatan, bikin gap kosong ganjil & label
  serasa lepas dari ikon yg sedang aktif.
- Warna: SEBAGIAN via palette (bg/text/highlight benar), TAPI
  `rgba(255,255,255,...)` literal tetap ada di elemen kilau -- kelas
  pelanggaran sama dgn hex, cuma checker lama cuma cek `#...` jadi lolos
  radar. `border: \`4px solid...\`` (2x) jg px literal yg lolos radar sama.

### detail-callout -- REGRESI V1->V2 di 3 titik, tapi sebagian aturan baru masuk
- Masuk benar dari V2: field palette karangan hilang, duplikat key
  `transform` hilang.
- TAPI 3 regresi baru vs V1:
  1. Posisi callout `left: c.x*width, top: c.y*height` dihitung thd
     **Stage/canvas PENUH**, padahal callout itu ada di DALAM kartu
     `width*0.8 x height*0.6` ber-`overflow:hidden` -- titik x/y besar
     jatuh di luar kartu & terpotong. V1 pakai `%` relatif thd kartu
     itu sendiri, itu benar.
  2. Callout lama kini `opacity: on` -> 0 total saat tak aktif (hilang
     penuh), padahal diminta "meredup, bukan hilang total". V1 benar
     (dim ke 0,6, bukan 0).
  3. `viewBox="0 0 1 1"` dgn kartu non-persegi -> default
     `preserveAspectRatio` bikin gradient tampil sbg kotak kecil di
     tengah, bukan mengisi penuh kartu persegi-panjang.
- Hex `#333`/`#000` di backdrop+SVG gradient TETAP ada di V2 meski sudah
  dilarang eksplisit. `"-10px"` jg msh ada (regex px-check lama meleset
  krn pakai tanda minus -- checker-nya SENDIRI belum diperbaiki, cuma
  ketahuan lewat baca manual). Idle motion msh nol di marker callout aktif,
  konsisten gagal di V1 & V2.

### rhetorical-qa (beat HELD-OUT) -- TIDAK ADA BUKTI GENERALISASI, keduanya gagal beda cara
Temuan paling penting ronde ini, setelah diverifikasi ke sumber primer
(`unpkg.com/remotion@4.0.290/dist/cjs/interpolate.js`, fungsi
`checkInfiniteRange` mewajibkan SEMUA elemen `outputRange` bertipe
`number`, else throw):

- **V1** (prompt lama): `questionColor`/`answerColor` dihitung lewat
  `interpolate(frame, [...], [text, hi], CLAMP)` dgn `text`/`hi` = STRING
  warna hex. Remotion `interpolate()` MENOLAK output non-angka --
  **komponen ini crash di frame pertama saat dirender** (Remotion
  melempar `Error` biasa "outputRange must contain only numbers", bukan
  `TypeError`), bukan "benar" spt sempat tersalah klaim. (Fungsi yg benar utk ini,
  `interpolateColors`, malah sudah ada di whitelist linter proyek tp
  model tak memakainya di sini.)
- **V2** (prompt baru): TAK crash, tapi `questionOpacity`/`answerOpacity`
  sama2 `interpolate(frame,[a,b,c],[0,1,0],CLAMP)` -- naik lalu turun lg
  ke 0 & mentok di situ (clamp) -- pertanyaan pudar total di frame 15, jawaban di frame 29 (nilai
  default `answerAt`) -- dari scene 192 frame, ~85% durasinya Stage
  kosong total.
- Yg sebelumnya saya sebut "sisa aturan baru V2 sudah dipatuhi V1 di beat
  ini (palette/font/idle/px/hex)" itu BENAR -- tapi itu justru berarti
  V2 **tak menambah manfaat apa pun** di beat held-out ini (V1 sudah
  patuh semua itu scr independen), sementara V2 menambah 1 cacat
  perilaku baru yg tak ada di V1. Jadi beat held-out ini TAK memberi
  bukti bahwa revisi prompt tergeneralisasi -- dugaan sebab (kata
  "hilang" di 1 kalimat aturan baru ikut menyeret animasi-keluar ke
  elemen yg harusnya menetap) masih SEKADAR HIPOTESIS, belum dikonfirmasi
  lewat ablasi/pengujian terpisah.

Catatan netral (bukan kegagalan model): pola `...enterStyle(...)` diikuti
`transform:` eksplisit yg menimpa diam2 transform-masuk dari enterStyle
muncul di V1 MAUPUN V2, dan pola identik persis ADA di contoh asli
`BigStatement.jsx` (kicker-nya). Kemungkinan diwarisi dari few-shot yg
saya berikan sendiri.

## Keterbatasan verifikasi (penting, belum ketemu solusinya ronde ini)
- Render piksel nyata: BELUM, nunggu izin (lihat pertanyaan di bawah).
- Parser JS/JSX sungguhan: SUDAH DICOBA -- unduh binary `@esbuild/linux-x64`
  langsung dr npm registry (bukan npm install), tapi `chmod +x` + jalankan
  binary itu DIBLOKIR auto-mode classifier ("Undermining Oversight"); tak
  diulang lewat rute lain sesuai instruksi tool tsb. `results_full.jsonl`
  dari kedua ronde panggilan model MASIH pakai checker versi lama (bolong
  di px-literal-negatif & rgb()) -- anggap SUPERSEDED, bukan dasar klaim
  "lolos". Verifikasi yg valid di laporan ini murni baca kode manual + 1
  cek primer ke source Remotion asli (soal interpolate), BUKAN eksekusi
  nyata apa pun.
- RAM hub "available" ~1,0GiB (bukan "free" 84MB spt draft awal), disk
  bebas 3,2GB, nol npm/node_modules di hub -- cukup ketat utk install
  Remotion+Chromium headless tanpa risiko, jadi tetap tak dicoba di hub.

## TIDAK dikerjakan ronde ini (sengaja)
- Push ke `remotion-gha-test` / trigger render GHA: belum, nunggu izin.
- Tambah template ke registry TEMPLATES produksi / tulis
  job-31(-short).scenespec.json nyata: belum -- murni eval terisolasi.
- Prompt V2 (run_eval.py) TIDAK di-port ke `remotion_coder_client.py`
  produksi -- mengingat regresi nyata di 2/3 file + 0/3 yg benar2 usable,
  porting prematur.

## "Melatih Lokal AI ini" -- klarifikasi jujur
Memanggil Ollama TIDAK mengubah bobot model sama sekali (nol fine-tuning,
nol gradient update) -- qwen2.5-coder:14b statis spt sedia kala. Yg benar2
terjadi: prompt direvisi dari temuan round-1, hasilnya CAMPURAN (3 dari 7
aturan baru konsisten masuk, sisanya tetap bocor di >=1 file, DAN 1 beat
held-out menunjukkan nol manfaat generalisasi + 1 cacat baru). Kalau nanti
mau fine-tune LoRA sungguhan, `eval_log_defective_outputs.jsonl` berguna
sbg CONTOH NEGATIF (apa yg salah) -- bukan data latih langsung, krn belum
ada versi yg sudah diperbaiki manusia sbg target.

## Verifikasi visual NYATA (render GHA sungguhan, 2026-12-22)

Setelah izin user, 3 template V2 didaftarkan di cabang terpisah
`eval/job31-explainer-templates-test` (repo `remotion-gha-test`, HARUS tidak
di-merge), lalu render-repro.yml dipicu via `gh workflow run` dgn:
- props.json = job-31-short.remotion-props.json ASLI + `__frameRange:[0,561]`
  (mekanisme resmi render-repro.mjs, nol perubahan workflow/YAML).
- scenespec.json = 3 scene uji di frame asli (detail-callout 0-203,
  source-reveal 220-370, rhetorical-qa 370-562), params teks dari narasi nyata.

Run `50968521203` sukses dlm 1m15s, video 1080x1920 18,8dtk diunduh, 7 frame
diekstrak+dibaca scr visual. Hasil: **SEMUA prediksi dari baca kode
terkonfirmasi benar** -- 1 malah lebih parah dari dugaan:

1. **detail-callout, posisi callout ke-2** ("pencahayaan", x=0,7/y=0,6):
   frame 150 (seharusnya callout ini aktif penuh) -- **TOTAL TAK TAMPIL**,
   bukan cuma terpotong sebagian spt diduga. Konsisten dgn perhitungan:
   `top: 0,6*height` = 1152px, PERSIS di tepi bawah kartu (tinggi kartu
   cuma `height*0,6`=1152px) -- element ter-clip penuh oleh `overflow:hidden`
   kartu.
2. **detail-callout, backdrop SVG**: CONFIRMED jadi pita abu rata di
   atas+bawah kartu dgn gradient cuma tampil sbg pita kotak di tengah --
   persis efek letterbox `viewBox="0 0 1 1"` dipaksa ke kotak non-persegi.
3. **source-reveal**: layout gap/label-lepas yg diduga dari baca kode
   **TERKONFIRMASI BENAR** (koreksi dari draft sebelumnya yg salah tulis
   "tak terlalu kentara") -- di `f230.png`, ikon (lingkaran+kotak) berakhir
   di ~y=690px sementara label "1 foto produk" baru muncul di ~y=1320px,
   ~600px ruang kosong di antaranya, jelas terlepas scr visual. DITAMBAH
   cacat visual LAIN yg lebih penting: ikon sumber & ikon hasil **nyaris
   identik** (lingkaran+kotak putih yg sama, beda cuma kilau tipis) --
   konsep "transformasi dramatis dari sumber sederhana ke hasil
   mengesankan" TAK tersampaikan sama sekali scr visual, krn scale
   pantulan memang cuma ~1,5% (sesuai dugaan dari baca kode).
4. **rhetorical-qa**: CONFIRMED PERSIS -- frame 380 (lokal 10) pertanyaan
   tampil normal; frame 399 (lokal 29, tepat `answerAt+5`) **Stage KOSONG
   TOTAL** (cuma partikel ambient); frame 450 (lokal 80) MASIH kosong total.
   Dari scene 192 frame, kosong mulai frame lokal ~29 -- cocok dgn prediksi
   "~85% durasi scene jadi Stage kosong".

Kesimpulan akhir (dikoreksi): baca-kode manual (tanpa render) ternyata
sudah akurat utk SEMUA 4 temuan utama, termasuk gap/label-lepas
(`source-reveal`) yg draft awal sempat salah tulis sbg "tak kentara" --
dikoreksi ulang setelah recheck `f230.png` langsung (~600px jarak nyata
antara ikon dan label). Render nyata TETAP berharga krn menyingkap 1 cacat
visual yg tak kepikiran dari baca kode saja (kesamaan visual ikon
sumber/hasil). File video `repro.mp4` + 7 frame PNG disimpan di
`render_verification_frames/`.

**Status cabang eval**: `eval/job31-explainer-templates-test` SENGAJA
dibiarkan live di GitHub (bukti dapat ditinjau ulang), TAPI tidak boleh
di-merge ke `main` -- 0/3 template di dalamnya usable, lihat temuan di atas.
