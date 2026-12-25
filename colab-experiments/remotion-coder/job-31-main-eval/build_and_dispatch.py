#!/usr/bin/env python3
"""Bangun props.json (+scenespec.json opsional) utk 1 uji render job-31 MAIN,
lalu dispatch via gh workflow run. Reuse data caption REAL (timebase TTS baru,
bukan timebase story-script lama) dari RAW-STRUCTURAL-ONLY job-31 asli."""
import json
import gzip
import base64
import subprocess
import sys
import uuid

ZD = "/tmp/claude-1001/s/649008492196/scratchpad/job31_handoff/job-31-remotion-handoff-20261221T135812Z"
RAW = json.load(open(ZD + "/job-data/job-31.remotion-props.json.RAW-STRUCTURAL-ONLY"))


def slice_captions(lo, hi):
    return [c for c in RAW["captions"] if lo <= c["from_frame"] < hi]


def gz_b64(obj):
    return base64.b64encode(gzip.compress(json.dumps(obj).encode())).decode()


def build_props(frame_lo, frame_hi):
    props = {
        "fps": RAW["fps"],
        "width": RAW["width"],
        "height": RAW["height"],
        "total_frames": RAW["total_frames"],
        "captions": slice_captions(frame_lo, frame_hi),
        "__frameRange": [frame_lo, frame_hi - 1],
    }
    return props


PALETTE = {"bg": "#0F172A", "text": "#FFFFFF", "ok": "#22C55E", "bad": "#F97316", "highlight": "#FACC15"}


def dispatch(job_id, frame_lo, frame_hi, scene):
    props = build_props(frame_lo, frame_hi)
    scenespec = {"palette": PALETTE, "scenes": [scene]}
    nonce = uuid.uuid4().hex[:8]
    cmd = [
        "gh", "workflow", "run", "render-repro.yml",
        "--ref", "eval/job31-main-templates-test",
        "-f", f"props_gz_b64={gz_b64(props)}",
        "-f", f"job_id={job_id}",
        "-f", f"nonce={nonce}",
        "-f", f"scenespec_gz_b64={gz_b64(scenespec)}",
    ]
    r = subprocess.run(cmd, cwd="/home/warungbudina/akses-vps/backup/remotion-gha-test",
                        capture_output=True, text=True)
    print("dispatch", job_id, "nonce", nonce, "rc", r.returncode, r.stdout, r.stderr)
    return nonce


SCENES = {
    "confirm-gate-v2": {
        "from_frame": 6900, "duration_frames": 450, "template": "confirm-gate-v2",
        "params": {
            "question": "Ingin dilanjutkan secara otomatis menggunakan platform Higgsfield?",
            "confirmLabel": "Setuju", "confirmAt": 262,
            "processingLabel": "Memproses...",
        },
    },
    "confirm-gate-v3": {
        "from_frame": 6900, "duration_frames": 450, "template": "confirm-gate-v3",
        "params": {
            "question": "Ingin dilanjutkan secara otomatis menggunakan platform Higgsfield?",
            "confirmLabel": "Setuju", "confirmAt": 262,
            "processingLabel": "Memproses...",
        },
    },
    "variant-gallery-v2": {
        "from_frame": 17450, "duration_frames": 530, "template": "variant-gallery-v2",
        "params": {
            "sourceLabel": "1 Prompt Poster Motivasi",
            "variants": [
                {"label": "Golden Retriever", "at": 100},
                {"label": "Border Collie", "at": 180},
                {"label": "French Bulldog", "at": 260},
            ],
            "footnote": "Satu koleksi tercipta tanpa menggambar manual",
        },
    },
    "variant-gallery-v3": {
        "from_frame": 17450, "duration_frames": 530, "template": "variant-gallery-v3",
        "params": {
            "sourceLabel": "1 Prompt Poster Motivasi",
            "variants": [
                {"label": "Golden Retriever", "at": 100},
                {"label": "Border Collie", "at": 180},
                {"label": "French Bulldog", "at": 260},
            ],
            "footnote": "Satu koleksi tercipta tanpa menggambar manual",
        },
    },
}

if __name__ == "__main__":
    key = sys.argv[1]
    scene = SCENES[key]
    lo, hi = scene["from_frame"] - 50, scene["from_frame"] + scene["duration_frames"] + 50
    nonce = dispatch(key, lo, hi, scene)
    print(f"FRAME_RANGE={lo},{hi-1} NONCE={nonce}")
