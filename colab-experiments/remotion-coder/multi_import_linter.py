import re

# Generalisasi fix_missing_remotion_imports (remotion_coder_client.py) -- versi
# lama HANYA cek paket "remotion". Versi ini cek BANYAK sumber sekaligus (perlu
# utk template repo nyata: motion.js/Stage.jsx/Text.jsx/ReproVideo.jsx).
#
# Temuan advisor yg difix di sini (vs draf pertama):
# 1. Simbol yg sudah terikat lewat import LAIN (modul beda, bentuk beda --
#    default/namespace, bukan cuma named-brace) tak boleh ditambal lagi --
#    cek GLOBAL (all_bound_names) sebelum vonis "missing", bukan cuma per-sumber.
# 2. Path relatif dgn/tanpa ".js"/".jsx" dianggap sumber yg SAMA (model kadang
#    tulis "../motion" kadang "../motion.js" -- keduanya file yg sama).

def _bound_names_from_clause(clause):
    """clause = teks antara 'import' dan 'from' (termasuk {} kalau ada)."""
    names = set()
    clause = clause.strip()
    m = re.match(r"\*\s+as\s+([A-Za-z_$][\w$]*)$", clause)
    if m:
        names.add(m.group(1))
        return names
    brace_m = re.search(r"\{([^}]*)\}", clause)
    rest = clause
    if brace_m:
        inner = brace_m.group(1)
        for part in inner.split(","):
            part = part.strip()
            if not part:
                continue
            local = part.split(" as ")[-1].strip() if " as " in part else part
            names.add(local)
        rest = (clause[: brace_m.start()] + clause[brace_m.end():]).strip().strip(",").strip()
    if rest:
        names.add(rest)
    return names


ANY_IMPORT_RE = re.compile(r'import\s+([^;\n]*?)\s*from\s*[\'"][^\'"]+[\'"]\s*;?')


def all_bound_names(code_src):
    """Semua nama yg terikat lewat IMPORT APA PUN di file ini -- modul apa
    saja, named/default/namespace. Dipakai utk cegah tambal-dobel kalau model
    sudah import simbol itu dari sumber lain/bentuk lain yg tak kita lacak."""
    names = set()
    for m in ANY_IMPORT_RE.finditer(code_src):
        names |= _bound_names_from_clause(m.group(1))
    return names


def local_decl_names(src):
    pat = re.compile(r"\b(?:const|let|var|function)\s+([A-Za-z_$][\w$]*)")
    return {m.group(1) for m in pat.finditer(src)}


def _path_variants(module_path):
    base = module_path
    if base.endswith(".jsx"):
        base = base[:-4]
    elif base.endswith(".js"):
        base = base[:-3]
    return {base, base + ".js", base + ".jsx"}


def _import_re_for(module_path):
    variants = sorted(_path_variants(module_path), key=len, reverse=True)
    alt = "|".join(re.escape(v) for v in variants)
    return re.compile(r'import\s*\{([^}]*)\}\s*from\s*[\'"](?:' + alt + r')[\'"]\s*;?')


def fix_missing_imports(code_src, sources):
    """sources: list of (module_path, [known_symbol, ...]), urutan = urutan
    baris import baru ditulis. Return (kode_hasil, {module_path: [nama_ditambal]})."""
    globally_bound = all_bound_names(code_src)

    stripped = code_src
    per_source_matches = {}
    for module_path, _symbols in sources:
        pat = _import_re_for(module_path)
        matches = list(pat.finditer(stripped))
        per_source_matches[module_path] = matches
        stripped = pat.sub("", stripped)

    locally_declared = local_decl_names(stripped)

    patched = {}
    new_lines = []
    for module_path, symbols in sources:
        matches = per_source_matches[module_path]
        existing_here = set()
        for m in matches:
            existing_here |= {n.strip() for n in m.group(1).split(",") if n.strip()}

        used = set()
        for sym in symbols:
            if sym in locally_declared or sym in existing_here:
                continue
            if sym in globally_bound:
                continue  # terikat lewat import lain (modul/bentuk beda) -- jgn tambal dobel
            spat = re.compile(r"(?<![.\w])" + re.escape(sym) + r"(?![\w])")
            if spat.search(stripped):
                used.add(sym)

        missing = sorted(used)
        all_names = sorted(existing_here | set(missing))
        if missing:
            patched[module_path] = missing
        if all_names:
            new_lines.append('import { ' + ", ".join(all_names) + ' } from "' + module_path + '";')

    if not patched:
        return code_src, {}

    fixed = "\n".join(new_lines) + "\n" + stripped.lstrip("\n")
    return fixed, patched


# Daftar export resmi paket "remotion" -- SAMA PERSIS dgn REMOTION_EXPORTS di
# remotion_coder_client.py (diverifikasi thd unpkg.com/remotion@4.0.290).
REMOTION_EXPORTS = [
    "AbsoluteFill", "Sequence", "Series", "useCurrentFrame", "useVideoConfig",
    "interpolate", "interpolateColors", "spring", "measureSpring", "Easing",
    "Audio", "Video", "Img", "OffthreadVideo", "staticFile", "Loop", "Freeze",
    "random", "continueRender", "delayRender", "cancelRender", "Still",
    "Composition", "Folder", "getInputProps", "registerRoot",
]


def fix_missing_remotion_imports(code_src):
    """Wrapper tipis di atas fix_missing_imports() -- nol logika linter
    duplikat. Byte-identical dgn fungsi lama remotion_coder_client.py utk
    kasus "cuma remotion" (diverifikasi test_multi_import_linter.py)."""
    fixed, patched = fix_missing_imports(code_src, [("remotion", REMOTION_EXPORTS)])
    return fixed, patched.get("remotion", [])
