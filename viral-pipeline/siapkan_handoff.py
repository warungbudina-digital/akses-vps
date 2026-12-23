#!/usr/bin/env python3
"""Rebuild + verifikasi ZIP handoff Remotion 1 atau lebih job sampai BENAR
siap dikirim ke sesi/akun Claude lain. Jalankan tiap kali ada job baru
selesai dianalisa, SEBELUM upload manual ke RN7/Markor:

    python3 siapkan_handoff.py 35 36 37

Kenapa skrip ini perlu (bukan cuma percaya output package_remotion_handoff.py
atau status "analyzed" di dashboard):

1. package_remotion_handoff.py pakai copy_if_exists() yg diam2 skip file yg
   tak ada -- baris "OK: ..." di stdout-nya TAK membuktikan BRIEFING.md/
   job-data/analysis di dalam ZIP benar2 lengkap.
2. Rebuild ZIP di hub TAK otomatis sampai ke Gdrive/RN7 -- push_reproduction_template()
   cuma jalan sekali dari orchestrator.py pas analisa awal. Insiden 2026-12-23:
   ZIP job-34 dibangun ulang manual di hub, tapi RN7 (tempat user upload)
   masih punya versi LAMA berjam-jam sampai ketahuan lewat audit manual.
3. Sejak 2026-12-23 (insiden job-31/job-35) package_remotion_handoff.py SELALU
   menggabung main+short jadi 1 ZIP (lihat fix normalisasi "<id>-short" di
   sana) -- skrip ini memverifikasi itu ketaatan, bukan cuma asumsi, supaya
   ZIP short berdiri sendiri (yg kehilangan instruksi vertikal 9:16 + CTA
   hold scene) tak lolos terkirim lagi.
4. ✅2026-12-23 (insiden job-35 main + job-36-short): orchestrator.py membangun
   ZIP PERTAMA SEBELUM TTS/narration_realign.py sempat jalan -- props di
   dalamnya jadi tempo kasar sementara. Kalau narration_realign.py belakangan
   GAGAL (mis. ASR balik 0 subtitle_segments, job-35) atau auto-trigger TTS
   short-nya tak pernah sukses (job-36, kalah lomba budget retry 5mnt lawan
   narasi utama panjang), props di ZIP/hub TETAP tempo lama -- padahal mp3
   narasi sudah ada. Dulu skrip ini cuma cek ISI ZIP lengkap, TAK PERNAH cek
   props cocok durasi mp3 narasi sungguhan -- jadi ZIP basi begini lolos
   READY, Claude lain bangun scenespec thd frame yg salah, lalu baru ketahuan
   lewat 409 "narasi SUDAH ada tapi render akan SIA-SIA" di remotion_api.py
   /render SETELAH scenespec itu jadi. Fix: gerbang timing kini DI DALAM
   package_remotion_handoff.py sendiri (`_timing_mismatch()`, TOLERANSI SAMA
   PERSIS 0,5dtk dgn guard render) -- skrip ITU yg memutuskan nama ZIP
   job-<id>-remotion-handoff-DRAFT-<ts>.zip vs ...-<ts>.zip biasa (tanpa
   DRAFT), skrip INI cuma membaca hasilnya (nama file), bukan menghitung
   ulang. ZIP DRAFT TETAP di-push ke Gdrive/RN7 (menggantikan ZIP lama yg
   tak berlabel) supaya siapa pun yg intip RN7 langsung lihat peringatannya
   (banner di BRIEFING.md-nya sendiri) -- bukan ditahan diam-diam, itu balik
   lagi ke insiden "analyzed tapi hilang di RN7" yg sudah pernah kejadian.

Alur per job: rebuild -> buka ZIP & cek isi -> push ke Gdrive raw-template/
(+ hapus ZIP basi di sana) -> jalankan rn7-template-sync.sh -> cek RN7 benar2
sudah dapat file identik -> cetak READY atau NOT READY + alasan konkret.

Exit code 0 kalau SEMUA job READY, 1 kalau ada yg NOT READY (cocok dipakai di
script lain / cron kalau nanti mau).
"""
import json
import subprocess
import sys
import zipfile
from pathlib import Path

