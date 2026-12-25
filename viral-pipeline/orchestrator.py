#!/usr/bin/env python3
"""orchestrator.py — pipeline video viral ON-DEMAND (jalan di akses-vps).

Kuras antrean `media.video_ingest` (DB-VPS). Per job:
  claim (FOR UPDATE SKIP LOCKED) -> download di DB-VPS (yt-dlp, cookies per platform)
  -> stream video DB-VPS->.50 via pipe (TAK mendarat di disk akses-vps)
  -> POST /analyze di .50 -> tulis media.video_analysis (+category, JSON dollar-quote)
  -> status 'analyzed' -> [best-effort: reproduksi VN + footage stok + RAW
  footage Gdrive, lihat split_and_push_raw()] -> hapus video 2 sisi.
Gagal di langkah mana pun -> status 'pending' (retry) / 'dead' (habis) + last_error.

(2026-10-17) Sejak job 'analyzed': video sumber (TANPA audio) + audio-only +
1 thumbnail ditarik balik DB-VPS->hub, diproses & di-push ke Gdrive -- lihat
split_and_push_raw(). BEDA dari gfootage:RAW-VIDEO/ (stok Pexels/Pixabay,
Jalur C, kini dipensiunkan -> lihat §RAW-VIDEO di bawah) dan gfootage:
VN-exports/ (hasil edit SIAP-PUBLISH, dipakai premiere_pipeline.py).

(2026-10-31, revisi besar permintaan user) Folder gfootage:raw-footage/ TIDAK
lagi dipakai jalur ini -- direpurpose user jadi raw-template/ (isi: copy
reproductions/, dasar manual utk bangun konten, bukan ditulis orchestrator).
Jalur 1 skrg CUMA ekstrak audio -> MP3 (video.mkv+thumbnail DIBUANG, tak lagi
berguna krn tujuan akhir "reproduksi" = bangun ulang pakai stok+VN-editor,
bukan re-pakai video asli) -> push flat ke gfootage:audio-template/<judul
[url]>.mp3 (bukan lagi 1 folder per job isi 3 file -- skrg 1 file per job).
Link ditulis balik ke media.video_ingest.raw_footage_folder (nama kolom
dipertahankan apa adanya, isinya kini path file mp3).
RAW-VIDEO sendiri (Jalur C, push_raw_footage.py) dipensiunkan dari Gdrive --
target baru = RN7 lokal (adb push, gabung folder Movies/Seal/), lihat
push_raw_footage.py & footage-index-refresh.sh.

Prasyarat runtime: user aktifkan .50 + analyzer healthy (bring-up-analyzer.sh);
DB-VPS reachable; cookies+yt-dlp+deno di DB-VPS ~/viral-pipeline/.
Env: MAX_JOBS=N (0=kuras semua, default 0).
"""
import subprocess, json, sys, os, shlex, re, time
import urllib.request, urllib.error

DBVPS       = "db-vps"                    # host alias ssh (akses-vps -> DB-VPS)
C50_SOCK    = "/tmp/c50.sock"
C50         = "warungbudina@10.66.66.50"
DBVPS_TOOLS = "~/viral-pipeline"          # yt-dlp, deno, {yt,fb,ig}-cookies.txt
DBVPS_WORK  = "~/viral-pipeline/work"
C50_INPUT   = "~/tool-analisa-video/data/input"
ANALYZER    = "http://127.0.0.1:9021"
COOKIES     = {"youtube":"yt-cookies.txt", "facebook":"fb-cookies.txt", "instagram":"ig-cookies.txt"}
MAX_JOBS    = int(os.getenv("MAX_JOBS", "0"))
ANALYZE_TIMEOUT = int(os.getenv("ANALYZE_TIMEOUT", "7200"))  # detik; pipeline PENUH (ASR+semantic+scene/motion/face)
# video panjang (cth 55mnt) bisa >20mnt total -- 1200s lama TERBUKTI motong
# paksa /analyze sebelum selesai (job#24, 11/11: 3x rc=28 curl timeout, 0x
# benar2 gagal krn mutu). 7200s (2 jam) = jaring aman generous, worker
# single-thread/flock jadi tak ada downside nunggu lebih lama kalau memang
# perlu -- lihat memori project_viral_analyzer.md.
# (2026-08-28) opsi 3 permintaan user: sambungkan ir_to_vn.py ke drain
# otomatis, supaya tiap analisa SEKALIAN hasilkan cetak-biru reproduksi VN
# (termasuk .story-script.md, WAJIB per SOP lama -- lihat memori
# feedback_ir_to_vn_story_script) TANPA langkah manual lagi.
IR_TO_VN    = os.path.expanduser("~/viral-pipeline/ir_to_vn.py")   # jalan LOKAL di akses-vps
# (2026-11-29, permintaan user) sekalian hasilkan <job>.remotion-props.json
# tiap job analyzed -- dulu CUMA dibuat manual per permintaan (lihat plan
# nifty-launching-hamming.md v2), jadi job-1/job-2 nyata kehilangan file ini
# padahal analisa sukses. Taruh FLAT di outdir yg sama (bukan subfolder
# remotion/ -- itu punya remotion_api.py sendiri utk audit-trail submission),
# supaya ikut APA ADANYA ke raw-template/ (Gdrive maydualapan + RN7 via
# rn7-template-sync.sh) bareng vn-blueprint.json/cutlist.txt/dll -- user review
# & edit manual dulu di sana, baru tempel ke input_remotion.html.
IR_TO_REMOTION = os.path.expanduser("~/viral-pipeline/ir_to_remotion.py")
# (2026-11-30, permintaan user) tiap job analyzed SEKALIAN hasilkan 1 ZIP
# "handoff" (repo remotion-gha-test + data job ini + briefing) -- dasar
# diserahkan ke AI lain (akun terpisah) utk revisi/rekonstruksi scene yg
# belum ditemplate. ZIP ditaruh LANGSUNG di outdir (reproductions/job-<id>/)
# via --dest, SEBELUM push_reproduction_template() -- supaya ikut APA ADANYA
# ke raw-template/ (Gdrive -> RN7 Markor, jalur sama persis file lain di
# outdir ini), bukan jalur kirim terpisah.
HANDOFF_SCRIPT = os.path.expanduser("~/akses-vps/viral-pipeline/package_remotion_handoff.py")
REPRO_DIR   = os.path.expanduser("~/viral-pipeline/reproductions")  # <dir>/job-<id>/job-<id>.*
# (2026-08-29) Jalur C permintaan user: sekalian sumber-kan footage stok
# MENTAH (Pexels+Pixabay, per babak) & kirim ke Gdrive raw -- bahan siap
# diedit manual bebas (BEDA dari build_reproduction() di atas, yg bikin
# cetak-biru edit OTOMATIS/VN-HP). Lihat memori project_viral_analyzer.md.
PEXELS_FETCH     = os.path.expanduser("~/viral-pipeline/pexels_fetch.py")
PIXABAY_FETCH    = os.path.expanduser("~/viral-pipeline/pixabay_fetch.py")
PUSH_RAW_FOOTAGE = os.path.expanduser("~/viral-pipeline/push_raw_footage.py")
BROLL_AUTOFILL   = os.path.expanduser("~/viral-pipeline/broll_autofill.py")
FOOTAGE_TIMEOUT  = int(os.getenv("FOOTAGE_TIMEOUT", "600"))  # detik/skrip; jaringan-bound (unduh+upload)
# (2026-08-28) celah #3 audit otomatisasi: job yg gagal permanen ('dead' stlh
# max_attempts habis) dulu diam total di DB, tak ada yg tahu kecuali cek
# manual -- beda dgn wake-orchestrator.sh yg SELALU notify Telegram. Fix:
# reuse helper yg sama (send-telegram.sh, no-op anggun kalau kredensial
# belum diisi -- lihat isi skrip itu).
TELEGRAM_SCRIPT = os.path.expanduser("~/akses-vps/backup/send-telegram.sh")
# (2026-10-17) permintaan user: simpan bahan MENTAH sumber Tier-2 ke Gdrive
# gfootage: -- TERPISAH dari RAW-VIDEO (stok Pexels/Pixabay, Jalur C) dan
# VN-exports (hasil edit SIAP-PUBLISH). Proses jalan LOKAL di hub (bukan
# DB-VPS/.50 -- keduanya nol ffmpeg+kredensial gfootage, lihat audit 17/10).
# (2026-10-19) konsolidasi -- SATU folder per job. (2026-10-31, DIBATALKAN
# oleh revisi di bawah) permintaan user: raw-footage/ direpurpose jadi
# raw-template/ (manual, isi reproductions/) -- jalur ini pindah target ke
# audio-template/, CUMA audio, flat 1 file per job (bukan 1 folder/3 file).
GFOOTAGE_ROOT = "gfootage:audio-template/"
# (2026-11-03, permintaan user) raw-template/ dulu "manual, bukan ditulis
# orchestrator" (lihat komentar revisi 31/10 di atas) -- job-1/5/6/7/8/9
# sampai di sana lewat salin TANGAN (nol jejak di bash_history/git, terbukti
# saat audit). User minta diotomatiskan: tiap job sukses, folder
# reproductions/job-<id>/ (9 berkas ir_to_vn.py) di-push APA ADANYA ke sini.
GFOOTAGE_TEMPLATE_ROOT = "gfootage:raw-template/"
RAW_WORKDIR = os.path.expanduser("~/viral-pipeline/raw-work")
RAW_MIN_DISK_MB = 500  # lindungi disk hub (pernah 93% penuh, lihat social-trend-cron.sh)
# (2026-12-15, permintaan user) picu generate suara OTOMATIS begitu .srt
# landed di raw-template -- nol revisi manual lagi di inputsrt.html. Reuse
# servis viral-tts-api.service yg SUDAH jalan (BIND/PORT/TOKEN_FILE SAMA
# PERSIS tts_api.py, jangan duplikasi logic cleaning/chunking/cache/push
# RN7/4b-realign -- cuma panggil HTTP spt inputsrt.html tanpa jeda revisi).
TTS_API_BASE = "http://172.19.0.1:8101"
DASHBOARD_TOKEN_FILE = os.path.expanduser("~/.config/viral-dashboard/credentials.env")
# ✅2026-12-21: tts_api.py cuma proses 1 job SEKALIGUS (_busy lock GLOBAL di situ)
# -- short selalu dicoba SETELAH main, jadi hampir pasti 409 "sedang diproses"
# kalau langsung dicoba. Retry dgn jeda (bukan nyerah di percobaan pertama)
# supaya short TETAP dapat giliran otomatis begitu main selesai.
# ✅2026-12-23 (insiden job-36, akar DIDUGA dari durasi -- "nol jejak di
# viral-drain.log saat ini" krn log itu di-cap 400 baris & sudah kerotasi
# lewat, BUKAN bukti tts_api.py tak nge-log; job-31/34/35 di log YG MASIH ADA
# justru menunjukkan retry 409 DICATAT normal): anggaran lama cuma ~5 menit
# (15*20dtk), narasi UTAMA job-36 sendiri (16.210 char/15 chunk) makan ~8
# menit lewat tts-status.json -- kalau retry short mulai brengan main & habis
# SEBELUM main selesai, short tak pernah ketrigger. Naikkan ke anggaran
# ~40 menit (cukup utk narasi terpanjang yg pernah terlihat + marjin) -- loop
# retry keluar SECEPATNYA begitu lock bebas, jadi menaikkan RETRIES tak
# menambah waktu tunggu kalau sukses lebih awal, cuma menaikkan batas atas.
# Juga dipakai utk MAIN (dulu 0 retry -- 1x 409 krn job lain masih diproses
# tts_api lsg nyerah, main tak pernah dicoba lagi sama sekali).
AUTO_TTS_BUSY_WAIT_SEC = 20
AUTO_TTS_BUSY_RETRIES = 120  # 120*20dtk = anggaran tunggu ~40 menit

