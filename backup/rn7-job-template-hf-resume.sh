#!/usr/bin/env bash
# rn7-job-template-hf-resume.sh — RESUME dari rn7-job-template-hf-backup.sh yang
# macet (hang ~75 menit di tengah upload_file, lihat log lama
# rn7-jobtemplate-hf-backup.log + diagnosis di memori project_rn7_vn_video_hf_archive.md).
#
# BEDA dari skrip asli:
#   - TIDAK rm -rf staging -- pakai staging YANG SUDAH ADA (4 video + 286
#     raw-template + 11 job-template + 27 Thumbnail, hasil tarik sebelumnya).
#   - TIDAK pull ulang apa pun dari RN7.
#   - Skip file yang SUDAH ada di repo (cek list_repo_tree, ukuran cocok).
#   - Upload via create_commit BATCH per (source,job) -- bukan 1 request per
#     file -- jauh lebih sedikit round-trip HTTP, lebih tahan macet.
#   - Video diupload LEBIH DULU, 1 commit per video, diverifikasi size-nya
#     lewat list_repo_tree SEBELUM lanjut ke video berikutnya; file lokal
#     dihapus SETELAH diverifikasi (disk cuma 1,4GB bebas, perlu dibebaskan
#     bertahap).
#   - HF_HUB_DISABLE_XET=1 -- backend Xet diduga penyebab hang (thread upload
#     stuck futex_wait >1 jam, nol error di log, 1 koneksi TCP ESTABLISHED
#     tanpa data mengalir -- ciri koneksi mati diam2 di jalur WireGuard/NAT).
#   - python3 -u + HF_HUB_DISABLE_PROGRESS_BARS=1 -- log lama penuh noise
#     progress-bar ter-buffer yg menyembunyikan baris "GAGAL"/error asli.
#
# Aturan kurasi (dedup/exclude) SAMA PERSIS dgn skrip asli -- lihat komentar
# di rn7-job-template-hf-backup.sh.
#
# DIPANGGIL MANUAL via `!`. Idempoten: aman diulang kalau macet lagi.
set -uo pipefail

REPO_ID="claw810/rn7-vn-video-archive"
REPO_TYPE="dataset"
TOKEN_FILE="$HOME/.config/huggingface/claw810_write_token.txt"
PY="$HOME/akses-vps/backup/.venv-hf/bin/python3"
STAGE_DIR="$HOME/rn7-jobtemplate-hf-staging"
LOG="$HOME/rn7-jobtemplate-hf-resume.log"
LOCK="$HOME/.rn7-jobtemplate-hf-backup.lock"

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" | tee -a "$LOG"; }

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "Sudah ada proses rn7-job-template-hf-backup/-resume lain yang jalan -- batal." >&2
  exit 1
fi

if [ ! -d "$STAGE_DIR" ]; then log "FATAL: staging tak ada: $STAGE_DIR (run asli belum pernah tar?)"; exit 1; fi
if [ ! -f "$TOKEN_FILE" ]; then log "FATAL: token tak ada: $TOKEN_FILE"; exit 1; fi
if [ ! -x "$PY" ]; then log "FATAL: venv python tak ada: $PY"; exit 1; fi

log "=== MULAI RESUME: staging='$STAGE_DIR' -> $REPO_ID ==="

HF_HUB_DISABLE_XET=1 HF_HUB_DISABLE_PROGRESS_BARS=1 "$PY" -u - "$TOKEN_FILE" "$REPO_ID" "$REPO_TYPE" "$STAGE_DIR" >>"$LOG" 2>&1 <<'PYEOF'
import os, re, sys, time
from huggingface_hub import HfApi, CommitOperationAdd

token_file, repo_id, repo_type, stage_dir = sys.argv[1:5]
api = HfApi(token=open(token_file).read().strip())

def p(*a):
    print(*a, flush=True)