REPRO_BASE = Path.home() / "akses-vps/viral-pipeline/reproductions"
HANDOFF_SCRIPT = Path.home() / "akses-vps/viral-pipeline/package_remotion_handoff.py"
SYNC_SCRIPT = Path.home() / "akses-vps/backup/rn7-template-sync.sh"
GFOOTAGE_ROOT = "gfootage:raw-template/"
ADB_CONTAINER = "tool-appium-appium-1"
ADB_SERIAL = "10.66.66.6:5555"


def sh(cmd, timeout=180):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        # ✅2026-12-23: dulu TimeoutExpired tak ditangkap -- 1 job yg macet
        # (mis. rn7-template-sync.sh nunggu adb lambat/RN7 layar mati, lihat
        # feedback_rn7_adb_push_screen_off_throttle.md) bikin SELURUH skrip
        # crash via traceback mentah, job2 lain yg belum diproses jg ikut
        # nol hasil -- padahal harusnya cuma job itu NOT READY.
        return subprocess.CompletedProcess(cmd, 124, stdout=(e.stdout or ""),
                                            stderr=f"timeout {timeout}s")


def rebuild(job_id, tanpa_narasi=False):
    """Panggil package_remotion_handoff.py (subprocess, BUKAN import -- sama
    pola orchestrator.py, isolasi proses) -- skrip ITU yg memutuskan DRAFT vs
    final (lihat _timing_mismatch() di sana), di sini cuma baca hasilnya dari
    nama file + baris "DRAFT reason: ..." di stdout, nol hitung ulang."""
    repro_dir = REPRO_BASE / f"job-{job_id}"
    if not repro_dir.is_dir():
        return None, False, [], f"folder {repro_dir} tak ada"
    cmd = ["python3", str(HANDOFF_SCRIPT), job_id, "--dest", str(repro_dir)]
    if tanpa_narasi:
        cmd.append("--tanpa-narasi")
    r = sh(cmd)
    if r.returncode != 0:
        return None, False, [], f"rebuild gagal: {(r.stderr or r.stdout).strip()[:300]}"
    zips = sorted(repro_dir.glob(f"job-{job_id}-remotion-handoff-*.zip"))
    if len(zips) != 1:
        return None, False, [], f"rebuild selesai tapi jumlah ZIP != 1 ({len(zips)} ditemukan): {[z.name for z in zips]}"
    zip_path = zips[0]
    is_draft = "-DRAFT-" in zip_path.name
    draft_reasons = [ln.split("DRAFT reason:", 1)[1].strip()
                      for ln in r.stdout.splitlines() if "DRAFT reason:" in ln]
    return zip_path, is_draft, draft_reasons, None


def verify_zip(job_id, zip_path):
    problems = []
    repro_dir = REPRO_BASE / f"job-{job_id}"
    has_short_on_disk = (repro_dir / f"job-{job_id}-short.ir.json").is_file()
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        root = names[0].split("/")[0] if names else ""

        def has(suffix):
            return f"{root}/{suffix}" in names

        def read(suffix):
            return zf.read(f"{root}/{suffix}").decode("utf-8", "replace")

        if not has("BRIEFING.md"):
            return ["BRIEFING.md tak ada di ZIP (rebuild rusak total)"]
        briefing = read("BRIEFING.md")

        if not has("house-style.md"):
            problems.append("house-style.md tak ada di ZIP")

        for req in [f"analysis/job-{job_id}.ir.json", f"analysis/job-{job_id}.srt",
                    f"analysis/job-{job_id}.story-script.md"]:
            if not has(req):
                problems.append(f"{req} tak ada di ZIP (analisa mentah hilang)")

        if not any(n.startswith(f"{root}/job-data/job-{job_id}.remotion-") for n in names):
            problems.append(f"job-data/job-{job_id}.remotion-*.json tak ada (props hilang total)")

        if not any(n.startswith(f"{root}/remotion-project/src/") for n in names):
            problems.append("remotion-project/src/ kosong -- repo template tak ikut ter-archive")

        sec11 = "## 11." in briefing
        if has_short_on_disk and not sec11:
            problems.append(
                f"job-{job_id}-short.ir.json ADA di hub tapi BRIEFING.md tak ada §11 "
                "-- cek bug normalisasi -short di package_remotion_handoff.py"
            )
        if sec11 and not has_short_on_disk:
            problems.append(f"BRIEFING.md ada §11 padahal job-{job_id}-short.ir.json tak ada di hub -- tak konsisten")

        if has_short_on_disk:
            for req in [f"analysis/job-{job_id}-short.ir.json", f"analysis/job-{job_id}-short.story-script.md"]:
                if not has(req):
                    problems.append(f"{req} tak ada di ZIP (analisa short hilang)")
            raw_short = f"job-data/job-{job_id}-short.remotion-props.json.RAW-STRUCTURAL-ONLY"
            w = h = None
            if has(raw_short):
                try:
                    short_props = json.loads(read(raw_short))
                    w, h = short_props.get("width"), short_props.get("height")
                except Exception:
                    pass
            if w is None or h is None:
                problems.append("tak bisa baca width/height short dari RAW-STRUCTURAL-ONLY (cek manual)")
            elif not (h > w):
                problems.append(f"short width={w} height={h} -- BUKAN vertikal (height harus > width)")
    return problems