def sh(args, inp=None, timeout=None):
    return subprocess.run(args, input=inp, capture_output=True, text=True, timeout=timeout)

def sh_safe(args, timeout=None):
    """sh() tapi TAK PERNAH raise (TimeoutExpired dkk ditangkap) -- dipakai
    langkah best-effort PASCA-job-sukses (build_reproduction, fetch_and_push_
    footage). Tanpa ini, subprocess.run(timeout=...) yg raise TimeoutExpired
    lolos ke except umum di main() -> fail_job() keliru menimpa status job
    yg SEBENARNYA sudah 'analyzed' -- celah yg ditemukan 2026-08-29 saat
    nambah langkah footage baru, sekalian difix di build_reproduction()."""
    try:
        return sh(args, timeout=timeout)
    except Exception as e:
        return subprocess.CompletedProcess(args, -1, "", f"exception: {e!r}")

def ssh_db(cmd, timeout=None):
    return sh(["ssh", DBVPS, cmd], timeout=timeout)

def ssh_c50(cmd, timeout=None):
    return sh(["ssh", "-o", f"ControlPath={C50_SOCK}", "-p", "22", C50, cmd], timeout=timeout)

def psql(sql, timeout=30):
    return ssh_db(f"sudo -n -u postgres psql -d scraper -tAF'|' -v ON_ERROR_STOP=1 -c {shlex.quote(sql)}", timeout=timeout)

def log(*a):
    print("[orch]", *a, flush=True)

def notify(msg):
    # best-effort, TAK PERNAH boleh gagalkan drain kalau Telegram/jaringan
    # bermasalah -- notifikasi ini pelengkap, bukan jalur kritis pipeline.
    # Hasil TETAP dilog (bukan cuma diam) supaya kegagalan kirim (mis.
    # kredensial belum diisi / API error) ketahuan dari log, bukan asumsi
    # "pasti terkirim" begitu saja.
    try:
        r = sh([TELEGRAM_SCRIPT, msg], timeout=15)
        if r.returncode == 0:
            log("  notify Telegram terkirim.")
        else:
            log("  (notify Telegram gagal, rc=%s):" % r.returncode, (r.stderr or r.stdout or "").strip()[:150])
    except Exception as e:
        log("  (notify Telegram gagal, exception):", repr(e)[:150])

def preflight():
    r = ssh_c50(f"curl -sf {ANALYZER}/healthz", timeout=20)
    if r.returncode != 0 or '"ok":true' not in r.stdout:
        log("ABORT: analyzer .50 tak healthy. Aktifkan .50 + jalankan bring-up-analyzer.sh dulu.")
        log("  ", (r.stdout or r.stderr).strip()[:200]); sys.exit(1)
    log("analyzer .50 healthy:", r.stdout.strip())
    r = psql("select 1")
    if r.returncode != 0 or r.stdout.strip() != "1":
        log("ABORT: DB-VPS tak terjangkau:", r.stderr.strip()[:200]); sys.exit(1)
    r = ssh_db(f"cd {DBVPS_TOOLS} && ls yt-dlp deno yt-cookies.txt fb-cookies.txt ig-cookies.txt >/dev/null 2>&1 && echo ok || echo MISSING")
    if r.stdout.strip() != "ok":
        log("ABORT: tools/cookies DB-VPS tak lengkap di", DBVPS_TOOLS); sys.exit(1)
    log("DB-VPS + tools OK.")