# --- 1. daftar file yg SUDAH ada di repo (path -> size), buat skip/resume ---
existing = {}
for info in api.list_repo_tree(repo_id=repo_id, repo_type=repo_type, recursive=True):
    size = getattr(info, "size", None)
    if size is not None:
        existing[info.path] = size
p(f"repo sudah punya {len(existing)} file (termasuk 9 video lama + .gitattributes).")

# --- 2. upload VIDEO dulu, satu-satu, verifikasi tiap selesai, hapus lokal ---
videos_dir = os.path.join(stage_dir, "videos")
video_local = {}
if os.path.isdir(videos_dir):
    for fn in sorted(os.listdir(videos_dir)):
        m = re.search(r"job-(\d+)", fn)
        if not m:
            continue
        job_num = m.group(1)
        video_local[f"job-{job_num}/job-{job_num}.mp4"] = os.path.join(videos_dir, fn)

for path_in_repo, local_path in video_local.items():
    local_size = os.path.getsize(local_path)
    if existing.get(path_in_repo) == local_size:
        p(f"SKIP video {path_in_repo} (sudah ada, ukuran cocok).")
        if os.path.exists(local_path):
            os.remove(local_path)
        continue
    p(f"upload video {path_in_repo} ({local_size} byte)...")
    t0 = time.time()
    try:
        api.create_commit(
            repo_id=repo_id,
            repo_type=repo_type,
            operations=[CommitOperationAdd(path_in_repo=path_in_repo, path_or_fileobj=local_path)],
            commit_message=f"arsip video: {path_in_repo}",
        )
    except Exception as e:
        p(f"GAGAL upload video {path_in_repo}: {e}")
        continue
    p(f"  commit video {path_in_repo} selesai ({time.time()-t0:.0f}s), verifikasi...")
    job_folder = path_in_repo.split("/")[0]
    verified = False
    for info in api.list_repo_tree(repo_id=repo_id, repo_type=repo_type, recursive=True, path_in_repo=job_folder):
        if info.path == path_in_repo and getattr(info, "size", None) == local_size:
            verified = True
            break
    if verified:
        p(f"  OK terverifikasi: {path_in_repo}")
        existing[path_in_repo] = local_size
        os.remove(local_path)
    else:
        p(f"  WARN: {path_in_repo} ter-commit tapi GAGAL diverifikasi ukurannya -- file lokal TAK dihapus, cek manual.")

# --- 3. kurasi raw-template/job-template/Thumbnail (aturan sama persis) ---
EXCLUDE_SUBDIRS = {
    ("raw-template", "job-20", "manual"),
    ("raw-template", "job-25", "remotion"),
    ("raw-template", "job-26", "remotion"),
}
EXCLUDE_EXACT = {
    ("raw-template", "job-21", "job-21.scenespec.json"),
    ("raw-template", "job-22", "job-22.scenespec.json"),
}
TS_RE = re.compile(r"(\d{8}T\d{6}Z)\.zip$")
SOURCE_LABEL = {"raw-template": "raw-template", "job-template": "job-template", "Thumbnail": "thumbnail"}

ok = skip_curated = skip_existing = fail = 0

