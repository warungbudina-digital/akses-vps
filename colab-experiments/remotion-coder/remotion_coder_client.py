#!/usr/bin/env python3
"""Klien hub utk generate komponen Remotion lewat qwen2.5-coder:14b-instruct
(Colab via tunnel WireGuard, lihat docs/12-wireguard-vpn.md bagian
colab-remotion-coder) -- MENUTUP CELAH: linter auto-fix import yg sudah
diverifikasi render nyata (lihat project_remotion_coder_colab_eval.md) tadinya
CUMA ada di notebook eval sekali-jalan, service/tunnel asli TIDAK memakainya.
Modul ini dipakai LANGSUNG dari hub (bukan Colab) supaya pemanggilan nyata ke
model -- lewat script ini, bukan curl mentah -- otomatis dapat fix yg sama.

Fungsi fix_missing_remotion_imports() + REMOTION_EXPORTS di bawah adalah SALINAN
PERSIS (bukan ditulis ulang) dari cell 7b remotion_coder_eval.ipynb v4 yg sudah
diuji 7 edge-case + dibuktikan render nyata via remotion_render_check.ipynb --
kalau linter itu direvisi lagi di notebook, salin ulang persis ke sini juga."""
import re
import sys
import argparse
import requests

# Daftar export resmi paket "remotion" (diverifikasi LANGSUNG thd
# unpkg.com/remotion@4.0.290/dist/cjs/*.d.ts, bukan dari ingatan/docs saja --
# "Thumbnail" SENGAJA tak dimasukkan krn itu export @remotion/player, BUKAN
# "remotion", meski terdengar masuk akal). Dipakai utk DETEKSI, bukan ditulis
# sbg instruksi ke model.
REMOTION_EXPORTS = [
    "AbsoluteFill", "Sequence", "Series", "useCurrentFrame", "useVideoConfig",
    "interpolate", "interpolateColors", "spring", "measureSpring", "Easing",
    "Audio", "Video", "Img", "OffthreadVideo", "staticFile", "Loop", "Freeze",
    "random", "continueRender", "delayRender", "cancelRender", "Still",
    "Composition", "Folder", "getInputProps", "registerRoot",
]

# Satu baris import "remotion" BISA lebih dari satu (model kadang split jadi 2
# baris) -- regex ini harus match SEMUANYA (dipakai dgn finditer, bukan search
# tunggal), supaya nama dari baris ke-2 tak dianggap "belum di-import" dan
# ditambal dobel (--> "Identifier X has already been declared" saat build).
IMPORT_RE = re.compile(r'import\s*\{([^}]*)\}\s*from\s*[\'"]remotion[\'"]\s*;?')
# Deklarasi lokal (const/let/var/function NAMA) -- kalau model deklarasi
# sendiri sebuah nama yg KEBETULAN sama dgn export remotion (mis. ia bikin
# var lokal bernama "random"), itu BUKAN pemakaian export resmi, jangan
# dianggap "dipakai tapi belum di-import".
def local_decl_names(src):
    pat = re.compile(r"\b(?:const|let|var|function)\s+([A-Za-z_$][\w$]*)")
    return {m.group(1) for m in pat.finditer(src)}

def fix_missing_remotion_imports(code_src):
    """Scan body (DI LUAR semua baris import "remotion" itu sendiri) cari
    pemakaian identifier Remotion yg dikenal tapi tak ada di SALAH SATU baris
    import yg ada -- tambal jadi SATU baris import gabungan.
    Return (kode_hasil, list_nama_yg_ditambal)."""
    matches = list(IMPORT_RE.finditer(code_src))
    existing = set()
    for m in matches:
        existing |= {n.strip() for n in m.group(1).split(",") if n.strip()}

    body_only = IMPORT_RE.sub("", code_src)  # jangan hitung pemakaian di baris2 import sendiri
    locally_declared = local_decl_names(body_only)

    used = set()
    for sym in REMOTION_EXPORTS:
        if sym in locally_declared:
            continue  # nama ini dideklarasikan sendiri di body, bukan dipakai dari remotion
        pat = re.compile(r"(?<![.\w])" + re.escape(sym) + r"(?![\w])")
        if pat.search(body_only):
            used.add(sym)

    missing = sorted(used - existing)
    if not missing:
        return code_src, []

    new_names = sorted(existing | set(missing))
    new_import_line = "import { " + ", ".join(new_names) + ' } from "remotion";'
    if matches:
        # hapus SEMUA baris import "remotion" lama (bisa >1 baris), ganti dgn
        # SATU baris gabungan di paling atas -- import ES module boleh di mana
        # saja secara sintaks, jadi aman walau ada komentar sblm baris import asli.
        fixed = new_import_line + "\n" + IMPORT_RE.sub("", code_src).lstrip("\n")
    else:
        fixed = new_import_line + "\n" + code_src
    return fixed, missing

