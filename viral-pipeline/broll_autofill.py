#!/usr/bin/env python3
"""
broll_autofill.py — otomasi penuh "resolve b-roll" (permintaan user 14/12,
gantinya proses manual yg dipakai utk job-20/21/22): generate query
content-aware via Gemini (broll_query_gemini.py) -> refresh plan Pexels/
Pixabay dgn query itu -> tandai provenance jujur (query_source="gemini-auto",
LIHAT broll_resolve.py count_reviewed()/count_gemini_auto()) -> resolve jadi
<job>.broll.json (broll_resolve.py).

Idempoten thd timing: kalau dipanggil SEBELUM narasi TTS/step-4b (kasus
normal, dipanggil dari orchestrator.py fetch_and_push_footage() tepat
sesudah dry-run plan), broll.json tertulis di frame-space ASLI (timing video
sumber) -- narration_realign.py (step 4b) YANG SUDAH ADA otomatis
rescale-nya nanti bareng phases[] saat narasi jadi, NOL kerja tambahan di
sini. Kalau dipanggil SESUDAH step 4b sudah jalan (kasus "telat", mis.
job-24 14/12 -- narasi + 4b selesai duluan sebelum broll pernah di-resolve),
fungsi ini DETEKSI backup `.remotion-props.json.pre-narration-*.bak`
terbaru & rescale broll.json sendiri dari situ, supaya 1 kode yg sama aman
dipanggil kapan pun (lihat advisor: "one code path covers both").

Pemakaian:
  python3 broll_autofill.py <repro_dir>/job-N

Best-effort PENUH: kegagalan di tiap tahap (Gemini gagal, plan tak ada,
resolve gagal) dicatat ke stderr & lanjut sebisanya -- TAK PERNAH exit != 0
kecuali job_base dasarnya invalid, sama kontrak dgn broll_resolve.py.
"""
import glob
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PEXELS_FETCH = os.path.join(HERE, "pexels_fetch.py")
PIXABAY_FETCH = os.path.join(HERE, "pixabay_fetch.py")
QUERY_GEMINI = os.path.join(HERE, "broll_query_gemini.py")
BROLL_RESOLVE = os.path.join(HERE, "broll_resolve.py")
FETCH_TIMEOUT = int(os.getenv("FOOTAGE_TIMEOUT", "600"))


def log(*a):
    print("[broll_autofill]", *a, file=sys.stderr, flush=True)


def _read_json(path, default=None):
    if not os.path.isfile(path):
        return default
    try:
        return json.load(open(path))
    except Exception:
        return default


def stamp_query_source(plan_path, queries, source="gemini-auto"):
    """Tandai tiap fase yg query-nya BARU SAJA di-refresh pakai `queries`
    (dict int->str) dgn query_source jujur -- query_is_override SUDAH True
    (ditulis pexels_fetch.py/pixabay_fetch.py sendiri krn --queries-file),
    sini cuma TAMBAH metadata provenance, nol mutasi field lain."""
    d = _read_json(plan_path)
    if not d:
        return
    changed = False
    for p in d.get("phases", []):
        if p.get("i") in queries:
            p["query_source"] = source
            changed = True
    if changed:
        json.dump(d, open(plan_path, "w"), ensure_ascii=False, indent=2)


def refresh_plans_with_queries(job_base, queries_path):
    """Jalankan ULANG pexels_fetch.py/pixabay_fetch.py --dry-run dgn
    --queries-file supaya plan (file + link klip) BENAR mencari pakai query
    baru, bukan cuma timpa teks `query` di JSON lama (itu akan JADI
    kandidat klip LAMA yg tak nyambung dgn query baru -- lihat advisor)."""
    blueprint = job_base + ".vn-blueprint.json"
    if not os.path.isfile(blueprint):
        log(f"blueprint {blueprint} tak ada, lewati refresh")
        return []
    refreshed = []
    for name, script in (("pexels", PEXELS_FETCH), ("pixabay", PIXABAY_FETCH)):
        plan_path = f"{job_base}.{name}-plan.json"
        r = subprocess.run(
            ["python3", script, blueprint, "--dry-run", "--queries-file", queries_path],
            capture_output=True, text=True, timeout=FETCH_TIMEOUT)
        if r.returncode == 0 and os.path.isfile(plan_path):
            refreshed.append(plan_path)
        else:
            log(f"refresh {name} gagal (rc={r.returncode}), plan lama dipakai apa adanya:",
                (r.stderr or r.stdout or "").strip()[-200:])
    return refreshed