def _clean_remote(remote, prefix, keep_name):
    r = sh(["rclone", "lsf", remote, "--include", f"{prefix}*.zip"])
    if r.returncode != 0:
        return
    for name in r.stdout.splitlines():
        name = name.strip()
        if not name or name == keep_name or name.endswith("/"):
            continue
        if not (name.startswith(prefix) and name.endswith(".zip")):
            continue
        sh(["rclone", "deletefile", remote + name])


def sync_to_rn7(job_id, zip_path):
    remote = f"{GFOOTAGE_ROOT}job-{job_id}/"
    r = sh(["rclone", "copy", str(zip_path), remote])
    if r.returncode != 0:
        return f"push ke Gdrive gagal: {(r.stderr or r.stdout).strip()[:300]}"
    _clean_remote(remote, f"job-{job_id}-remotion-handoff-", zip_path.name)
    _clean_remote(remote, f"job-{job_id}-short-remotion-handoff-", None)

    r3 = sh(["bash", str(SYNC_SCRIPT)], timeout=100)
    if r3.returncode != 0:
        return f"rn7-template-sync.sh gagal (rc={r3.returncode}): {(r3.stderr or r3.stdout).strip()[:300]}"

    r4 = sh(["docker", "exec", "-i", ADB_CONTAINER, "adb", "-s", ADB_SERIAL, "shell",
             f"ls -la /sdcard/Documents/markor/raw-template/job-{job_id}/*.zip"], timeout=25)
    out = (r4.stdout or "").strip()
    if zip_path.name not in out:
        return f"RN7 BELUM dapat ZIP baru -- isi raw-template/job-{job_id}/ sekarang: {out[:300] or '(kosong/gagal baca)'}"
    return None


def main():
    args = sys.argv[1:]
    tanpa_narasi = "--tanpa-narasi" in args
    job_ids = [a for a in args if a != "--tanpa-narasi"]
    if not job_ids:
        sys.exit("pemakaian: siapkan_handoff.py [--tanpa-narasi] <job_id> [<job_id> ...]")
    overall_ok = True
    for job_id in job_ids:
        print(f"\n=== job-{job_id} ===")
        zip_path, is_draft, draft_reasons, err = rebuild(job_id, tanpa_narasi=tanpa_narasi)
        if err:
            print(f"NOT READY: {err}")
            overall_ok = False
            continue
        problems = verify_zip(job_id, zip_path)
        if problems:
            # isi rusak -- JANGAN push, ZIP begini tak berguna di RN7 jg
            print(f"NOT READY ({zip_path.name}):")
            for p in problems:
                print(f"  - {p}")
            overall_ok = False
            continue
        # Push TETAP jalan meski DRAFT -- menggantikan ZIP lama yg tak
        # berlabel di RN7/Gdrive dgn yg sudah jelas peringatannya (banner di
        # BRIEFING.md-nya), bukan ditahan diam2 (lihat insiden "analyzed tapi
        # hilang di RN7" di project_rn7_markor_gdrive_sync.md).
        sync_err = sync_to_rn7(job_id, zip_path)
        if sync_err:
            print(f"NOT READY (isi ZIP OK, tapi distribusi gagal): {sync_err}")
            overall_ok = False
            continue
        if is_draft:
            print(f"NOT READY -- DRAFT ({zip_path.name}), sudah di-push ke RN7 dgn label DRAFT:")
            for r in draft_reasons:
                print(f"  - {r}")
            overall_ok = False
            continue
        print(f"READY: {zip_path.name} -- isi lengkap + sudah sampai di RN7 "
              f"Documents/markor/raw-template/job-{job_id}/")
    sys.exit(0 if overall_ok else 1)


if __name__ == "__main__":
    main()