for source in ("raw-template", "job-template", "Thumbnail"):
    base = os.path.join(stage_dir, source)
    if not os.path.isdir(base):
        continue
    for job in sorted(os.listdir(base)):
        job_dir = os.path.join(base, job)
        if not os.path.isdir(job_dir):
            continue

        all_files = []
        for root, dirs, files in os.walk(job_dir):
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, job_dir)
                all_files.append(rel)

        zips_by_dir = {}
        for rel in all_files:
            d = os.path.dirname(rel)
            fn = os.path.basename(rel)
            m = TS_RE.search(fn)
            if m:
                zips_by_dir.setdefault(d, []).append((m.group(1), rel))
        drop_old_zip = set()
        for d, items in zips_by_dir.items():
            items.sort(key=lambda x: x[0])
            for ts, rel in items[:-1]:
                drop_old_zip.add(rel)

        job_ops = []
        job_upload_paths = []
        for rel in all_files:
            fn = os.path.basename(rel)
            top_subdir = rel.split(os.sep)[0] if os.sep in rel else None
            if (source, job, top_subdir) in EXCLUDE_SUBDIRS:
                skip_curated += 1
                continue
            if fn.endswith(".bak"):
                skip_curated += 1
                continue
            if rel in drop_old_zip:
                skip_curated += 1
                continue
            if (source, job, rel) in EXCLUDE_EXACT:
                skip_curated += 1
                continue

            local_path = os.path.join(job_dir, rel)
            rel_clean = re.sub(r"\(\d+\)(\.\w+)$", r"\1", rel)
            path_in_repo = f"{job}/{SOURCE_LABEL[source]}/{rel_clean}"

            if existing.get(path_in_repo) == os.path.getsize(local_path):
                skip_existing += 1
                continue

            job_ops.append(CommitOperationAdd(path_in_repo=path_in_repo, path_or_fileobj=local_path))
            job_upload_paths.append(path_in_repo)

        if not job_ops:
            continue

        p(f"commit batch {source}/{job}: {len(job_ops)} file...")
        t0 = time.time()
        try:
            api.create_commit(
                repo_id=repo_id,
                repo_type=repo_type,
                operations=job_ops,
                commit_message=f"arsip {source}: {job} ({len(job_ops)} file)",
            )
            ok += len(job_ops)
            p(f"  OK {source}/{job} ({len(job_ops)} file, {time.time()-t0:.0f}s): {job_upload_paths}")
        except Exception as e:
            fail += len(job_ops)
            p(f"  GAGAL batch {source}/{job}: {e}")

p(f"=== SELESAI kurasi: OK={ok} SKIP_curated={skip_curated} SKIP_existing={skip_existing} FAIL={fail} ===")

# --- 4. README (idempoten, overwrite aman) ---
readme = """# rn7-vn-video-archive

Arsip video VN Pro + data pipeline (job-template/raw-template) dari RN7, per job.

## Struktur
- `job-N/job-N.mp4` -- video hasil export VN Pro (kalau sudah ada).
- `job-N/raw-template/...` -- blueprint analisa (ir.json, srt, story-script.md,
  vn-blueprint.json, vn-recipe.md, cutlist.txt, broll*.json, remotion-props.json,
  tts/ narasi, remotion-handoff zip TERBARU SAJA).
- `job-N/job-template/...` -- scenespec hasil VN Pro (json atau zip handoff).
- `job-N/thumbnail/...` -- thumbnail (jpeg/png) + caption media sosialnya.

## Dikurasi, bukan mentah
File berikut SENGAJA DIKECUALIKAN (bukan hilang -- sumber asli tetap di
RN7 Markor + sync Gdrive):
- Semua `*.bak` (snapshot pra-edit, sudah ada versi final non-`.bak`).
- Versi `*-remotion-handoff-*.zip` / `*-scenespec-handoff.zip` yang LEBIH LAMA
  dari versi ber-timestamp terbaru di folder yang sama (zip = bundle lengkap
  source Remotion + data job, versi lama = snapshot proses sebelumnya).
- `job-20/manual/`, `job-25/remotion/`, `job-26/remotion/` -- diverifikasi via
  sha256: isinya identik dengan snapshot pra-narasi (`.bak`), draft usang.
- Duplikat byte-identik `scenespec.json` antara `raw-template/` dan
  `job-template/` pada job-21 dan job-22 -- disimpan sekali saja (di
  `job-template/`).
"""
try:
    api.upload_file(
        path_or_fileobj=readme.encode(),
        path_in_repo="README.md",
        repo_id=repo_id,
        repo_type=repo_type,
        commit_message="docs: README struktur + aturan kurasi",
    )
    p("OK README.md")
except Exception as e:
    p(f"GAGAL upload README: {e}")
PYEOF

log "=== resume python selesai (lihat log di atas utk detail) ==="
exit 0