CLAIM_SQL = ("UPDATE media.video_ingest SET status='processing', claimed_at=now(), "
             "attempts=attempts+1, updated_at=now() WHERE id = ("
             "SELECT id FROM media.video_ingest WHERE status='pending' AND attempts < max_attempts "
             "ORDER BY priority DESC, created_at FOR UPDATE SKIP LOCKED LIMIT 1) "
             "RETURNING json_build_object('id',id,'category',category,"
             "'platform',coalesce(platform,''),'url',source_url,'language',language,'views',views,"
             "'notes',user_notes)::text;")

def claim():
    r = psql(CLAIM_SQL)
    if r.returncode != 0:
        log("claim error:", r.stderr.strip()[:200]); return None
    for ln in r.stdout.splitlines():          # lewati tag perintah psql spt "UPDATE 0"
        ln = ln.strip()
        if ln.startswith("{"):                # baris job = JSON object (aman escaping)
            j = json.loads(ln)
            # language: NULL di DB (job lama/tak disebut) -> None -> analyze()
            # TAK kirim key itu ke /analyze -> analyzer pakai default env-nya
            # sendiri, payload IDENTIK perilaku sebelum fitur ini ada.
            return {"id": int(j["id"]), "category": j["category"],
                    "platform": j["platform"], "url": j["url"], "language": j.get("language"),
                    "views": j.get("views"), "notes": j.get("notes")}
    return None

def fail_job(job, err):
    jid = job["id"]
    e = err.replace("'", "''")[:1000]
    # RETURNING status -> tahu di request YANG SAMA apakah job ini baru saja
    # mati permanen (dead) atau masih akan di-retry (pending), tanpa query
    # tambahan.
    r = psql("UPDATE media.video_ingest SET status = CASE WHEN attempts >= max_attempts THEN 'dead' "
             f"ELSE 'pending' END, last_error='{e}', updated_at=now() WHERE id={jid} RETURNING status;")
    # (2026-08-28) ketahuan live-test: stdout psql BUKAN cuma nilai RETURNING
    # ("dead"/"pending") -- ada baris tag perintah menyusul ("UPDATE 1"), jadi
    # 'pending\nUPDATE 1\n'. .strip() polos TAK PERNAH match persis "dead" --
    # notify() akibatnya tak pernah terpicu (bug diam, ketahuan krn ada log
    # eksplisit di notify() sendiri, bukan krn ada error). Ambil baris
    # PERTAMA saja, pola sama spt claim() yg sudah lama tahu soal ini.
    lines = (r.stdout or "").strip().splitlines()
    status = lines[0].strip() if lines else ""
    if status == "dead":
        notify(f"⚠️ viral-pipeline: job #{jid} MATI PERMANEN (habis retry) -- "
               f"{job.get('platform','?')}/{job.get('category','?')} {job.get('url','')[:200]}\n"
               f"Error terakhir: {err[:300]}")

def download(job):
    jid, url = job["id"], job["url"]
    # ✅2026-12-21 (permintaan user): upload lokal lewat dashboard_api.py
    # (/api/upload/chunk+complete) -- file sudah mendarat di DB-VPS sbg
    # work/upload-<session>.ext SEBELUM job ini sempat di-claim (finalize_upload()
    # jalan SEBELUM insert DB), jadi di sini TINGGAL hardlink ke konvensi
    # job-{jid}.ext yg dipakai SELURUH fungsi hilir (fetch_title/stream_to_c50/
    # split_and_push_raw/cleanup -- nol satu pun perlu tahu soal "upload").
    # HARDLINK (bukan copy/move) SENGAJA: cleanup() hapus work/job-{jid}.* di
    # TIAP kegagalan (pola retry utk job URL biasa = download ulang gratis) --
    # kalau upload di-rename/copy abis lalu dihapus pas gagal, file ASLINYA
    # (satu-satunya salinan!) ikut lenyap, retry jadi mustahil selamanya.
    if job["platform"] == "upload":
        session = url[len("upload://"):] if url.startswith("upload://") else ""
        if not session:
            return None, f"url upload tak valid: {url!r}"
        cmd = (f"cd {DBVPS_TOOLS} && mkdir -p work && "
               f"src=$(ls work/upload-{shlex.quote(session)}.* 2>/dev/null | grep -v '\\.info\\.json$' | "
               f"grep -v '\\.meta$' | grep -v '\\.part$' | head -1); "
               f'[ -n "$src" ] || exit 7; '
               f'ext="${{src##*.}}"; '
               f"ln -f \"$src\" work/job-{jid}.$ext && "
               f"{{ ln -f work/upload-{shlex.quote(session)}.info.json work/job-{jid}.info.json 2>/dev/null || true; }} && "
               f"echo work/job-{jid}.$ext")
        r = ssh_db(cmd, timeout=30)
        if r.returncode != 0 or not r.stdout.strip():
            return None, f"upload tak ketemu di DB-VPS (session={session}, exit={r.returncode})"
        return r.stdout.strip().splitlines()[-1], None
    cookie = COOKIES.get(job["platform"])
    if not cookie:
        return None, f"platform tak didukung: {job['platform']}"
    # --write-info-json (2026-10-17): sidecar job-<id>.info.json berisi 'title'
    # asli -- dipakai nama file raw-footage Gdrive (fetch_title()). Filter file
    # hasil WAJIB buang .info.json juga (bukan cuma .log), krn urut alfabet
    # ".info.json" < ".mp4" -- tanpa itu `head -1` salah ambil sidecar JSON,
    # bukan video, sbg "path video".
    cmd = (f"cd {DBVPS_TOOLS} && mkdir -p work && rm -f work/job-{jid}.* && "
           f'PATH="$PWD:$PATH" ./yt-dlp --cookies {cookie} --no-playlist --write-info-json '
           f"-o 'work/job-{jid}.%(ext)s' {shlex.quote(url)} >work/job-{jid}.log 2>&1 && "
           f"ls work/job-{jid}.* | grep -v '\\.log$' | grep -v '\\.info\\.json$' | head -1")
    r = ssh_db(cmd, timeout=600)
    if r.returncode != 0 or not r.stdout.strip():
        tail = ssh_db(f"tail -3 {DBVPS_WORK}/job-{jid}.log 2>/dev/null").stdout.strip()
        return None, f"download gagal: {tail[:400]}"
    return r.stdout.strip().splitlines()[-1], None   # path relatif (work/job-<id>.ext)


def fetch_title(job, dbvps_relpath):
    """Judul ASLI + nama channel/uploader ASLI video (sidecar .info.json yg
    ditulis yt-dlp di download()) -- balikkan (title, source_name). title utk
    nama file raw-footage Gdrive; source_name (field 'channel', fallback
    'uploader') diteruskan ke build_reproduction() -> ir_to_vn.py --source-name
    utk atribusi pihak-ketiga yg jelas di rewrite Gemini (permintaan user
    13/12: sebagian besar sumber = kanal berita spt Forbes/Kompas TV, lihat
    [[project_gemini_rewrite_caption]]). Best-effort PENUH: gagal baca/parse ->
    ("", "") (safe_name() punya fallback 'untitled', ir_to_vn.py fallback
    framing generik), TAK PERNAH menggagalkan job -- keduanya cuma kosmetik/
    bantu, bukan data kritis."""
    info_path = re.sub(r"\.[^.]+$", ".info.json", dbvps_relpath)
    try:
        r = ssh_db(f"cd {DBVPS_TOOLS} && cat {shlex.quote(info_path)} 2>/dev/null", timeout=15)
        if r.returncode == 0 and r.stdout.strip():
            info = json.loads(r.stdout)
            title = info.get("title") or ""
            source_name = info.get("channel") or info.get("uploader") or ""
            return title, source_name
    except Exception:
        pass
    return "", ""