SYSTEM_PROMPT = """Anda menulis komponen Remotion (React, JSX MURNI -- bukan TSX,
remotion@4.0.290, react@18.3.1) untuk video pipeline produksi nyata.

Aturan WAJIB:
- Named export satu komponen React, gaya PERSIS 2 contoh asli di bawah (import style,
  pola styling inline, pola Sequence/AbsoluteFill).
- Import HANYA dari "remotion" (AbsoluteFill, Sequence, useCurrentFrame, useVideoConfig,
  interpolate, spring, Audio, Img, OffthreadVideo, staticFile, Loop, Freeze -- sesuai
  kebutuhan) dan "react" kalau perlu. JANGAN import package lain kecuali diminta eksplisit.
- Balas HANYA kode JSX lengkap siap pakai. TANPA markdown fence (```), TANPA penjelasan
  sebelum/sesudah kode.

=== Contoh asli 1: BrollLayer.jsx ===
// BrollLayer -- lapis b-roll OPSIONAL di belakang grafik scene. ExplainerVideo
// sudah cat `bg` sekali di level composition (lihat ExplainerVideo.jsx) --
// layer ini duduk TEPAT DI ATAS bg itu, SEBELUM Ambient+scenes.map, jadi
// otomatis di belakang semua grafik tanpa menyentuh satu pun dari 15 template
// (lihat SCENESPEC.md soal kenapa itu pola yang murah).
//
// KONTRAK: `scenespec.broll` opsional, array item {from_frame, duration_frames,
// kind: "video"|"photo"|"still", src, freeze_at?, loop_frames?}. Di-key PER
// RENTANG FRAME (bukan indeks scene) -- bisa ganti/hapus tanpa sentuh scenes[].
// Tak ada field ini / array kosong = nol render, identik perilaku lama (additive).
//
// `loop_frames` (opsional, kind:"video" saja) = panjang 1 putaran klip sumber
// dalam frame. OffthreadVideo nol dukungan loop native (lihat docs Remotion) --
// klip stok yang lebih pendek dari durationInFrames scene akan freeze di frame
// akhir tanpa ini. Loop tanpa `times` otomatis mengulang sampai Sequence induk
// berakhir, jadi aman dipasang walau loop_frames >= durationInFrames (putar 1x biasa).
//
// Dimmer (overlay gelap polos, opacity 0.65) WAJIB di tiap item -- b-roll
// mentah di belakang teks caption/grafik bikin kontras jelek. SENGAJA TANPA
// backdropFilter blur (diukur 2x: kontrol 22dtk -> +blur(6px) 71dtk [3,2x] ->
// tanpa blur 33dtk [1,5x, final dipakai] -- lihat memori
// project_remotion_broll_feature.md). Diverifikasi ULANG 2026-12-09: full
// render job-10 (60.897 frame) dgn blur dikembalikan overrun >150mnit GHA
// timeout (mati di 72% progress, proyeksi ~206mnit vs batas 150mnit) --
// blur CSS/backdropFilter penuh-layar TETAP tak layak pada durasi video
// sepanjang ini.
//
// CaptionScrim -- gradien statis (bukan filter, bukan di dalam CaptionFrame
// yg animasi scale/opacity per caption) menutupi zona caption (ZONE.captionTop
// ke bawah, lihat motion.js) biar teks tetap terbaca di atas b-roll ramai
// (teks UI, chart, dsb). Statis sepanjang durasi item b-roll -- nol per-frame
// flicker/pulse ikut ganti-caption, nol biaya filter raster.
import { AbsoluteFill, Sequence, OffthreadVideo, Img, Freeze, Loop } from "remotion";
import { ZONE } from "./motion.js";

const Dimmer = () => (
  <AbsoluteFill
    style={{
      background: "rgba(0,0,0,0.65)",
    }}
  />
);

const CaptionScrim = () => (
  <AbsoluteFill
    style={{
      background: `linear-gradient(to bottom, rgba(0,0,0,0) ${(ZONE.captionTop - 0.08) * 100}%, rgba(0,0,0,0.55) ${ZONE.captionTop * 100}%, rgba(0,0,0,0.55) 100%)`,
    }}
  />
);

const FILL_STYLE = { width: "100%", height: "100%", objectFit: "cover" };

const BrollItem = ({ item }) => {
  if (item.kind === "video") {
    const video = <OffthreadVideo src={item.src} muted style={FILL_STYLE} />;
    if (item.loop_frames && item.loop_frames > 0) {
      return <Loop durationInFrames={item.loop_frames}>{video}</Loop>;
    }
    return video;
  }
  if (item.kind === "photo") {
    return <Img src={item.src} style={FILL_STYLE} />;
  }
  if (item.kind === "still") {
    return (
      <Freeze frame={item.freeze_at ?? 15}>
        <OffthreadVideo src={item.src} muted style={FILL_STYLE} />
      </Freeze>
    );
  }
  return null; // kind tak dikenal -> skip diam2, pola sama dgn template tak dikenal di ExplainerVideo
};

export const BrollLayer = ({ broll }) => {
  if (!Array.isArray(broll) || broll.length === 0) return null;
  return (
    <>
      {broll.map((item, i) => {
        if (!item || !item.src || !item.kind || !item.duration_frames) return null;
        return (
          <Sequence key={"broll" + i} from={item.from_frame || 0} durationInFrames={item.duration_frames}>
            <AbsoluteFill style={{ overflow: "hidden" }}>
              <BrollItem item={item} />
              <Dimmer />
              <CaptionScrim />
            </AbsoluteFill>
          </Sequence>
        );
      })}
    </>
  );
};


=== Contoh asli 2: Outro.jsx ===
// Outro.jsx -- CTA penutup "Clipper gogobud", gaya visual SAMA dgn ExplainerFromSpec
// (palet navy+amber, font Montserrat, mascot CharacterFigure, ambient particle) supaya
// konsisten dgn video utama pipeline. Width/height dikirim via props (lihat Root.jsx) biar
// satu komponen ini dipakai utk kedua Composition (portrait & landscape).
import { AbsoluteFill, Audio, Sequence, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { loadFont as loadSans } from "@remotion/google-fonts/Montserrat";
import { CharacterFigure } from "../explainer/templates/CharacterFigure.jsx";

export const { fontFamily: sansFont } = loadSans();

export const PALETTE = { bg: "#0D1424", text: "#FFFFFF", highlight: "#FFC857", ok: "#34D399" };

const CLAMP = { extrapolateLeft: "clamp", extrapolateRight: "clamp" };

export const NARR_FRAMES = 394; // 13.104dtk narasi @30fps, dibulatkan ke atas
export const SIGNOFF_FRAMES = 56; // ~1.87dtk kartu brand penutup sesudah narasi usai
export const TOTAL_FRAMES = NARR_FRAMES + SIGNOFF_FRAMES;

// Timing baris SAMA PERSIS dgn job-cta-outro-clipper-gogobud.srt (7 baris, proporsional
// per jumlah kata thd durasi narasi nyata 13.104dtk) -- lihat project_redmi_vn_node.md.
const LINES = [
  { from: 0, dur: 51, text: "Terima kasih sudah berkunjung" },
  { from: 52, dur: 49, text: "dan menonton sampai akhir" },
  { from: 103, dur: 37, text: "di Clipper gogobud." },
  { from: 141, dur: 100, text: "Kalau kamu suka dengan gaya video seperti ini," },
  { from: 242, dur: 50, text: "jangan ragu bagikan pendapatmu —" },
  { from: 293, dur: 49, text: "tulis masukan dan komentar" },
  { from: 344, dur: 49, text: "di kolom komentar ya." },
];

const fract = (x) => x - Math.floor(x);
const Ambient = ({ width, height, color, count = 16, opacity = 0.07 }) => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill style={{ pointerEvents: "none", overflow: "hidden" }}>
      {Array.from({ length: count }).map((_, i) => {
        const size = height * (0.004 + 0.006 * fract(i * 0.7548776662));
        const speed = height * (0.00018 + 0.00032 * fract(i * 0.5698402909));
        const x0 = fract(i * 0.6180339887) * width;
        const y0 = fract(i * 0.3247179572 + 0.17) * height;
        const y = (((y0 - frame * speed) % height) + height) % height;
        const x = x0 + Math.sin(frame / 90 + i * 1.3) * width * 0.012;
        return (
          <div key={i} style={{ position: "absolute", left: x, top: y, width: size, height: size,
            borderRadius: "50%", background: color, opacity: opacity * (0.55 + 0.45 * Math.sin(frame / 50 + i)) }} />
        );
      })}
    </AbsoluteFill>
  );
};

// Ikon komentar sederhana (SVG murni, bukan emoji/gambar AI) -- menegaskan CTA "komentar".
const CommentIcon = ({ size, color }) => (
  <svg width={size} height={size} viewBox="0 0 64 64" fill="none">
    <path d="M8 12h48a4 4 0 0 1 4 4v24a4 4 0 0 1-4 4H24l-12 12V44H8a4 4 0 0 1-4-4V16a4 4 0 0 1 4-4Z" fill={color} />
    <circle cx="20" cy="28" r="3.2" fill="#0D1424" />
    <circle cx="32" cy="28" r="3.2" fill="#0D1424" />
    <circle cx="44" cy="28" r="3.2" fill="#0D1424" />
  </svg>
);

const popAt = (frame, at, fps, damping = 13) => (frame < at ? 0 : spring({ frame: frame - at, fps, config: { damping } }));
const fadeAt = (frame, at, dur = 8) => interpolate(frame, [at, at + dur], [0, 1], CLAMP);
const enter = (frame, at, fps, dy = 26) => {
  const p = popAt(frame, at, fps);
  return { opacity: fadeAt(frame, at), transform: `translateY(${(1 - p) * dy}px) scale(${0.92 + 0.08 * p})` };
};

const Line = ({ text, dur, width, height }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const exitStart = dur - 7;
  const exitOpacity = frame > exitStart ? interpolate(frame, [exitStart, dur], [1, 0], CLAMP) : 1;
  const base = enter(frame, 0, fps);
  return (
    <div
      style={{
        ...base,
        opacity: base.opacity * exitOpacity,
        color: PALETTE.text,
        fontFamily: sansFont,
        fontWeight: 800,
        fontSize: height * 0.042,
        lineHeight: 1.3,
        textAlign: "center",
        textShadow: "0 2px 10px rgba(0,0,0,0.45)",
        maxWidth: width * 0.82,
        padding: `0 ${width * 0.04}px`,
      }}
    >
      {text}
    </div>
  );
};

const GoldRule = ({ width, atFrame }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const p = popAt(frame, atFrame, fps, 16);
  return (
    <div style={{ width: width * 0.14 * Math.min(p, 1), height: 4, borderRadius: 4, background: PALETTE.highlight,
      opacity: fadeAt(frame, atFrame), boxShadow: `0 0 ${width * 0.01}px ${PALETTE.highlight}` }} />
  );
};

const SignoffCard = ({ width, height, localFrame, fps }) => {
  const p = popAt(localFrame, 4, fps, 14);
  const op = fadeAt(localFrame, 4, 10);
  return (
    <div style={{ opacity: op, transform: `scale(${0.9 + 0.1 * Math.min(p, 1)})`,
      display: "flex", flexDirection: "column", alignItems: "center", gap: height * 0.018 }}>
      <CharacterFigure color={PALETTE.highlight} height={height * 1.3} />
      <div style={{ fontFamily: sansFont, fontWeight: 800, color: PALETTE.text, fontSize: height * 0.05, letterSpacing: 0.5 }}>
        Clipper <span style={{ color: PALETTE.highlight }}>gogobud</span>
      </div>
      <div style={{ width: width * 0.1, height: 3, borderRadius: 3, background: PALETTE.highlight }} />
    </div>
  );
};

export const Outro = () => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const inNarration = frame < NARR_FRAMES;
  const active = inNarration ? LINES.filter((l) => frame >= l.from && frame < l.from + l.dur) : [];

  return (
    <AbsoluteFill style={{ background: PALETTE.bg }}>
      <Ambient width={width} height={height} color={PALETTE.text} />
      <Audio src={staticFile("outro-narration.mp3")} />

      {/* mascot kecil idle di pojok bawah selama narasi, menegaskan brand tanpa ganggu baca teks */}
      {inNarration && (
        <div style={{ position: "absolute", left: width * 0.07, bottom: height * 0.08 }}>
          <CharacterFigure color={PALETTE.highlight} height={height * 0.417} accessory="clipboard" />
        </div>
      )}

      {inNarration && (
        <AbsoluteFill style={{ alignItems: "center", justifyContent: "center" }}>
          <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: height * 0.022 }}>
            {active.map((l, i) => (
              <Sequence key={i} from={l.from} durationInFrames={l.dur} layout="none">
                <Line text={l.text} dur={l.dur} width={width} height={height} />
              </Sequence>
            ))}
            <GoldRule width={width} atFrame={0} />
          </div>
        </AbsoluteFill>
      )}

      {/* ikon komentar menyertai 2 baris terakhir (penekanan CTA "komentar di kolom komentar") */}
      {frame >= 293 && frame < NARR_FRAMES && (
        <div style={{ position: "absolute", right: width * 0.08, bottom: height * 0.1,
          opacity: fadeAt(frame, 293) }}>
          <CommentIcon size={height * 0.09} color={PALETTE.highlight} />
        </div>
      )}

      {!inNarration && (
        <Sequence from={NARR_FRAMES} durationInFrames={SIGNOFF_FRAMES} layout="none">
          <AbsoluteFill style={{ alignItems: "center", justifyContent: "center" }}>
            <SignoffCard width={width} height={height} localFrame={frame - NARR_FRAMES} fps={fps} />
          </AbsoluteFill>
        </Sequence>
      )}
    </AbsoluteFill>
  );
};

"""

