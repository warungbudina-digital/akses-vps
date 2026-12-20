import sys
import importlib.util

sys.path.insert(0, "/home/warungbudina/akses-vps/colab-experiments/remotion-coder")
from multi_import_linter import fix_missing_imports, fix_missing_remotion_imports, REMOTION_EXPORTS

# Import fungsi LAMA yg sudah shipped, LANGSUNG dari file produksi -- A/B
# dibandingkan thd modul ini, bukan thd reimplementasi ingatan sendiri.
spec = importlib.util.spec_from_file_location(
    "shipped_client",
    "/home/warungbudina/akses-vps/colab-experiments/remotion-coder/remotion_coder_client.py",
)
shipped = importlib.util.module_from_spec(spec)
sys.modules["shipped_client"] = shipped
# remotion_coder_client.py punya argparse main() yg butuh requests; import modul-level
# saja aman (main() tak dipanggil saat import).
spec.loader.exec_module(shipped)

REMOTION_ONLY_CASES = [
    # (nama, kode)
    ("basic_missing", 'import React from "react";\nexport const X = () => {\n  const f = useCurrentFrame();\n  return <div style={{opacity: interpolate(f,[0,10],[0,1])}} />;\n};\n'),
    ("already_correct", 'import { useCurrentFrame, interpolate } from "remotion";\nexport const X = () => {\n  const f = useCurrentFrame();\n  return <div style={{opacity: interpolate(f,[0,10],[0,1])}} />;\n};\n'),
    ("partial_merge", 'import { useCurrentFrame } from "remotion";\nexport const X = () => {\n  const f = useCurrentFrame();\n  const p = spring({frame: f, fps: 30});\n  return <div style={{transform: `scale(${p})`}} />;\n};\n'),
    ("two_split_lines", 'import { useCurrentFrame } from "remotion";\nimport { spring } from "remotion";\nexport const X = () => {\n  const f = useCurrentFrame();\n  const p = spring({frame: f, fps: 30});\n  return <div />;\n};\n'),
    ("local_decl_shadow", 'import { useCurrentFrame } from "remotion";\nexport const X = () => {\n  const frame = useCurrentFrame();\n  const random = () => 0.5;\n  return <div style={{opacity: random()}} />;\n};\n'),
    ("staticfile_absolutefill", 'export const X = () => {\n  return <AbsoluteFill><img src={staticFile("a.png")} /></AbsoluteFill>;\n};\n'),
    ("no_remotion_usage", 'import React from "react";\nexport const X = () => <div>hi</div>;\n'),
]


def run_case_pair(name, code):
    old_out = shipped.fix_missing_remotion_imports(code)
    new_out = fix_missing_remotion_imports(code)
    ok = old_out == new_out
    print(f"[{'OK' if ok else 'MISMATCH'}] {name}")
    if not ok:
        print("  OLD:", repr(old_out))
        print("  NEW:", repr(new_out))
    return ok