def stream_to_c50(job, dbvps_relpath):
    jid = job["id"]
    ext = dbvps_relpath.rsplit(".", 1)[-1]
    dest = f"{C50_INPUT}/job-{jid}.{ext}"
    # cd dulu (tilde tanpa kutip -> expand), lalu cat path relatif (aman dikutip)
    p1 = subprocess.Popen(["ssh", DBVPS, f"cd {DBVPS_TOOLS} && cat {shlex.quote(dbvps_relpath)}"], stdout=subprocess.PIPE)
    p2 = subprocess.Popen(["ssh", "-o", f"ControlPath={C50_SOCK}", "-p", "22", C50,
                           f"mkdir -p {C50_INPUT} && cat > {dest}"], stdin=p1.stdout)
    p1.stdout.close(); p2.communicate(); p1.wait()
    if p1.returncode != 0 or p2.returncode != 0:
        return None, "stream DB-VPS->.50 gagal"
    return f"/data/input/job-{jid}.{ext}", None       # path DI DALAM container analyzer

def analyze(container_path, language=None):
    body = {"video_path": container_path}
    if language:                      # None/'' -> key DIHILANGKAN, bukan dikirim kosong
        body["language"] = language   # (payload job lama/tak-disebut identik persis sebelum fitur ini)
    payload = json.dumps(body)
    cmd = (f"curl -s --max-time {ANALYZE_TIMEOUT} -X POST {ANALYZER}/analyze "
           f"-H 'Content-Type: application/json' -d {shlex.quote(payload)}")
    r = ssh_c50(cmd, timeout=ANALYZE_TIMEOUT + 60)
    if r.returncode != 0:
        return None, f"curl analyze gagal (rc={r.returncode}): {(r.stderr or r.stdout).strip()[:200]}"
    try:
        data = json.loads(r.stdout)
    except Exception:
        return None, f"respons bukan JSON: {r.stdout[:200]}"
    if "analysis" not in data or data.get("status") not in ("ok", "deterministic_only"):
        return None, f"analisa gagal: {json.dumps(data)[:300]}"
    return data, None

def write_result(job, data):
    jid = job["id"]
    ver = str(data.get("analyzer_version", "0.1.0")).replace("'", "''")[:32]
    aj  = json.dumps(data["analysis"], separators=(",", ":"))   # minified, satu baris
    sql = (
        "INSERT INTO media.video_analysis (ingest_id, category, platform, source_url, analyzer_ver, analysis)\n"
        f"SELECT id, category, platform, source_url, '{ver}', $vaj${aj}$vaj$::jsonb\n"
        f"FROM media.video_ingest WHERE id={jid};\n"
        f"UPDATE media.video_ingest SET status='analyzed', analyzed_at=now(), updated_at=now() WHERE id={jid};\n"
    )
    subprocess.run(["ssh", DBVPS, f"cat > /tmp/vaj-{jid}.sql"], input=sql, text=True)
    r = ssh_db(f"sudo -n -u postgres psql -d scraper -v ON_ERROR_STOP=1 -f /tmp/vaj-{jid}.sql; rc=$?; rm -f /tmp/vaj-{jid}.sql; exit $rc", timeout=30)
    if r.returncode != 0:
        return f"tulis hasil gagal: {r.stderr.strip()[:300]}"
    return None

def build_reproduction(job, analysis, cpath=None, source_name=None):
    """Panggil ir_to_vn.py LOKAL (akses-vps) supaya tiap job SEKALIAN
    hasilkan cetak-biru reproduksi VN (.srt/.vn-blueprint.json/.cutlist.txt/
    .vn-recipe.md/.segments.json/.story-script.md) -- bukan cuma tersimpan
    di DB. Best-effort: job SUDAH 'analyzed' di DB sebelum fungsi ini
    dipanggil (lihat main()) -- kalau ir_to_vn.py gagal (mis. IR versi lama
    kurang field), itu TAK BOLEH menggagalkan job yg sudah sukses, cuma
    log peringatan & job kehilangan bonus reproduksi kali ini saja.

    cpath (path video DI .50, lihat stream_to_c50()) diteruskan sbg
    --rescore-video-path SUPAYA ir_to_vn.py bisa rescore highlighted_word thd
    subtitle hasil rewrite Gemini SELAMA video masih ada -- cleanup() (hapus
    video dari .50) baru dipanggil main() SETELAH fungsi ini, jadi video
    dijamin masih ada saat ir_to_vn.py jalan.

    source_name (dari fetch_title(), channel/uploader yt-dlp -- mis. 'Forbes',
    'Kompas TV') diteruskan sbg --source-name KALAU terisi, supaya rewrite
    Gemini di ir_to_vn.py bisa atribusi pihak-ketiga yg jelas (permintaan
    user 13/12, lihat [[project_gemini_rewrite_caption]]). Kosong = argumen
    dilewati sama sekali (ir_to_vn.py fallback framing generik sendiri)."""
    jid = job["id"]
    outdir = os.path.join(REPRO_DIR, f"job-{jid}")
    base = os.path.join(outdir, f"job-{jid}")
    try:
        os.makedirs(outdir, exist_ok=True)
        with open(base + ".ir.json", "w", encoding="utf-8") as f:
            json.dump(analysis, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f"  (build_reproduction: gagal tulis IR lokal, dilewati):", repr(e)[:150])
        return None, False
    # timeout dulu 60dtk (era ir_to_vn.py murni lokal, nol network). Sejak
    # rewrite_segments_gemini() ditambah (2026-12-05) -- beberapa panggilan
    # Gemini sekuensial + sleep(1.5) antar batch -- 60dtk ketat utk video
    # panjang (394 segmen/10 batch nyata makan 41dtk, batch yg SUKSES lebih
    # lambat drpd yg gagal-cepat spt diuji). Kalau timeout disini, ir_to_vn.py
    # DIBUNUH TOTAL -> seluruh reproduksi (bukan cuma rewrite) ikut hilang,
    # bukan cuma fallback per-batch yg dimaksud desainnya -- jauh lebih mahal
    # drpd telat 1-2 menit. Naik ke 600dtk spt preseden operasi berat lain
    # di file ini (restore DB-VPS, pull_from_dbvps). rescore_keywords() (2026-
    # 12-09) sendiri dibatasi RESCORE_TIMEOUT=300dtk di ir_to_vn.py, < separuh
    # anggaran ini -- Gemini+tulis-file msh kebagian waktu kalau .50 lambat.
    cmd = ["python3", IR_TO_VN, base + ".ir.json", "--out", base]
    if cpath:
        cmd += ["--rescore-video-path", cpath]
    # (2026-12-13, permintaan user) step "3b": audio sumber Inggris -> rewrite
    # Gemini SEKALIGUS terjemahkan ke Indonesia (1 panggilan, lihat
    # rewrite_segments_gemini(target_lang=...) di ir_to_vn.py), supaya .srt/
    # story-script.md/remotion-props.json pertama job ini JADI Indonesia dari
    # awal -- bukan nunggu tambal manual pasca-TTS spt job-21/22/23. Gerbang
    # KETAT (==, bukan truthy): language None/''/'auto'/'id' semua TAK memicu
    # ini, cuma 'en' persis spt dipilih di kolom "Bahasa audio" input.html.
    if job.get("language") == "en":
        cmd += ["--translate-to", "id"]
    if source_name:
        cmd += ["--source-name", source_name]
    r = sh_safe(cmd, timeout=600)
    if r.returncode != 0:
        log(f"  (ir_to_vn.py gagal utk job {jid}, analisa TETAP tersimpan di DB, cuma bonus reproduksi dilewati):",
            (r.stderr or r.stdout or "").strip()[:250])
        return None, False
    # ringkasan rewrite Gemini (stdout ir_to_vn.py) dibuang begitu saja kalau
    # cuma dicek saat GAGAL -- padahal batch gagal-sebagian itu NORMAL (lihat
    # project_gemini_rewrite_caption.md) dan operator perlu tahu rasionya
    # tiap job, bukan cuma pas semua gagal total.
    # TIAP baris (bukan cuma yg pertama) -- job EN punya 2 baris mungkin:
    # ringkasan rewrite+terjemahan, DAN (kalau ada kelompok gagal) baris
    # PERINGATAN KERAS terpisah -- yg kedua itu TAK BOLEH tenggelam diam,
    # beda dari kegagalan rewrite same-language yg memang "normal".
    gemini_lines = [ln for ln in (r.stdout or "").splitlines() if ln.startswith("gemini rewrite:")]
    for gemini_line in gemini_lines:
        log(f"  {gemini_line}")
    log(f"  reproduksi VN (story-script + blueprint) tersimpan: {outdir}/")
    # ✅2026-12-24: marker ir_to_vn.py (lihat translate_incomplete_path di
    # situ) -- caller (main()) WAJIB cek ini SEBELUM trigger_auto_tts(),
    # supaya job dgn terjemahan tak lengkap TAK diam² lanjut ke TTS/render
    # (akar insiden job-35/36/37 "SEMUA SUKSES" palsu).
    translate_incomplete = os.path.isfile(base + ".translate-incomplete.json")
    return outdir, translate_incomplete

