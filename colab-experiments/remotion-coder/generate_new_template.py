#!/usr/bin/env python3
"""Generator template Remotion baru (tool "tambah template baru" utk repo
remotion-gha-test) -- qwen2.5-coder:14b-instruct via tunnel WireGuard yg sudah
LIVE (colab-remotion-coder, lihat docs/12-wireguard-vpn.md).

BEDA dari remotion_coder_client.py (SYSTEM_PROMPT situ utk komponen ReproVideo
generik): modul ini grounding LANGSUNG dari file HIDUP di worktree repo target
saat dipanggil (bukan snapshot tertanam) -- kontrak "Cara menambah template
baru" di SCENESPEC.md, source template yg di-port, contoh portrait yg sudah
ada, + motion.js/Stage.jsx/Text.jsx/ReproVideo.jsx -- supaya kalau repo
berubah, grounding ikut berubah tanpa perlu edit script ini.

Linter: pakai multi_import_linter.fix_missing_imports() yg sudah digeneralisasi
+ diverifikasi byte-identical dgn versi shipped (test_multi_import_linter.py)."""
import re
import sys
import json
import time
import argparse
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from multi_import_linter import fix_missing_imports, REMOTION_EXPORTS

TUNNEL_URL = "http://127.0.0.1:17494/api/chat"
MODEL = "qwen2.5-coder:14b-instruct"

LOCAL_SOURCES = [
    ("remotion", REMOTION_EXPORTS),
    ("../motion.js", ["CLAMP", "ZONE", "idleY", "idleScale", "popAt", "fadeAt", "enterStyle", "lastReached"]),
    ("../Stage.jsx", ["Stage"]),
    ("./Text.jsx", ["Title", "Footnote"]),
    ("../../ReproVideo.jsx", ["sansFont"]),
]


def read(repo_root, rel_path):
    return (Path(repo_root) / rel_path).read_text()


def extract_section(md_text, header, next_header_prefix="## "):
    start = md_text.index(header)
    rest = md_text[start + len(header):]
    end = rest.find("\n" + next_header_prefix)
    return header + (rest if end < 0 else rest[:end])


def build_system_prompt(repo_root):
    scenespec = read(repo_root, "src/explainer/SCENESPEC.md")
    contract = extract_section(scenespec, "## Cara menambah template baru")
    motion_js = read(repo_root, "src/explainer/motion.js")
    stage_jsx = read(repo_root, "src/explainer/Stage.jsx")
    text_jsx = read(repo_root, "src/explainer/templates/Text.jsx")

    return f"""Anda menulis SATU komponen template Remotion (React, JSX murni) utk
repo produksi "remotion-gha-test" (pipeline explainer video). Kontrak RESMI
repo ini (disalin LANGSUNG dari src/explainer/SCENESPEC.md saat ini):

{contract}

Primitif gerak BERSAMA yang WAJIB dipakai ulang (src/explainer/motion.js),
JANGAN reinvent easing sendiri:
```js
{motion_js}
```

Wadah Stage (src/explainer/Stage.jsx) -- WAJIB bungkus isi scene dgn ini,
jangan bikin AbsoluteFill/positioning sendiri:
```js
{stage_jsx}
```

Helper teks bersama (src/explainer/templates/Text.jsx) -- pakai <Title>/<Footnote>
dari sini utk judul/catatan-kaki, jangan tulis <div> teks sendiri utk itu:
```js
{text_jsx}
```

Props komponen WAJIB persis: {{width, height, durationInFrames, params, palette, characters}}.
Panggil useCurrentFrame() sendiri di komponen (frame LOKAL ke scene sudah
dihitung otomatis oleh <Sequence> pembungkus -- jangan hitung offset manual).
Generik: NOL teks/warna/nama hardcoded, semua lewat params/palette/characters,
supaya reusable lintas job. Import HANYA dari: "remotion", "react",
"../motion.js", "../Stage.jsx", "./Text.jsx", "../../ReproVideo.jsx" (utk
sansFont) -- JANGAN import package lain.

Keluarkan HANYA kode JSX komponen (named export), tanpa penjelasan, tanpa
markdown fence."""


def strip_fences(text):
    text = text.strip()
    text = re.sub(r"^```(?:jsx|javascript|js)?\n?", "", text)
    text = re.sub(r"\n?```$", "", text)
    return text.strip() + "\n"


def generate(repo_root, task_prompt, seed=None, temperature=0.2, num_ctx=16384, timeout=180):
    system_prompt = build_system_prompt(repo_root)
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": task_prompt},
        ],
        "stream": False,
        "options": {"temperature": temperature, "num_ctx": num_ctx},
    }
    if seed is not None:
        payload["options"]["seed"] = seed

    t0 = time.time()
    resp = requests.post(TUNNEL_URL, json=payload, timeout=timeout)
    resp.raise_for_status()
    dur = time.time() - t0

    raw = strip_fences(resp.json()["message"]["content"])
    fixed, patched = fix_missing_imports(raw, LOCAL_SOURCES)
    return {
        "raw": raw,
        "fixed": fixed,
        "linter_patched": patched,
        "linter_fired": bool(patched),
        "dur_detik": round(dur, 2),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="path worktree repo remotion-gha-test")
    ap.add_argument("--prompt", required=True, help="path file berisi task prompt (user message)")
    ap.add_argument("--out", required=True, help="path file JSON output")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()

    task_prompt = Path(args.prompt).read_text()
    result = generate(args.repo, task_prompt, seed=args.seed)
    Path(args.out).write_text(json.dumps(result, indent=2))
    print(f"linter_fired={result['linter_fired']} patched={result['linter_patched']} dur={result['dur_detik']}s")
    print(f"-> {args.out}")


if __name__ == "__main__":
    main()