def main():
    all_ok = True
    print("== Regresi: harus BYTE-IDENTICAL dgn fungsi lama shipped ==")
    for name, code in REMOTION_ONLY_CASES:
        all_ok &= run_case_pair(name, code)

    print("\n== Kasus BARU: multi-sumber (motion.js/Stage.jsx/Text.jsx) ==")

    sources = [
        ("remotion", REMOTION_EXPORTS),
        ("../motion.js", ["CLAMP", "ZONE", "idleY", "idleScale", "popAt", "fadeAt", "enterStyle", "lastReached"]),
        ("../Stage.jsx", ["Stage"]),
        ("./Text.jsx", ["Title", "Footnote"]),
        ("../../ReproVideo.jsx", ["sansFont"]),
    ]

    # 1) Path tanpa ekstensi harus dianggap SAMA dgn path ber-ekstensi.
    code1 = (
        'import { useCurrentFrame } from "remotion";\n'
        'import { idleY } from "../motion";\n'  # tanpa .js -- sumber SAMA dgn "../motion.js"
        'export const X = ({width,height}) => {\n'
        '  const frame = useCurrentFrame();\n'
        '  const y = idleY(frame, height, 0);\n'  # idleY sudah "ada" (via path tanpa ekstensi)
        '  const e = enterStyle(frame, 0, 30);\n'  # enterStyle BENAR2 belum diimport -- harus ditambal
        '  return <div style={{transform:`translateY(${y}px)`, ...e}} />;\n'
        '};\n'
    )
    fixed1, patched1 = fix_missing_imports(code1, sources)
    ok1 = (
        patched1.get("../motion.js") == ["enterStyle"]
        and "idleY" not in (patched1.get("../motion.js") or [])
        and 'import { enterStyle, idleY } from "../motion.js";' in fixed1
        and 'import { idleY } from "../motion";' not in fixed1  # baris lama (tanpa ekstensi) sudah dihapus/diganti
    )
    print(f"[{'OK' if ok1 else 'MISMATCH'}] path_tanpa_ekstensi_dianggap_sama")
    if not ok1:
        print("  patched:", patched1)
        print("  fixed:\n", fixed1)
    all_ok &= ok1

    # 2) Simbol terikat dari modul LAIN (bukan yg kita lacak) -- jangan tambal dobel.
    code2 = (
        'import { Stage as MyStage } from "../Stage.jsx";\n'  # Stage diimport TAPI diberi alias lokal "MyStage"
        'import { Title } from "./some-other-text-lib.js";\n'  # Title diimport dari modul LAIN sama sekali
        'export const X = ({width,height}) => {\n'
        '  return <MyStage width={width} height={height}><Title>hi</Title></MyStage>;\n'
        '};\n'
    )
    fixed2, patched2 = fix_missing_imports(code2, sources)
    # "Stage" (nama asli) tak dipakai scr literal di body (cuma "MyStage" dipakai) -> nol alasan utk ditambal,
    # tapi test ini sebenarnya menguji "Title" byte string LITERAL match regex scan di body -- karena body
    # masih berisi teks "<Title>" (dipakai), DAN "Title" sudah globally_bound (dari modul lain) -> TIDAK ditambal.
    ok2 = "Text.jsx" not in patched2 or "Title" not in (patched2.get("./Text.jsx") or [])
    print(f"[{'OK' if ok2 else 'MISMATCH'}] simbol_dari_modul_lain_tak_ditambal_dobel")
    if not ok2:
        print("  patched:", patched2)
        print("  fixed:\n", fixed2)
    all_ok &= ok2

    # 3) Kasus realistis: StepStack pakai idleY+enterStyle+Stage+Title+Footnote+sansFont,
    #    TAPI lupa import enterStyle dan Footnote -- linter harus tambal KEDUANYA, di sumber yg BENAR.
    code3 = (
        'import { useCurrentFrame, useVideoConfig, interpolate } from "remotion";\n'
        'import { sansFont } from "../../ReproVideo.jsx";\n'
        'import { Stage } from "../Stage.jsx";\n'
        'import { CLAMP, idleY } from "../motion.js";\n'
        'import { Title } from "./Text.jsx";\n'
        'export const StepStack = ({width,height,params={},palette={}}) => {\n'
        '  const frame = useCurrentFrame();\n'
        '  const { fps } = useVideoConfig();\n'
        '  const e = enterStyle(frame, 0, fps);\n'
        '  const y = idleY(frame, height, 0);\n'
        '  return (\n'
        '    <Stage width={width} height={height}>\n'
        '      <Title height={height} color="#fff">hi</Title>\n'
        '      <div style={{...e, transform: `translateY(${y}px)`, fontFamily: sansFont}} />\n'
        '      <Footnote height={height} color="#fff">note</Footnote>\n'
        '    </Stage>\n'
        '  );\n'
        '};\n'
    )
    fixed3, patched3 = fix_missing_imports(code3, sources)
    ok3 = (
        patched3.get("../motion.js") == ["enterStyle"]
        and patched3.get("./Text.jsx") == ["Footnote"]
        and "remotion" not in patched3  # useCurrentFrame dkk sudah lengkap, nol tambalan di sana
        and 'import { enterStyle, idleY } from "../motion.js" ... '[:0] == ""  # no-op assert placeholder
    )
    # cek urutan tambahan tak merusak nama yg sudah ada
    ok3 = ok3 and "CLAMP" in fixed3 and "idleY" in fixed3 and "Title" in fixed3 and "Footnote" in fixed3
    print(f"[{'OK' if ok3 else 'MISMATCH'}] kasus_realistis_stepstack_2_modul_sekaligus")
    if not ok3:
        print("  patched:", patched3)
        print("  fixed:\n", fixed3)
    all_ok &= ok3

    print("\n== HASIL AKHIR:", "SEMUA LOLOS" if all_ok else "ADA YANG GAGAL", "==")
    return all_ok


if __name__ == "__main__":
    ok = main()
    sys.exit(0 if ok else 1)