def build_remotion_props(job, outdir):
    """(2026-11-29) Sibling build_reproduction() -- panggil ir_to_remotion.py
    LOKAL supaya tiap job SEKALIAN hasilkan job-<id>.remotion-props.json di
    outdir yg sama (flat, bareng vn-blueprint.json dkk), SEBELUM
    push_reproduction_template() menyalin outdir ke raw-template/. Best-effort
    PENUH sama pola build_reproduction(): job sudah 'analyzed', ir_to_remotion.py
    gagal (mis. IR versi lama) TAK BOLEH menggagalkan job, cuma log & job
    kehilangan bonus props kali ini."""
    jid = job["id"]
    base = os.path.join(outdir, f"job-{jid}")
    if not os.path.isfile(base + ".ir.json"):
        log(f"  (build_remotion_props: {base}.ir.json tak ada, dilewati)")
        return
    r = sh_safe(["python3", IR_TO_REMOTION, base + ".ir.json", "--out", base], timeout=60)
    if r.returncode != 0:
        log(f"  (ir_to_remotion.py gagal utk job {jid}, dilewati):",
            (r.stderr or r.stdout or "").strip()[:250])
        return
    log(f"  remotion-props tersimpan: {base}.remotion-props.json")

    # ✅2026-12-21: short <90dtk (job-{jid}-short.ir.json, lihat ir_to_vn.py
    # pick_short_window()) -- SAMA jalur, cuma basename beda, jadi props
    # vertikal (width/height dipaksa 1080x1920 di ir_to_vn.py) ikut terbentuk
    # di outdir yg sama. Best-effort PENUH -- nol short utk job ini = nol-nya
    # ir.json, dilewati senyap, TAK PERNAH gagalkan job.
    short_base = os.path.join(outdir, f"job-{jid}-short")
    if os.path.isfile(short_base + ".ir.json"):
        r2 = sh_safe(["python3", IR_TO_REMOTION, short_base + ".ir.json", "--out", short_base], timeout=60)
        if r2.returncode != 0:
            log(f"  (ir_to_remotion.py gagal utk short job {jid}, dilewati):",
                (r2.stderr or r2.stdout or "").strip()[:250])
        else:
            log(f"  remotion-props SHORT tersimpan: {short_base}.remotion-props.json")

def build_remotion_handoff(job, outdir):
    """(2026-11-30) Sibling build_remotion_props() -- bungkus outdir INI (+
    copy repo remotion-gha-test terbaru dari ~/akses-vps/backup/, + house-style
    rules + briefing) jadi 1 ZIP via package_remotion_handoff.py --dest outdir,
    supaya ZIP ikut APA ADANYA ke raw-template/ oleh push_reproduction_template()
    tepat sesudah fungsi ini (bukan jalur kirim terpisah). Best-effort PENUH
    sama pola build_remotion_props(): job sudah 'analyzed', kegagalan di sini
    (repo backup tak ketemu, python exception, dll) TAK PERNAH menggagalkan
    job -- job cuma kehilangan bonus ZIP kali ini."""
    jid = job["id"]
    base = os.path.join(outdir, f"job-{jid}")
    if not os.path.isfile(base + ".ir.json"):
        log(f"  (remotion-handoff: {base}.ir.json tak ada, dilewati)")
        return
    # timeout 180 (bukan 60) -- (v4) sejak package_remotion_handoff.py juga
    # fetch SFX dari Freesound (sfx_fetch.ensure_cached), job PERTAMA yg
    # butuh kategori baru perlu waktu jaringan nyata; cache-hit tetap cepat.
    r = sh_safe(["python3", HANDOFF_SCRIPT, str(jid), "--dest", outdir], timeout=180)
    if r.returncode != 0:
        log(f"  (remotion-handoff gagal utk job {jid}, dilewati):",
            (r.stderr or r.stdout or "").strip()[:250])
        return
    log("  remotion-handoff ZIP:", (r.stdout or "").strip().splitlines()[-1][:150] if r.stdout else "(ok)")

_CAT_LABEL = {"viral_video": "Viral", "menuju_viral_video": "Menuju Viral"}

def write_title_md(job, outdir):
    """(2026-11-17, permintaan user) Title.md ringkas per job di folder
    reproductions/job-<id>/ -- link URL + kriteria viral/menuju-viral + views
    (manual, dari enqueue.py --views / dashboard) + catatan. Best-effort
    PENUH sama pola build_reproduction(): kegagalan tulis file TAK PERNAH
    gagalkan job. Catatan = user_notes APA ADANYA, persis yg diisi user saat
    input URL (dashboard input.html field "Catatan", atau kosong kalau lewat
    enqueue.py CLI yg tak punya field itu) -- BUKAN diisi belakangan, krn
    user_notes sudah terisi SEBELUM job ini dianalisa (ditulis saat enqueue,
    bukan saat review)."""
    views = job.get("views")
    notes = (job.get("notes") or "").strip()
    md = (
        f"# Job #{job['id']} -- {job.get('platform','?')}\n\n"
        f"- **URL:** {job['url']}\n"
        f"- **Kriteria:** {_CAT_LABEL.get(job['category'], job['category'])}\n"
        f"- **Views:** {views if views is not None else '-'}\n"
        f"- **Catatan:** {notes if notes else '-'}\n"
    )
    try:
        with open(os.path.join(outdir, "Title.md"), "w", encoding="utf-8") as f:
            f.write(md)
    except Exception as e:
        log(f"  (write_title_md: gagal tulis, dilewati):", repr(e)[:150])

def push_reproduction_template(job, outdir):
    """(2026-11-03, permintaan user, otomatisasi langkah manual) Push folder
    reproductions/job-<id>/ (10 berkas: .ir.json/.srt/.vn-blueprint.json/
    .cutlist.txt/.vn-recipe.md/.segments.json/.story-script.md/.pexels-plan.json/
    .pixabay-plan.json/Title.md dari build_reproduction()+fetch_and_push_footage()+
    write_title_md()) APA ADANYA ke gfootage:raw-template/job-<id>/ -- "template" = cetak-biru
    reproduksi siap dipakai manual (beda dari audio-template/ yg cuma MP3
    bank-suara, dan dari RN7 Movies/Seal/ yg klip stok mentah). Best-effort
    PENUH sama persis pola build_reproduction()/fetch_and_push_footage()/
    split_and_push_raw(): job SUDAH 'analyzed' di DB sebelum dipanggil,
    kegagalan di sini (rclone/exception apa pun) TAK PERNAH menggagalkan job
    -- fungsi ini TAK PERNAH raise ke pemanggil.

    (2026-11-04) Sejak fetch_and_push_footage() jadi --dry-run permanen,
    .pexels-plan.json/.pixabay-plan.json yg ikut terpush ke sini bisa tanpa
    local_path (fase status "planned", belum diunduh) -- harmless, plan tetap
    berguna sbg referensi query utk manual_fetch_api.py."""
    jid = job["id"]
    if not outdir or not os.path.isdir(outdir):
        log(f"  (raw-template: {outdir} tak ada, dilewati)")
        return
    remote = f"{GFOOTAGE_TEMPLATE_ROOT}job-{jid}/"
    try:
        r = subprocess.run(["rclone", "copy", outdir, remote],
                           capture_output=True, text=True, timeout=180)
        if r.returncode == 0:
            log(f"  raw-template -> {remote}")
            _cleanup_stale_remote_zips(jid, outdir, remote)
        else:
            log("  (raw-template: rclone copy gagal):", (r.stderr or r.stdout or "").strip()[:200])
    except Exception as e:
        log("  (raw-template: exception, dilewati):", repr(e)[:200])