def rescale_if_late(job_dir, jid):
    """Kasus 'telat' (step 4b sudah jalan sebelum broll pernah ada) --
    deteksi backup remotion-props.json.pre-narration-*.bak TERBARU, rescale
    broll.json yg baru di-resolve dari frame-space situ ke frame-space
    remotion-props.json SEKARANG. No-op (return False) kalau tak ada backup
    (kasus normal: broll resolve SEBELUM step 4b, sudah benar di frame-space
    asli, narration_realign.py yg nanti rescale)."""
    props_path = os.path.join(job_dir, f"{jid}.remotion-props.json")
    broll_path = os.path.join(job_dir, f"{jid}.broll.json")
    baks = sorted(glob.glob(os.path.join(job_dir, f"{jid}.remotion-props.json.pre-narration-*.bak")))
    if not baks or not os.path.isfile(props_path) or not os.path.isfile(broll_path):
        return False
    old_props = _read_json(baks[-1])
    new_props = _read_json(props_path)
    if not old_props or not new_props:
        return False
    old_tf = old_props.get("total_frames") or 0
    new_tf = new_props.get("total_frames") or 0
    if not old_tf or not new_tf or old_tf == new_tf:
        return False
    sys.path.insert(0, HERE)
    import narration_realign  # reuse rescale_entries(), nol duplikasi logika
    d = _read_json(broll_path)
    entries = d.get("broll", []) if isinstance(d, dict) else d
    ratio = new_tf / old_tf
    rescaled = narration_realign.rescale_entries(entries, ratio, new_tf)
    out = {"broll": rescaled}
    if isinstance(d, dict) and "query_review" in d:
        out["query_review"] = d["query_review"]
    json.dump(out, open(broll_path, "w"), ensure_ascii=False, indent=2)
    log(f"telat terdeteksi (4b sudah jalan) -- broll.json di-rescale {old_tf}->{new_tf} frame "
        f"(backup acuan: {os.path.basename(baks[-1])})")
    return True


def main():
    if len(sys.argv) != 2:
        print("pemakaian: broll_autofill.py <repro_dir>/job-N", file=sys.stderr)
        return 2
    job_base = sys.argv[1].rstrip("/")
    job_dir = os.path.dirname(job_base)
    m = re.search(r"(job-\d+)$", job_base)
    if not m:
        print(f"job_base tak dikenal: {job_base}", file=sys.stderr)
        return 2
    jid = m.group(1)

    plan = _read_json(job_base + ".pexels-plan.json") or _read_json(job_base + ".pixabay-plan.json")
    if not plan:
        log("tak ada plan dry-run (pexels/pixabay-plan.json) -- jalankan fetch_and_push_footage() dulu")
        return 0
    n_phases = plan.get("n_phases") or len(plan.get("phases", []))
    if not n_phases:
        log("n_phases 0, tak ada yg bisa di-autofill")
        return 0

    queries_path = job_base + ".broll-queries.json"
    r = subprocess.run(["python3", QUERY_GEMINI, job_base, "--n-phases", str(n_phases),
                         "--out", queries_path], capture_output=True, text=True, timeout=90)
    log((r.stdout or r.stderr or "").strip().splitlines()[-1] if (r.stdout or r.stderr) else "(nol output query_gemini)")
    queries = {int(k): v for k, v in (_read_json(queries_path) or {}).items()}

    if queries:
        refresh_plans_with_queries(job_base, queries_path)
        stamp_query_source(job_base + ".pexels-plan.json", queries)
        stamp_query_source(job_base + ".pixabay-plan.json", queries)
    else:
        log("nol query Gemini dihasilkan -- lanjut resolve pakai plan generik lama apa adanya")

    broll_out = job_base + ".broll.json"
    r = subprocess.run(["python3", BROLL_RESOLVE, job_base, "--out", broll_out],
                        capture_output=True, text=True, timeout=FETCH_TIMEOUT)
    for ln in (r.stderr or "").splitlines():  # broll_resolve.py log() -> stderr (make_log)
        log(ln)
    if r.returncode != 0 or not os.path.isfile(broll_out):
        log(f"broll_resolve.py gagal (rc={r.returncode})")
        return 0

    rescale_if_late(job_dir, jid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
