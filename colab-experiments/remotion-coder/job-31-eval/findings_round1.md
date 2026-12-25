# Temuan review manual — round 1 (source-reveal, detail-callout)

Linter/structural_checks() OTOMATIS: nol temuan di kedua file. Semua di bawah
HANYA ketemu lewat baca kode manual thd kontrak SCENESPEC.md asli.

1. **Warna hex hardcoded langsung di style**, melanggar instruksi eksplisit
   "nol warna hardcoded, semua lewat palette":
   - source-reveal.jsx: `backgroundColor: "#CCCCCC"` (box sumber), `"#000000"` (box hasil)
   - detail-callout.jsx: SVG gradient stop `"#333"`/`"#000"` hardcoded

2. **Nama field palette dikarang sendiri**: `palette.background || "#000000"`
   di detail-callout.jsx -- field asli di SCENESPEC.md adalah `palette.bg`,
   bukan `background`. Field karangan ini SELALU undefined di scenespec asli
   manapun -> fallback hitam permanen, kustomisasi palet per-job diam2 rusak.

3. **Font rumah diabaikan**: kedua file pakai `fontFamily: "sans-serif"`
   generik, padahal contoh asli (BigStatement.jsx) yg diberikan di prompt
   jelas2 `import { sansFont } from "../../ReproVideo.jsx"` lalu pakai itu.

4. **Ukuran px literal tetap** (bukan fraksi width/height) utk elemen kecil
   di detail-callout.jsx: garis/titik callout pakai `"10px"`/`"20px"` literal
   -- pecah kalau dirender di resolusi lain (padahal tujuan template = reusable
   lintas job/resolusi).

5. **Transisi mendadak (ternary on/off)**, bukan interpolate kontinu, tepat
   di momen paling penting (transform sumber->hasil) di source-reveal.jsx:
   `sourceOpacity = frame < transformAt ? 1 : 0` -- lompat sekali frame, bukan
   ease-out seperti diminta.

6. **Idle motion hilang di elemen fokus aktif** (bukan cuma di judul/kicker)
   di detail-callout.jsx -- marker callout yg sedang disorot TIDAK dapat
   idleY/idleScale sama sekali, mengulang kelas cacat yg sama persis dengan
   yg sudah dicatat di BRIEFING §5 utk template lama (CounterReveal dkk).

7. **Duplikat key `transform` di 1 object style** (detail-callout.jsx, baris
   garis penunjuk): `transform: translateY(-50%)` lalu ditimpa diam2 oleh
   `transform: rotate(...)` 2 baris di bawahnya di object literal yg SAMA --
   bug nyata, translateY-nya hilang total, bukan sekadar gaya.

8. Borderline anti-slop: detail-callout.jsx = 1 kotak gelap rounded-corner
   penuh Stage -- dekat dgn pola "card rounded+gelap generik gaya dashboard
   AI" yg eksplisit dilarang house-style (soft finding, bukan hard-fail).