def _cleanup_stale_remote_zips(jid, outdir, remote):
    """(2026-12-19, permintaan user) Hapus ZIP handoff LAMA di Gdrive raw-template/
    stlh rebuild (TTS/narration_realign/dll) -- rclone copy di atas ADDITIVE ONLY,
    jadi ZIP basi numpuk selamanya di Gdrive (dan ikut ke RN7 via rn7-template-sync.sh)
    kalau tak dibersihkan eksplisit di sini. SENGAJA tak pakai `rclone sync` utk
    seluruh folder (itu akan ikut menghapus PROMPT-UNTUK-CLAUDE-LAIN.txt yg diupload
    terpisah manual, bukan dari outdir ini) -- cuma file job-<id>-remotion-handoff-*.zip
    yg disentuh. local_zips harus PERSIS 1 (hasil package_remotion_handoff.py barusan)
    sebelum berani hapus apa pun remote; kalau 0/>1, jangan tebak, biarkan manual."""
    try:
        local_zips = [n for n in os.listdir(outdir)
                      if n.startswith(f"job-{jid}-remotion-handoff-") and n.endswith(".zip")]
        if len(local_zips) != 1:
            return
        keep = local_zips[0]
        r = subprocess.run(["rclone", "lsf", remote, "--include", f"job-{jid}-remotion-handoff-*.zip"],
                           capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            return
        # (2026-12-19) JANGAN percaya `--include` rclone sendirian -- diuji NYATA
        # ikut meloloskan entry folder (mis. "tts/") yg sama sekali tak match pola
        # ke stdout. Filter ULANG di Python: tolak apa pun yg bukan PERSIS pola
        # nama file ZIP job ini (prefix+suffix exact, bukan cuma "beda dari keep"),
        # dan tolak apa pun yg berakhir "/" (penanda direktori rclone lsf).
        prefix, suffix = f"job-{jid}-remotion-handoff-", ".zip"
        for name in r.stdout.splitlines():
            name = name.strip()
            if not name or name == keep or name.endswith("/"):
                continue
            if not (name.startswith(prefix) and name.endswith(suffix)):
                continue
            dr = subprocess.run(["rclone", "deletefile", remote + name],
                               capture_output=True, text=True, timeout=60)
            if dr.returncode == 0:
                log(f"  raw-template: ZIP basi dihapus -> {remote}{name}")
            else:
                log(f"  (raw-template: gagal hapus ZIP basi {name}):",
                    (dr.stderr or dr.stdout or "").strip()[:150])
    except Exception as e:
        log("  (raw-template: cleanup ZIP lama gagal, dilewati):", repr(e)[:200])


def _load_dashboard_token():
    try:
        with open(DASHBOARD_TOKEN_FILE) as f:
            for line in f:
                line = line.strip()
                if line.startswith("DASHBOARD_TOKEN="):
                    return line.split("=", 1)[1]
    except Exception:
        pass
    return None

def trigger_auto_tts(job, outdir):
    """(2026-12-15, permintaan user) Picu generate suara OTOMATIS begitu
    job-<id>.srt (hasil rewrite Gemini, lihat build_reproduction()) tersedia
    di outdir -- lewati langkah revisi manual inputsrt.html SAMA SEKALI,
    supaya user tinggal upload handoff.zip + BRIEFING.md ke 'Claude lain'.
    Memanggil HTTP /api/tts/preview (bersihkan teks, nol biaya) lalu
    langsung /api/tts/jobs/<id>/generate dgn cleaned_text -- SAMA PERSIS
    alur inputsrt.html, cuma TANPA jeda user merevisi kotak kedua. Servis
    tts_api.py sendiri yg SUDAH nge-chain push RN7 + narration_realign.py
    (4b, rebuild caption/broll/handoff.zip pakai durasi audio asli lalu
    re-push ke raw-template/) begitu generate sukses -- lihat _run_generate()
    di tts_api.py, TAK diduplikasi di sini.

    (2026-12-21, permintaan user) SEKARANG juga memicu narasi utk SHORT
    (job-{jid}-short.srt, lihat ir_to_vn.py pick_short_window()) kalau ada --
    dipanggil sbg job id sibling `{jid}-short`, SAMA PERSIS konvensi
    tts_api.py/remotion_api.py/narration_realign.py (ketiganya sudah
    digeneralisasi 21/12 spy "<id>-short" nest ke folder job UTAMA, bukan
    folder terpisah yg tak pernah ada). Short BARU dicoba SETELAH main --
    tts_api.py cuma proses 1 job sekaligus (_busy lock GLOBAL), jadi tanpa
    retry short HAMPIR PASTI langsung 409 "sedang diproses" begitu dicoba.

    Best-effort PENUH sama pola best-effort lain di file ini: gagal/sibuk
    (409, tts_api lagi proses job lain) di sini TAK PERNAH menggagalkan job
    analisa -- user masih bisa generate manual via inputsrt.html kalau
    auto-trigger ini dilewati."""
    jid = job["id"]
    token = _load_dashboard_token()
    if not token:
        log(f"  (auto-tts: DASHBOARD_TOKEN tak ketemu di {DASHBOARD_TOKEN_FILE}, dilewati)")
        return
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def _post(path, payload):
        req = urllib.request.Request(f"{TTS_API_BASE}{path}", data=json.dumps(payload).encode(),
                                      headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())

    def _run(tts_jid, srt_path, busy_retries=0):
        if not os.path.isfile(srt_path):
            log(f"  (auto-tts {tts_jid}: {srt_path} tak ada, dilewati)")
            return
        try:
            raw_text = open(srt_path, encoding="utf-8").read()
        except Exception as e:
            log(f"  (auto-tts {tts_jid}: gagal baca {srt_path}, dilewati):", repr(e)[:150])
            return
        try:
            prev = _post("/api/tts/preview", {"raw_text": raw_text})
        except Exception as e:
            log(f"  (auto-tts {tts_jid}: preview gagal, dilewati):", repr(e)[:200])
            notify(f"⚠️ auto-tts {tts_jid}: preview gagal, narasi DILEWATI -- generate manual via "
                   f"inputsrt.html kalau tetap perlu. {e!r}"[:300])
            return
        cleaned = prev.get("cleaned_text")
        if not prev.get("ok") or not cleaned:
            log(f"  (auto-tts {tts_jid}: preview tak OK/teks kosong, dilewati):", str(prev)[:200])
            notify(f"⚠️ auto-tts {tts_jid}: preview tak OK/teks kosong, narasi DILEWATI -- cek manual "
                   f"via inputsrt.html. {str(prev)[:200]}")
            return
        for w in prev.get("warnings", []):
            log(f"  auto-tts {tts_jid} warning: {w}")

        for attempt in range(busy_retries + 1):
            try:
                gen = _post(f"/api/tts/jobs/{tts_jid}/generate", {"text": cleaned})
                log(f"  auto-tts {tts_jid}: generate dipicu ({len(cleaned)} char, est ${prev.get('est_cost_usd')}):",
                    str(gen)[:150])
                return
            except urllib.error.HTTPError as e:
                body = e.read().decode(errors="replace")[:200]
                if e.code == 409 and attempt < busy_retries:
                    log(f"  (auto-tts {tts_jid}: tts_api sibuk, tunggu {AUTO_TTS_BUSY_WAIT_SEC}dtk "
                        f"lalu coba lagi [{attempt+1}/{busy_retries}]):", body)
                    time.sleep(AUTO_TTS_BUSY_WAIT_SEC)
                    continue
                if e.code == 409:
                    log(f"  (auto-tts {tts_jid}: tts_api masih sibuk setelah retry, dilewati -- "
                        f"bisa generate manual via inputsrt.html):", body)
                    notify(f"⚠️ auto-tts {tts_jid}: tts_api masih sibuk setelah ~{busy_retries * AUTO_TTS_BUSY_WAIT_SEC // 60}mnt "
                           f"nunggu, narasi DILEWATI -- generate manual via inputsrt.html kalau tetap perlu.")
                else:
                    log(f"  (auto-tts {tts_jid}: generate gagal HTTP {e.code}, dilewati):", body)
                    notify(f"⚠️ auto-tts {tts_jid}: generate gagal HTTP {e.code}, narasi DILEWATI -- "
                           f"cek manual via inputsrt.html. {body}"[:300])
                return
            except Exception as e:
                log(f"  (auto-tts {tts_jid}: generate gagal, dilewati):", repr(e)[:200])
                notify(f"⚠️ auto-tts {tts_jid}: generate gagal (exception), narasi DILEWATI -- "
                       f"cek manual via inputsrt.html. {e!r}"[:300])
                return

    _run(jid, os.path.join(outdir, f"job-{jid}.srt"), busy_retries=AUTO_TTS_BUSY_RETRIES)
    _run(f"{jid}-short", os.path.join(outdir, f"job-{jid}-short.srt"), busy_retries=AUTO_TTS_BUSY_RETRIES)


def _last_line(r):
    lines = [ln.strip() for ln in (r.stderr or "").splitlines() if ln.strip()]
    return lines[-1] if lines else ""

def fetch_and_push_footage(job, outdir):
    """(2026-08-29, Jalur C permintaan user "otomatis"; target pindah ke RN7
    31/10) Sekalian sumber-kan footage stok MENTAH per babak (Pexels +
    Pixabay, dua provider = lebih banyak kandidat klip per babak) & kirim ke
    RN7 lokal (/sdcard/Movies/Seal/, gfootage:RAW-VIDEO/ dipensiunkan) --
    bahan baku siap diedit manual bebas oleh user sendiri (dipandu
    editor.obc-crypto.com/.story-script.md), BEDA dari
    build_reproduction() (itu bikin cetak-biru utk edit OTOMATIS/VN-HP).
    Best-effort PENUH sama spt build_reproduction(): job SUDAH 'analyzed' di
    DB sebelum dipanggil, kegagalan di sini TAK PERNAH menggagalkan job."""
    jid = job["id"]
    base = os.path.join(outdir, f"job-{jid}")
    blueprint = base + ".vn-blueprint.json"
    if not os.path.isfile(blueprint):
        log(f"  (footage: {os.path.basename(blueprint)} tak ada, dilewati)")
        return

    # (2026-11-04, permintaan user) Query auto dari semantic label sering tak
    # relevan dgn analisa video -- download otomatis DIMATIKAN PERMANEN.
    # pexels_fetch.py/pixabay_fetch.py tetap jalan via --dry-run: plan JSON
    # (query per fase) tetap ditulis sbg data utk UI manual, TAPI nol klip
    # diunduh & push_raw_footage.py TAK dipanggil sama sekali di sini lagi.
    # Fetch+push NYATA kini lewat manual_fetch_api.py/manual-fetch.html
    # (lihat plan crispy-mapping-cherny.md), dipicu manual oleh user stlh
    # review .story-script.md, bukan otomatis per job lagi.
    plans = []
    for name, script in (("pexels", PEXELS_FETCH), ("pixabay", PIXABAY_FETCH)):
        r = sh_safe(["python3", script, blueprint, "--dry-run"], timeout=FOOTAGE_TIMEOUT)
        plan_path = f"{base}.{name}-plan.json"
        if r.returncode == 0 and os.path.isfile(plan_path):
            plans.append(plan_path)
            log(f"  footage {name} (dry-run, plan saja): {_last_line(r)[:150]}")
        else:
            log(f"  (footage {name}: gagal/skip, rc={r.returncode}):",
                (_last_line(r) or r.stdout or "")[-200:])

    if not plans:
        log("  (footage: tak ada plan yg berhasil)")
        return

    log("  (footage: dry-run plan only, fetch+push kini manual -- lihat manual-fetch.html)")

    # (2026-12-14, permintaan user) resolve b-roll utk Remotion (job-data/
    # <job>.broll.json, BEDA dari fetch+push raw Seal/ di atas yg TETAP
    # manual) kini OTOMATIS di sini -- broll_autofill.py generate query
    # content-aware via Gemini (baca .story-script.md, bukan 14 label CLIP
    # generik, lihat broll_query_gemini.py) lalu broll_resolve.py. Dipanggil
    # SEBELUM narasi TTS ada (frame-space masih asli) -- step 4b
    # (narration_realign.py) YANG SUDAH ADA otomatis rescale broll.json ini
    # nanti bareng phases[] saat narasi jadi, nol kerja tambahan di sini.
    # Best-effort PENUH spt langkah di atas: kegagalan apa pun TAK PERNAH
    # menggagalkan job, job cuma kehilangan bonus broll.json kali ini.
    r = sh_safe(["python3", BROLL_AUTOFILL, base], timeout=FOOTAGE_TIMEOUT)
    if r.returncode == 0 and os.path.isfile(f"{base}.broll.json"):
        log(f"  broll-autofill: {_last_line(r)[:200]}")
    else:
        log(f"  (broll-autofill gagal/skip, rc={r.returncode}):",
            (_last_line(r) or r.stdout or "")[-200:])

def disk_avail_mb(path="/"):
    try:
        st = os.statvfs(path)
        return st.f_bavail * st.f_frsize // (1024 * 1024)
    except Exception:
        return 0


def safe_name(title, url):
    """'<judul> [<url-lengkap>]' jadi SATU nama file flat. URL mentah punya
    '/' yg akan disalahartikan rclone sbg pemisah folder kalau tak disanitasi
    -- diganti '_'. Judul dibersihkan dr karakter terlarang filesystem supaya
    aman kalau nanti disalin keluar Gdrive (mis. backup ke SSD lokal)."""
    t = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", (title or "")).strip()
    t = re.sub(r"\s+", " ", t)[:120] or "untitled"
    u = re.sub(r"^https?://", "", url or "").rstrip("/")
    u = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", u)[:150]
    return f"{t} [{u}]"


def pull_from_dbvps(remote_relpath, local_path, timeout=300):
    """Tarik SATU file biner DB-VPS -> hub (beda dr stream_to_c50 yg pipe ke
    .50): sengaja mendarat di disk hub sebentar krn ffmpeg+rclone+kredensial
    gfootage: cuma ada di sini (lihat audit 17/10 -- DB-VPS/.50 nol keduanya)."""
    try:
        with open(local_path, "wb") as f:
            r = subprocess.run(["ssh", DBVPS, f"cd {DBVPS_TOOLS} && cat {shlex.quote(remote_relpath)}"],
                               stdout=f, stderr=subprocess.PIPE, timeout=timeout)
        return r.returncode == 0, (r.stderr or b"").decode(errors="replace").strip()[:300]
    except Exception as e:
        return False, repr(e)[:300]


def ffmpeg_run(args, timeout=180):
    try:
        r = subprocess.run(["ffmpeg", "-y", "-v", "error"] + args, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stderr or "").strip()[:300]
    except Exception as e:
        return False, repr(e)[:300]


def rclone_push(local_path, remote_dir, remote_name, timeout=180):
    try:
        r = subprocess.run(["rclone", "copyto", local_path, remote_dir + remote_name],
                           capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stderr or r.stdout).strip()[:300]
    except Exception as e:
        return False, repr(e)[:300]


def split_and_push_raw(job, dbvps_relpath, title):
    """(2026-10-31, revisi permintaan user -- gantikan versi video+audio+thumb
    2026-10-17/19) CUMA ekstrak audio -> MP3 (video.mkv+thumbnail.jpg DIBUANG:
    tujuan akhir "reproduksi" = bangun ulang pakai stok footage+VN-editor,
    bukan re-pakai video sumber asli -- jadi video/thumb tak lagi berguna
    disimpan). Push FLAT 1 file per job (bukan 1 folder/3 file spt dulu) ke
    gfootage:audio-template/<judul [url]>.mp3 -- "audio template" = bank
    audio trending hasil scrape, dasar user pilih backsound/VO starter.
    Link file ditulis balik ke media.video_ingest.raw_footage_folder (nama
    kolom dipertahankan, isinya kini path file mp3 bukan folder).
    Best-effort PENUH (pola sama build_reproduction()/fetch_and_push_footage()):
    job SUDAH 'analyzed' sebelum dipanggil, kegagalan di SINI (ffmpeg/rclone/
    disk penuh/exception apa pun) TAK PERNAH menggagalkan job -- fungsi ini
    TAK PERNAH raise ke pemanggil."""
    jid = job["id"]
    # didefinisikan DULUAN (bukan di tengah try) supaya finally selalu punya
    # nama path yg konsisten utk dibersihkan, apa pun titik return/exception
    # di bawah -- tanpa ini, cleanup jadi rawan NameError/path salah.
    ext = os.path.splitext(dbvps_relpath)[1] or ".mp4"
    src = os.path.join(RAW_WORKDIR, f"job-{jid}{ext}")
    out_a = os.path.join(RAW_WORKDIR, f"job-{jid}.audio.mp3")
    try:
        if disk_avail_mb() < RAW_MIN_DISK_MB:
            log(f"  (audio-template: disk hub <{RAW_MIN_DISK_MB}MB, dilewati)")
            return
        os.makedirs(RAW_WORKDIR, exist_ok=True)
        name = safe_name(title, job.get("url"))

        ok, err = pull_from_dbvps(dbvps_relpath, src)
        if not ok:
            log("  (audio-template: tarik file dr DB-VPS gagal):", err)
            return

        ok, err = ffmpeg_run(["-i", src, "-vn", "-c:a", "libmp3lame", "-q:a", "2", out_a])
        if not ok:
            log("  (audio-template: ffmpeg audio gagal):", err)
            return

        dest = GFOOTAGE_ROOT + name + ".mp3"
        ok, err = rclone_push(out_a, GFOOTAGE_ROOT, name + ".mp3")
        if not ok:
            log("  (audio-template: push gagal):", err)
            return

        d_esc = dest.replace("'", "''")
        r = psql(f"UPDATE media.video_ingest SET raw_footage_folder='{d_esc}' WHERE id={jid};")
        if r.returncode != 0:
            log("  (audio-template: gagal tulis balik raw_footage_folder):", r.stderr.strip()[:200])

        log(f"  audio-template: ter-upload -> {dest}")
    except Exception as e:
        log("  (audio-template: exception, dilewati):", repr(e)[:200])
    finally:
        for p in (src, out_a):
            try:
                os.remove(p)
            except FileNotFoundError:
                pass
            except Exception as e:
                log(f"  (audio-template: gagal hapus temp {p}):", repr(e)[:100])


def cleanup(jid):
    ssh_db(f"rm -f {DBVPS_WORK}/job-{jid}.*")
    ssh_c50(f"rm -f {C50_INPUT}/job-{jid}.*")

def main():
    preflight()
    done = ok = fail = 0
    while not (MAX_JOBS and done >= MAX_JOBS):
        job = claim()
        if not job:
            log("antrean habis." if done else "antrean kosong."); break
        done += 1
        log(f"[job {job['id']}] {job['platform']}/{job['category']} {job['url'][:60]}")
        try:
            relpath, err = download(job)
            if err:
                log("  x download:", err); fail_job(job, err); fail += 1; continue
            log("  downloaded:", relpath)
            title, source_name = fetch_title(job, relpath)   # best-effort, boleh kosong ("")
            cpath, err = stream_to_c50(job, relpath)
            if err:
                log("  x stream:", err); fail_job(job, err); cleanup(job["id"]); fail += 1; continue
            data, err = analyze(cpath, job.get("language"))
            if err:
                log("  x analyze:", err); fail_job(job, err); cleanup(job["id"]); fail += 1; continue
            log(f"  lang: diminta={job.get('language') or 'default'} efektif={data.get('language_used')}")
            werr = write_result(job, data)
            if werr:
                log("  x write:", werr); fail_job(job, werr); cleanup(job["id"]); fail += 1; continue
            outdir, translate_incomplete = build_reproduction(job, data["analysis"], cpath, source_name)   # best-effort, tak pernah gagalkan job
            if outdir:
                write_title_md(job, outdir)                      # best-effort, tak pernah gagalkan job
                fetch_and_push_footage(job, outdir)              # best-effort, tak pernah gagalkan job
                build_remotion_props(job, outdir)                # best-effort, SEBELUM push di bawah
                build_remotion_handoff(job, outdir)              # best-effort, SEBELUM push di bawah
                push_reproduction_template(job, outdir)          # best-effort, tak pernah gagalkan job
                # ✅2026-12-24: GERBANG KERAS (bukan cuma log) -- kalau terjemahan
                # blm lengkap (lihat build_reproduction()), auto-tts DIBLOKIR supaya
                # job tak diam² lanjut ke narasi/render dgn konten campur bahasa
                # (akar insiden job-35/36/37). Harus diperbaiki manual (job-<id>.srt)
                # + TTS digenerate manual via inputsrt.html, BUKAN auto lagi.
                if translate_incomplete:
                    msg = (f"🛑 job-{job['id']}: terjemahan ke Indonesia TAK LENGKAP (ada kelompok "
                           f"kalimat gagal diterjemahkan, cek reproductions/job-{job['id']}/job-{job['id']}.srt "
                           f"+ stderr ir_to_vn.py) -- narasi OTOMATIS DILEWATI supaya nol render konten "
                           f"campur bahasa tanpa sadar. Perbaiki .srt manual, baru generate TTS manual "
                           f"via inputsrt.html.")
                    log(f"  x auto-tts {job['id']}: DIBLOKIR -- terjemahan tak lengkap, lihat notify.")
                    notify(msg)
                else:
                    trigger_auto_tts(job, outdir)                # best-effort, picu generate suara otomatis (15/12, permintaan user)
            split_and_push_raw(job, relpath, title)              # best-effort, tak pernah gagalkan job
            cleanup(job["id"])
            ok += 1
            sc = len(data["analysis"].get("scene_analysis", []))
            log(f"  OK: status={data['status']} scenes={sc} bpm={data['analysis'].get('bpm')}")
        except Exception as e:
            # TimeoutExpired dll TAK boleh crash seluruh drain + menyangkutkan job di 'processing'
            log("  x exception:", repr(e)[:200]); fail_job(job, f"exception: {e}"[:800]); cleanup(job["id"]); fail += 1; continue
    log(f"SELESAI: {ok} sukses, {fail} gagal, {done} diproses.")

if __name__ == "__main__":
    main()