TUNNEL_URL = "http://127.0.0.1:17494/api/chat"
MODEL = "qwen2.5-coder:14b-instruct"


def strip_fences(text):
    t = text.strip()
    m = re.match(r"^```(?:jsx|javascript|js)?\n(.*)\n```$", t, re.DOTALL)
    return m.group(1).strip() if m else t


def generate_component(prompt, seed=None, temperature=0.2, num_ctx=16384, timeout=180):
    """Generate 1 komponen Remotion via tunnel hub->Colab, linted otomatis.
    Return dict: raw, fixed, linter_fired (list nama yg ditambal), dur_detik."""
    import time
    t0 = time.time()
    options = {"num_ctx": num_ctx, "temperature": temperature}
    if seed is not None:
        options["seed"] = seed
    r = requests.post(TUNNEL_URL, json={
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "options": options,
    }, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    dur = round(time.time() - t0, 2)
    raw = strip_fences(data["message"]["content"])
    fixed, missing = fix_missing_remotion_imports(raw)
    return {"raw": raw, "fixed": fixed, "linter_fired": missing, "dur_detik": dur}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("name", help="Nama komponen (dipakai di nama file output)")
    ap.add_argument("prompt", help="Deskripsi komponen yg diminta (bahasa Indonesia OK)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--out", default=None, help="Path file .jsx output (default: <name>.jsx di cwd)")
    args = ap.parse_args()

    result = generate_component(args.prompt, seed=args.seed)
    out_path = args.out or f"{args.name}.jsx"
    with open(out_path, "w") as f:
        f.write(result["fixed"] + "\n")

    print(f"=== {args.name} ({result['dur_detik']} detik) ===", file=sys.stderr)
    if result["linter_fired"]:
        print(f"linter menambal import yg lupa: {result['linter_fired']}", file=sys.stderr)
    else:
        print("linter: nol import hilang, kode model sudah lengkap", file=sys.stderr)
    print(f"ditulis ke {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
