#!/usr/bin/env python3
"""
premiere_pipeline.py — tutup celah manual pipeline publish multi-akun lewat
Gdrive VN-exports/ (lihat memory project_medsos_agent.md utk sejarah Go Go
Bud, project_clipper_gogobud_branding.md utk Clipper gogobud):
  1. Gdrive VN-exports/<account>/ -> stage lokal (copy file, dulu scp/cp manual)
  2. stage -> publish ke target akun itu (n8n IG/FB Reel dan/atau YouTube
     Data API) -> fire webhook / upload API (dulu PUT manual tiap video baru)

ALUR: scan (cron, aman/tanpa publish) -> stage + notifikasi Telegram ->
approve MANUAL (user/Claude kasih caption [+ --title utk target youtube] +
--go) -> publish nyata ke tiap target akun itu.

✅ 2026-12-17: DIUBAH jadi multi-akun (dulu hardcode 1 akun "Go Go Bud").
Tiap akun kini folder Gdrive TERPISAH (`VN-exports/<account>/`, bukan lagi
flat) + daftar 'targets' sendiri (lihat dict ACCOUNTS di bawah) -- nambah
akun baru ke depan = tambah 1 entri ACCOUNTS, TANPA ubah logic inti.
  - `go-go-bud`: target `ig_fb_reel` (PERSIS perilaku lama, workflow n8n
    `h4YUhSXfOMNrO6qc`/`dzpcInyH7wgRAuOO` dikonfirmasi pakai kredensial akun
    ini -- pageId 896095410254698 / igUserId 17841479957876463, BUKAN punya
    Clipper gogobud).
  - `clipper-gogobud`: 4 target -- `youtube` (reuse `youtube_api_editor.py`,
    kredensial `~/.config/clawapp810-youtube/`, channel "claw app2");
    `fb_video_direct` (video Page BIASA, bukan Reel -- Reels API keras batas
    90dtk, video kita 162-432dtk); `ig_reel_direct` (Reel, satu2nya media_type
    video yg didukung API IG); `threads_direct` (post Threads, WAJIB <=300dtk
    & <=1GB -- dicek ffprobe sebelum upload, video >300dtk di-skip permanen,
    BUKAN gagal). Ketiga target BARU (bukan youtube) reuse `meta_graph_api.py`/
    `threads_api.py` (fb-page-editor/, token Clipper gogobud sendiri) --
    TERPISAH TOTAL dari n8n yg dipakai go-go-bud. Detail/histori lengkap di
    project_clipper_gogobud_branding.md.

Nama entri state kini KOMPOSIT `<account>/<filename>` (dulu cuma filename)
supaya video bernama sama di 2 akun tak bentrok. Entri lama sebelum migrasi
ini (mis. 'vn-export-test.mp4', tanpa prefix akun) TETAP dibiarkan apa
adanya di state -- kode BACA SAJA (list/approve) toleran kalau field
'account'/'local_path' tak ada, tapi TAK PERNAH diproses ulang otomatis.

KELUAR LINGKUP SENGAJA -- IG Carousel: workflow itu butuh SET aset
terkurasi (1 video + beberapa slide gambar + caption per-post), bukan 1
video auto-detect -- strukturnya tak cocok model trigger "video baru ->
auto" yang sama persis. Tetap manual seperti sebelumnya (PUT mediaUrls
sendiri kalau perlu).

Caption TETAP wajib disuplai manusia saat 'approve' -- keputusan semula
(kualitas editorial perlu manusia) DIJAGA, tidak diubah. Yang baru:
'draft-caption' cuma bikinkan DRAF awal via Gemini (gratis, dari
.story-script.md job terkait) supaya tak mulai dari kosong -- draf itu
TAK PERNAH otomatis masuk ke 'approve', user wajib baca/edit/tempel
manual. 'approve' sendiri nol perubahan perilaku tambahan selain multi-akun.

Target 'youtube' -- ATURAN KHUSUS (beda dari target ig_fb_reel):
  - TAK PERNAH upload saat 'scan' -- upload cuma terjadi di 'approve --go'.
  - '--title' WAJIB utk akun bertarget youtube (TAK ADA default dari nama
    file -- nama file job mentah spt "job-15_repro-...-outro.mp4" bukan
    judul layak publik).
  - privacyStatus dikirim LANGSUNG 'public' saat --go (bukan staged-private
    dulu spt social_publish_youtube.py) -- krn 'approve --go' DI SINI sudah
    jadi gerbang manusia (caption+title eksplisit+flag --go), konsisten dgn
    perilaku ig_fb_reel yg sudah lebih dulu ada (approve --go = publish
    nyata, bukan staging tambahan). Kalau butuh staged-private dulu sebelum
    publik, pakai social_publish_youtube.py (jalur RN7-langsung, beda sumber
    video) -- JANGAN disatukan.
  - Sesudah upload, HASIL DI-VERIFIKASI ULANG via videos.list (baca balik
    privacyStatus+title) -- JANGAN percaya HTTP 200 mentah begitu saja
    (channels.update YouTube API pernah kedapatan diam2 mengabaikan field
    tertentu meski balas 200, lihat youtube_api_editor.py).
  - File video target-youtube di-stage ke folder PRIVAT
    (`viral-pipeline/premiere-stage/<account>/`), BUKAN ig-media/ yg
    diserve publik lewat media.obc-crypto.com -- video YouTube yg belum
    di-approve tak boleh bisa diakses lewat URL publik mana pun.

Reuse FAKTA TERVERIFIKASI (jangan tebak ulang):
  - Field 'Konfigurasi'.videoUrl (IG Reel) & .caption/.fileSize/.videoState
    (FB Reel) -- struktur node 'set', assignments[] {name,value}.
  - Node 'Gdrive: download video' (FB Reel) BUKAN gdriveFileId beneran --
    itu httpRequest node, url-nya HARDCODE ke media.obc-crypto.com/<file>,
    field gdriveFileId di Konfigurasi VESTIGIAL/tak dipakai jalur asli.
  - PUT /api/v1/workflows/{id} body HARUS cuma {name,nodes,connections,
    settings} (buang active/id/tags, atau API menolak).
  - activate/deactivate workflow TIDAK disentuh skrip ini (tetap gated,
    user jalankan via ! sekali di awal kalau belum aktif).
"""
import argparse, json, os, re, subprocess, sys, time
import urllib.request, urllib.error
import gemini_common

HOME = os.path.expanduser("~")
STATE_DIR = f"{HOME}/.config/premiere-pipeline"
STATE_FILE = f"{STATE_DIR}/state.json"
GDRIVE_REMOTE_BASE = "gfootage:VN-exports"  # + "/<account>/"
IGMEDIA_DIR = f"{HOME}/akses-vps/nginx/dashboards/ig-media"          # PUBLIK (media.obc-crypto.com)
PRIVATE_STAGE_DIR = f"{HOME}/akses-vps/viral-pipeline/premiere-stage"  # PRIVAT (youtube, dsb)
MEDIA_BASE = "https://media.obc-crypto.com"
TELEGRAM_SH = f"{HOME}/akses-vps/backup/send-telegram.sh"

N8N_BASE = "http://10.122.31.251:5678"  # DB-VPS (migrasi dari CHROME-VPS 2026-12-15, VM lama sudah dihapus)
N8N_APIKEY_FILE = f"{HOME}/.config/n8n-gogobuda/api-key.json"

# --- Konfigurasi per-akun -- nambah akun baru = tambah 1 entri sini. -------
ACCOUNTS = {
    "go-go-bud": {
        "label": "Go Go Bud",
        "targets": [
            {"type": "ig_fb_reel",
             "ig_reel_wf": "h4YUhSXfOMNrO6qc", "ig_reel_hook": "ig-reel-run",
             "fb_reel_wf": "dzpcInyH7wgRAuOO", "fb_reel_hook": "fb-reel-run"},
        ],
    },
    "clipper-gogobud": {
        "label": "Clipper gogobud",
        "targets": [
            {"type": "youtube"},
            {"type": "fb_video_direct"},
            {"type": "ig_reel_direct"},
            {"type": "threads_direct"},
        ],
    },
}


def log(msg):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}")


def load_state():
    os.makedirs(STATE_DIR, exist_ok=True)
    if not os.path.exists(STATE_FILE):
        return {}
    with open(STATE_FILE) as f:
        return json.load(f)


def save_state(d):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=2, ensure_ascii=False)
    os.replace(tmp, STATE_FILE)


def account_targets(account):
    return ACCOUNTS[account]["targets"]


def account_targets_for_entry(account, entry):
    """(2026-12-23, permintaan user) job-N-short dapat target BEDA dari job-N
    penuh -- FB jadi Reel asli (bukan video biasa), IG Reel WAJIB ada link FB
    di caption-nya. 'tetap ke postingan' utk FB/YouTube di job-N penuh berarti
    TAK BERUBAH -- account_targets() biasa, termasuk ig_reel_direct yg SUDAH
    proven jalan (13 job sebelumnya, lihat state.json) tetap dipakai apa
    adanya, FB wajib tetap di depan IG (urutan list) krn IG short butuh
    permalink FB job PENUH yg SAMA (dicari via base_job_id, lihat
    _find_full_fb_permalink)."""
    if account == "clipper-gogobud" and entry.get("variant") == "short":
        return [{"type": "youtube"}, {"type": "fb_reel_direct"},
                {"type": "ig_reel_direct"}, {"type": "threads_direct"}]
    return account_targets(account)


def account_needs_public_url(account):
    return any(t["type"] == "ig_fb_reel" for t in account_targets(account))


def rclone_lsjson(remote):
    # (2026-10-16 fix) gfootage: pakai shared/retiring Google Drive client_id
    # rclone -> sering kena RATE_LIMIT_EXCEEDED dari Google, dan pacer rclone
    # otomatis backoff-retry (terukur 16-18s sekali kena) SEBELUM akhirnya
    # berhasil sendiri. timeout=30 lama TERBUKTI motong di tengah retry itu
    # (2x berturut gagal saat cron, padahal re-run manual < 1 menit kemudian
    # selalu sukses) -> dinaikkan ke 90s (margin di atas backoff terukur,
    # TANPA bikin scan jadi sungguhan macet lama krn kasus normal tetap <2s).
    # Exception DITANGKAP di sini (bukan dibiarkan traceback) krn ini kondisi
    # TRANSIENT yg akan sembuh sendiri di tick cron berikutnya (*/15menit) --
    # bukan error yg perlu menghentikan proses/menumpuk traceback di log.
    try:
        r = subprocess.run(["rclone", "lsjson", remote], capture_output=True, text=True, timeout=90)
    except subprocess.TimeoutExpired:
        log("rclone lsjson TIMEOUT 90s (kemungkinan rate-limit Google Drive shared client_id) -- lewati, coba lagi tick berikutnya.")
        return []
    if r.returncode != 0:
        log(f"rclone lsjson GAGAL ({remote}): {r.stderr.strip()[:200]}")
        return []
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        log(f"rclone lsjson output tak valid JSON ({remote}): {r.stdout[:200]}")
        return []


def telegram(msg):
    try:
        subprocess.run([TELEGRAM_SH, msg], timeout=20, capture_output=True)
    except Exception as e:
        log(f"WARN telegram gagal: {e}")


def n8n_apikey():
    with open(N8N_APIKEY_FILE) as f:
        return json.load(f)["apiKey"]


def n8n_get(wf):
    req = urllib.request.Request(f"{N8N_BASE}/api/v1/workflows/{wf}",
                                  headers={"X-N8N-API-KEY": n8n_apikey()})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def n8n_put(wf, data):
    body = json.dumps({
        "name": data["name"], "nodes": data["nodes"],
        "connections": data["connections"], "settings": data.get("settings", {}),
    }).encode()
    req = urllib.request.Request(f"{N8N_BASE}/api/v1/workflows/{wf}", data=body, method="PUT",
                                  headers={"X-N8N-API-KEY": n8n_apikey(), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status


def n8n_fire(path):
    req = urllib.request.Request(f"{N8N_BASE}/webhook/{path}", data=b"{}", method="POST",
                                  headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except Exception as e:
        return -1, str(e)


def set_assignment(wf_json, node_name, field, value):
    for n in wf_json["nodes"]:
        if n["name"] == node_name:
            for a in n["parameters"]["assignments"]["assignments"]:
                if a["name"] == field:
                    a["value"] = value
                    return True
    return False


def set_param(wf_json, node_name, param_key, value):
    for n in wf_json["nodes"]:
        if n["name"] == node_name:
            n["parameters"][param_key] = value
            return True
    return False


# ---------------------------------------------------------------------
def cmd_scan(args):
    state = load_state()
    any_new = False
    for account in ACCOUNTS:
        remote = f"{GDRIVE_REMOTE_BASE}/{account}/"
        files = [f for f in rclone_lsjson(remote)
                 if not f.get("IsDir") and f["Name"].lower().endswith((".mp4", ".mov"))]
        new = [f for f in files if f"{account}/{f['Name']}" not in state]
        for f in new:
            any_new = True
            name = f["Name"]
            key = f"{account}/{name}"
            log(f"[{account}] video baru: {name} ({f['Size']} bytes)")
            local_tmp = f"/tmp/premiere-stage-{account}-{name}"
            r = subprocess.run(["rclone", "copyto", f"{remote}{name}", local_tmp],
                                capture_output=True, text=True, timeout=300)
            if r.returncode != 0:
                log(f"  GAGAL copy dari Gdrive: {r.stderr.strip()[:200]}")
                continue

            if account_needs_public_url(account):
                os.makedirs(IGMEDIA_DIR, exist_ok=True)
                staged_name = f"{account}__{name}"
                dest = f"{IGMEDIA_DIR}/{staged_name}"
                os.replace(local_tmp, dest)
                media_url = f"{MEDIA_BASE}/{staged_name}"
            else:
                stage_dir = f"{PRIVATE_STAGE_DIR}/{account}"
                os.makedirs(stage_dir, exist_ok=True)
                dest = f"{stage_dir}/{name}"
                os.replace(local_tmp, dest)
                media_url = None

            entry = {
                "status": "staged", "account": account, "local_path": dest,
                "size": f["Size"], "staged_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            if media_url:
                entry["media_url"] = media_url
            state[key] = entry
            save_state(state)

            label = ACCOUNTS[account]["label"]
            target_types = ", ".join(t["type"] for t in account_targets(account))
            hint = (f'premiere_pipeline.py approve "{key}" "<caption>" --go'
                    + (' --title "<judul YouTube>"' if any(t["type"] == "youtube" for t in account_targets(account)) else ""))
            telegram(
                f"\U0001F3AC Video baru ter-stage [{label}] ({target_types}):\n"
                f"{key}\n{media_url or dest}\n\n"
                "Siapkan caption lalu jalankan (via Claude/terminal):\n"
                f"{hint}\n\n"
                "(IG Carousel TIDAK termasuk -- tetap manual, butuh beberapa aset per-post.)"
            )
            log(f"  [{account}] staged -> {media_url or dest}, notifikasi Telegram terkirim.")

    # (2026-12-17) jaga-jaga: file yg nyasar di root VN-exports/ lama (sebelum
    # migrasi ke subfolder per-akun) TAK diproses otomatis -- supaya tak
    # terlewat diam-diam, cuma di-WARN tiap tick biar kelihatan di log.
    root_files = [f for f in rclone_lsjson(f"{GDRIVE_REMOTE_BASE}/")
                  if not f.get("IsDir") and f["Name"].lower().endswith((".mp4", ".mov"))]
    if root_files:
        names = ", ".join(f["Name"] for f in root_files)
        log(f"WARN: {len(root_files)} file di root {GDRIVE_REMOTE_BASE}/ (BUKAN di subfolder akun, TAK diproses): {names}")

    if not any_new:
        log("tak ada video baru.")
    return 0


def cmd_list(args):
    state = load_state()
    if not state:
        print("(kosong)")
        return 0
    for key, e in sorted(state.items(), key=lambda kv: kv[1].get("staged_at", "")):
        loc = e.get("media_url") or e.get("local_path") or "(tanpa akun/path -- entri lama pra-migrasi)"
        print(f"{e.get('status', '?'):10} {key:40} {loc}")
    return 0


def cmd_skip(args):
    state = load_state()
    if args.name not in state:
        print(f"'{args.name}' tak ada di state.")
        return 1
    state[args.name]["status"] = "skipped"
    save_state(state)
    print(f"'{args.name}' ditandai skipped.")
    return 0


RN7_CONTAINER = "tool-appium-appium-1"
RN7_UDID = "10.66.66.6:5555"
RN7_VN_DIR = "/sdcard/DCIM/VN"


def _adb(args_list, timeout=30):
    r = subprocess.run(["docker", "exec", RN7_CONTAINER, "adb", "-s", RN7_UDID] + args_list,
                        capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


MARKOR_THUMBNAIL_DIR = "/sdcard/Documents/markor/Thumbnail"
ASSET_CACHE_DIR = f"{PRIVATE_STAGE_DIR}/_assets"


def _fetch_thumbnail_and_caption(base_jid):
    """(2026-12-23, permintaan user "wajib tambahkan thumbnail + caption yg
    ada di folder thumbnail") Tarik thumbnail (.jpg/.jpeg/.png) + caption
    (.txt) dari RN7 Markor Thumbnail/job-<base>/ -- disiapkan MANUAL oleh
    user (bukan draf Gemini), WAJIB ada sebelum approve. Nama file caption
    TAK seragam (mis. job-31 dinamai dari judul, bukan 'caption-job-31.txt')
    -- scan folder, ambil persis 1 .txt + 1 gambar, GAGAL KERAS kalau
    ambigu/nol (jangan tebak file mana yg benar)."""
    remote_dir = f"{MARKOR_THUMBNAIL_DIR}/job-{base_jid}"
    rc, out, err = _adb(["shell", "ls", "-1", remote_dir], timeout=15)
    if rc != 0:
        return None, None, f"folder Thumbnail/job-{base_jid}/ tak ada di RN7: {err or out}"
    names = [n for n in out.splitlines() if n.strip()]
    txts = [n for n in names if n.lower().endswith(".txt")]
    imgs = [n for n in names if n.lower().endswith((".jpg", ".jpeg", ".png"))]
    if len(txts) != 1 or len(imgs) != 1:
        return None, None, (f"folder Thumbnail/job-{base_jid}/ isinya ambigu: "
                             f"{len(txts)} file .txt, {len(imgs)} file gambar (wajib persis 1+1): {names}")

    os.makedirs(ASSET_CACHE_DIR, exist_ok=True)
    local_thumb = f"{ASSET_CACHE_DIR}/job-{base_jid}-thumbnail{os.path.splitext(imgs[0])[1].lower()}"
    with open(local_thumb, "wb") as f:
        r = subprocess.run(["docker", "exec", RN7_CONTAINER, "adb", "-s", RN7_UDID,
                             "exec-out", "cat", f"{remote_dir}/{imgs[0]}"],
                            stdout=f, stderr=subprocess.PIPE, timeout=60)
    if r.returncode != 0 or os.path.getsize(local_thumb) == 0:
        return None, None, f"gagal tarik thumbnail {imgs[0]}: {(r.stderr or b'').decode(errors='replace')}"

    rc2, caption_text, err2 = _adb(["shell", "cat", f"{remote_dir}/{txts[0]}"], timeout=20)
    if rc2 != 0 or not caption_text.strip():
        return None, None, f"gagal baca caption {txts[0]}: {err2 or '(kosong)'}"

    return local_thumb, caption_text, None


def _fetch_source_url(base_jid):
    """Ambil URL sumber video asli dari Gdrive raw-template/job-<base>/
    Title.md (field '**URL:**') -- WAJIB dilampirkan di tiap caption publish
    (permintaan user 23/12, atribusi sumber -- channel ini kompilasi/
    komentar, BUKAN pembuat video asli). Query param tracking (?si=/?is=)
    dibuang, nol nilai, cuma bikin link kotor."""
    # (2026-12-23) timeout 90s + pola sama spt rclone_lsjson() -- rclone gfootage:
    # pakai shared client_id Google yg sering kena RATE_LIMIT_EXCEEDED, pacer
    # rclone backoff-retry OTOMATIS sebelum akhirnya berhasil (TERBUKTI: timeout
    # 30s gagal, retry manual < 4dtk kemudian langsung sukses).
    try:
        r = subprocess.run(["rclone", "cat", f"gfootage:raw-template/job-{base_jid}/Title.md"],
                            capture_output=True, text=True, timeout=90)
    except subprocess.TimeoutExpired:
        return None, "rclone cat TIMEOUT 90s (kemungkinan rate-limit Gdrive shared client_id) -- coba lagi."
    if r.returncode != 0:
        return None, f"gagal baca Title.md: {r.stderr.strip()[:200]}"
    m = re.search(r'\*\*URL:\*\*\s*(\S+)', r.stdout)
    if not m:
        return None, f"Title.md ada tapi field '**URL:**' tak ditemukan: {r.stdout[:200]}"
    return m.group(1).split("?")[0], None


def cmd_stage_vn(args):
    """✅2026-12-20 (pasca insiden 17/12+20/12 publish salah sumber): SATU-SATUNYA
    jalur sah utk stage video job-X Clipper gogobud yg sumbernya BUKAN dari
    Gdrive VN-exports/ scan biasa -- pull LANGSUNG dari /sdcard/DCIM/VN/
    job-<id>.mp4 (VN Editor export asli), TANPA fallback ke Remotion render
    apa pun. Kalau file VN export belum ada, GAGAL KERAS (exit 1), bukan
    diam-diam pakai sumber lain.

    ✅2026-12-23 (permintaan user): job_id boleh berakhiran '-short' (mis.
    '31-short') -- itu VARIAN pendek job yg sama, thumbnail/caption/URL
    sumber di-share dgn job penuhnya (base_job_id = angka sebelum '-short').
    thumbnail+caption (Markor Thumbnail/job-<base>/) & source_url (Gdrive
    raw-template/job-<base>/Title.md) WAJIB ada, GAGAL KERAS kalau tak
    ketemu -- bukan opsional, approve() bergantung pada field2 ini."""
    jid = args.job_id
    account = args.account
    is_short = jid.endswith("-short")
    base_jid = jid[:-len("-short")] if is_short else jid
    variant = "short" if is_short else "full"
    remote = f"{RN7_VN_DIR}/job-{jid}.mp4"

    rc, size1, err = _adb(["shell", "stat", "-c", "%s", remote], timeout=15)
    if rc != 0 or not size1.isdigit():
        print(f"GAGAL -- VN export tak ditemukan di RN7: {remote} ({err or size1})")
        print("Ini WAJIB ada sebelum publish -- JANGAN pakai Remotion render sbg pengganti "
              "(lihat feedback_vn_export_only_publish_source.md). Tunggu user export dulu.")
        return 1
    time.sleep(5)
    rc2, size2, err2 = _adb(["shell", "stat", "-c", "%s", remote], timeout=15)
    if rc2 != 0 or size2 != size1:
        print(f"GAGAL -- ukuran file masih berubah ({size1} -> {size2}), export kemungkinan "
              "masih ditulis. Coba lagi beberapa menit lagi.")
        return 1
    remote_size = int(size1)
    print(f"VN export ditemukan: {remote} ({remote_size} bytes, stabil 2x cek 5dtk).")

    print(f"Mengambil thumbnail+caption dari Markor Thumbnail/job-{base_jid}/ ...")
    thumbnail, caption_raw, terr = _fetch_thumbnail_and_caption(base_jid)
    if terr:
        print(f"GAGAL -- {terr}")
        print("Thumbnail+caption WAJIB disiapkan dulu (1 gambar + 1 .txt) di RN7 Markor "
              f"Thumbnail/job-{base_jid}/ sebelum staging -- bukan opsional.")
        return 1
    print(f"  thumbnail: {thumbnail}")
    print(f"  caption  : {len(caption_raw)} char")

    print(f"Mengambil URL sumber dari raw-template/job-{base_jid}/Title.md ...")
    source_url, uerr = _fetch_source_url(base_jid)
    if uerr:
        print(f"GAGAL -- {uerr}")
        print(f"Title.md raw-template/job-{base_jid}/ WAJIB ada field '**URL:**' sebelum staging.")
        return 1
    print(f"  source_url: {source_url}")

    _adb(["shell", "input", "keyevent", "KEYCODE_WAKEUP"], timeout=15)

    stage_dir = f"{PRIVATE_STAGE_DIR}/{account}"
    os.makedirs(stage_dir, exist_ok=True)
    dest = f"{stage_dir}/job-{jid}_vnfinal-{time.strftime('%Y%m%d')}.mp4"
    print(f"Menarik ke {dest} ...")
    # (2026-12-23) floor 256KB/dtk -- job-31 1,28GB butuh >2,1MB/dtk utk muat
    # di 600dtk lama, dinaikkan skala ukuran biar tak putus prematur di file besar.
    pull_timeout = max(600, remote_size // (256 * 1024))
    with open(dest, "wb") as f:
        r = subprocess.run(["docker", "exec", RN7_CONTAINER, "adb", "-s", RN7_UDID,
                             "exec-out", "cat", remote], stdout=f, stderr=subprocess.PIPE, timeout=pull_timeout)
    if r.returncode != 0:
        print(f"GAGAL pull: {(r.stderr or b'').decode(errors='replace')}")
        return 1
    local_size = os.path.getsize(dest)
    if local_size != remote_size:
        print(f"GAGAL -- ukuran tertarik {local_size} != remote {remote_size} (pull korup/terputus). "
              f"File lokal {dest} TIDAK dihapus otomatis -- cek/hapus manual sebelum retry.")
        return 1
    print(f"Byte-exact OK ({local_size} bytes).")

    state = load_state()
    key = f"{account}/{os.path.basename(dest)}"
    state[key] = {
        "status": "staged", "account": account, "local_path": dest,
        "size": local_size, "source": "vn-export",
        "job_id": jid, "base_job_id": base_jid, "variant": variant,
        "thumbnail": thumbnail, "caption_raw": caption_raw, "source_url": source_url,
        "staged_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    save_state(state)
    print(f"State entry: {key} (variant={variant})")
    print(f"\nLanjut: premiere_pipeline.py approve \"{key}\" --title \"<judul>\" --go  "
          "(caption otomatis dari Thumbnail/ + Title.md; tambah '<caption>' positional utk override manual)")
    return 0


def _read_story_core(story_path):
    """Ambil bagian 'pesan inti' .story-script.md (lihat build_story_script di
    ir_to_vn.py) kalau ada -- itu sintesis pesan utama, konteks paling padat
    buat caption. Else fallback potongan awal file. Dipotong panjangnya,
    hemat token prompt, cukup konteks buat draf caption pendek."""
    with open(story_path, encoding="utf-8") as f:
        text = f.read()
    i = text.lower().find("pesan inti")
    return text[i:i + 2000] if i != -1 else text[:3000]


def cmd_draft_caption(args):
    state = load_state()
    if args.name not in state:
        print(f"'{args.name}' tak ditemukan di state (jalankan 'scan' dulu, atau cek 'list').")
        return 1
    if not os.path.exists(args.story):
        print(f"story-script tak ketemu: {args.story}")
        return 1
    core = _read_story_core(args.story)
    try:
        api_key, model = gemini_common.load_key()
    except Exception as e:
        print(f"Gemini belum disetup ({e}) -- isi caption manual spt biasa.")
        return 1
    prompt = (
        "Kamu social-media editor akun kompilasi/komentar video viral (BUKAN "
        "pembuat video asli). Dari ringkasan cerita berikut, tulis DRAF "
        "caption Instagram/Facebook Reels Bahasa Indonesia: 1-2 kalimat hook "
        "pembuka menarik, lalu 1 paragraf singkat yang bingkai kontennya "
        "sebagai 'menurut video/sumber ini...' (sudut pandang pihak ketiga, "
        "BUKAN klaim 'aku yang bikin ini'), tutup dengan 4-6 hashtag relevan. "
        "Jangan tiru kalimat sumber kata-demi-kata. Balas HANYA teks caption "
        "siap pakai, tanpa tanda kutip/markdown/penjelasan lain.\n\n"
        "--- ringkasan cerita ---\n" + core
    )
    try:
        draft = gemini_common.generate(prompt, api_key, model, json_mode=False)
    except Exception as e:
        print(f"Gemini gagal: {e}")
        return 1
    print(f"=== Draf caption utk '{args.name}' (Gemini {model}) ===\n")
    print(draft.strip())
    print(
        "\n--- INI DRAF, BUKAN FINAL --- baca/edit dulu, lalu jalankan:\n"
        f'premiere_pipeline.py approve "{args.name}" "<caption final>" --go'
    )
    return 0


def _approve_ig_fb_reel(target, media_url, size, caption, go):
    print(f"  target    : IG Reel ({target['ig_reel_hook']}) + FB Reel ({target['fb_reel_hook']})")
    if not go:
        return {"ok": True, "dry_run": True}

    wf = n8n_get(target["ig_reel_wf"])
    set_assignment(wf, "Konfigurasi", "videoUrl", media_url)
    set_assignment(wf, "Konfigurasi", "caption", caption)
    n8n_put(target["ig_reel_wf"], wf)
    print("  IG Reel: Konfigurasi di-update.")

    wf2 = n8n_get(target["fb_reel_wf"])
    set_assignment(wf2, "Konfigurasi", "caption", caption)
    set_assignment(wf2, "Konfigurasi", "fileSize", size)
    set_assignment(wf2, "Konfigurasi", "videoState", "PUBLISHED")
    set_param(wf2, "Gdrive: download video", "url", media_url)
    n8n_put(target["fb_reel_wf"], wf2)
    print("  FB Reel: Konfigurasi + node unduh di-update.")

    code1, body1 = n8n_fire(target["ig_reel_hook"])
    print(f"  IG Reel webhook fired: HTTP {code1} {body1[:120]}")
    code2, body2 = n8n_fire(target["fb_reel_hook"])
    print(f"  FB Reel webhook fired: HTTP {code2} {body2[:120]}")
    return {"ok": True, "summary": f"IG Reel webhook: HTTP {code1}\nFB Reel webhook: HTTP {code2}"}


def _approve_youtube(local_path, title, description, go, thumbnail=None, is_short=False):
    if not title:
        print("  target youtube: GAGAL -- WAJIB '--title' (judul publik, bukan nama file mentah).")
        return {"ok": False}
    if is_short and "#shorts" not in title.lower():
        # (2026-12-23) YouTube TAK PUNYA endpoint/flag upload khusus "Short" --
        # klasifikasi otomatis dari aspek vertikal/persegi + durasi pendek,
        # tapi #Shorts di title/description adalah praktik umum utk pastikan
        # terdeteksi (terutama kalau durasi sempat di batas ~3 menit).
        title = f"{title} #Shorts"
    if not local_path or not os.path.isfile(local_path):
        print(f"  target youtube: GAGAL -- file lokal tak ada: {local_path}")
        return {"ok": False}
    if thumbnail and not os.path.isfile(thumbnail):
        print(f"  target youtube: GAGAL -- file thumbnail tak ada: {thumbnail}")
        return {"ok": False}
    print(f"  target youtube: title={title!r} thumbnail={thumbnail or '(tanpa custom thumbnail)'} "
          f"privacy={'public (UPLOAD NYATA)' if go else 'DRY-RUN (tak upload)'}")
    if not go:
        return {"ok": True, "dry_run": True}

    sys.path.insert(0, f"{HOME}/akses-vps/fb-page-editor")
    import youtube_api_editor as yt  # noqa: E402  (import di sini -- modul privat, dipakai cuma utk target ini)

    r = yt.upload_video(local_path, title, description, tags=None, privacy_status="public")
    if not r.get("ok"):
        err = r.get("error", "")
        if "invalid_grant" in json.dumps(r):
            print("  GAGAL -- token OAuth YouTube expired (mode Testing, refresh_token ~7 hari). Jalankan dulu:\n"
                  "    ! python3 ~/akses-vps/fb-page-editor/reauth_youtube.py\n"
                  "  lalu ulangi approve --go.")
        else:
            print(f"  upload YouTube gagal: {err}")
        return {"ok": False}
    video_id = r["video_id"]

    # Verifikasi ulang (JANGAN percaya 200 OK mentah -- channels.update API
    # YouTube pernah kedapatan diam2 mengabaikan field walau balas 200).
    try:
        access_token = yt._fresh_access_token()
        ok2, data2 = yt._api(
            "GET",
            f"https://www.googleapis.com/youtube/v3/videos?part=snippet,status&id={video_id}",
            access_token,
        )
        items = data2.get("items", []) if ok2 else []
        if items:
            real_title = items[0]["snippet"]["title"]
            real_privacy = items[0]["status"]["privacyStatus"]
            match = (real_title == title and real_privacy == "public")
            print(f"  verifikasi videos.list: title={real_title!r} privacy={real_privacy} "
                  f"{'(COCOK)' if match else '(!! TAK COCOK dgn yg diminta)'}")
        else:
            print(f"  WARN: verifikasi videos.list gagal/kosong ({data2}) -- cek manual di Studio.")
    except Exception as e:
        print(f"  WARN: verifikasi videos.list error: {e}")

    thumb_summary = ""
    if thumbnail:
        rt = yt.set_thumbnail(video_id, thumbnail)
        if rt.get("ok"):
            print(f"  thumbnail custom ter-upload: {thumbnail}")
            thumb_summary = " (thumbnail custom OK)"
        else:
            print(f"  WARN: upload thumbnail gagal ({rt.get('error')}) -- video tetap PUBLIC, "
                  "thumbnail fallback ke auto-generated YouTube. Set manual di Studio kalau perlu.")
            thumb_summary = " (!! thumbnail custom GAGAL, cek manual)"

    return {"ok": True, "summary": f"YouTube: https://youtu.be/{video_id}{thumb_summary}", "video_id": video_id}


def _approve_fb_video_direct(local_path, title, description, go):
    """Target BARU (2026-12-17) khusus Clipper gogobud: post video BIASA ke
    Page (BUKAN Reel) lewat Meta Graph API langsung (meta_graph_api.py,
    kredensial ~/.config/meta-clipper-gogobud/app.env). FB Reels API keras
    batas 3-90dtk (dicek resmi developers.facebook.com) -- video job-X 162-
    432dtk landscape, JAUH di luar itu, jadi dipakai endpoint /videos biasa,
    bukan /video_reels (keputusan user 17/12 setelah cek spek resmi)."""
    if not local_path or not os.path.isfile(local_path):
        print(f"  target fb_video_direct: GAGAL -- file lokal tak ada: {local_path}")
        return {"ok": False}
    print(f"  target fb_video_direct: post video Page biasa (Graph API langsung, Clipper gogobud) "
          f"privacy={'PUBLIC (UPLOAD NYATA)' if go else 'DRY-RUN (tak upload)'}")
    if not go:
        return {"ok": True, "dry_run": True}

    sys.path.insert(0, f"{HOME}/akses-vps/fb-page-editor")
    import meta_graph_api as meta  # noqa: E402

    print("  [FB] upload video Page (resumable chunked, langsung publik begitu selesai)...")
    rfb = meta.fb_video_upload(local_path, title, description)
    if not rfb.get("ok"):
        vid = rfb.get("video_id")
        print(f"  [FB] GAGAL: {rfb.get('error')}"
              + (f" (video_id={vid} -- cek manual sebelum retry, mungkin sudah terbuat)" if vid else ""))
        return {"ok": False, "video_id": vid}
    video_id = rfb["video_id"]
    st = meta.fb_video_status(video_id)
    print(f"  [FB] video_id={video_id} status={st.get('status') if st.get('ok') else st.get('error')} "
          f"permalink={st.get('permalink_url')}")
    return {"ok": True, "summary": f"FB Video: video_id {video_id}"
                                    f"{' ' + st.get('permalink_url', '') if st.get('permalink_url') else ''}",
            "video_id": video_id, "permalink_url": st.get("permalink_url")}


def _approve_fb_reel_direct(local_path, caption, go):
    """Target BARU (2026-12-23, permintaan user "job-N-short -> FB reel pendek"):
    upload sbg FB Page REEL asli (video_reels, meta_graph_api.fb_reel_upload),
    BUKAN video biasa (/videos) spt fb_video_direct -- khusus utk file pendek
    (job-N-short) yg kini muat batas resmi Reels 3-90dtk (beda dari video job-N
    penuh 162-2000an dtk yg sejak awal TAK muat Reels, makanya fb_video_direct
    dipakai utk full). video_state DIKIRIM 'PUBLISHED' LANGSUNG saat upload
    pertama (bukan DRAFT lalu di-flip) -- fb_reel_set_state TERBUKTI (lihat
    docstring meta_graph_api.fb_reel_set_state) TAK BEKERJA, flip DRAFT->
    PUBLISHED balas success:true palsu tanpa efek nyata."""
    if not local_path or not os.path.isfile(local_path):
        print(f"  target fb_reel_direct: GAGAL -- file lokal tak ada: {local_path}")
        return {"ok": False}

    duration = _video_duration_seconds(local_path)
    if duration > 90:
        print(f"  target fb_reel_direct: DILEWATI -- durasi {duration:.0f}dtk > batas FB Reels 90dtk.")
        return {"ok": True, "skipped_permanently": True,
                "summary": f"FB Reel: dilewati (durasi {duration:.0f}dtk > 90dtk)"}

    print(f"  target fb_reel_direct: FB Reel (Graph API langsung, durasi {duration:.0f}dtk OK) "
          f"privacy={'PUBLIC (UPLOAD NYATA)' if go else 'DRY-RUN (tak upload)'}")
    if not go:
        return {"ok": True, "dry_run": True}

    sys.path.insert(0, f"{HOME}/akses-vps/fb-page-editor")
    import meta_graph_api as meta  # noqa: E402

    r = meta.fb_reel_upload(local_path, caption, video_state="PUBLISHED")
    if not r.get("ok"):
        print(f"  [FB Reel] GAGAL: {r.get('error')}"
              + (f" (video_id={r.get('video_id')} -- cek manual, mungkin sudah terbuat)" if r.get("video_id") else ""))
        return {"ok": False, "video_id": r.get("video_id")}
    video_id = r["video_id"]
    st = meta.fb_video_status(video_id)
    print(f"  [FB Reel] video_id={video_id} status={st.get('status') if st.get('ok') else st.get('error')} "
          f"permalink={st.get('permalink_url')}")
    return {"ok": True, "summary": f"FB Reel: video_id {video_id}"
                                    f"{' ' + st.get('permalink_url', '') if st.get('permalink_url') else ''}",
            "video_id": video_id, "permalink_url": st.get("permalink_url")}


def _approve_ig_reel_direct(local_path, caption, go):
    """Target BARU (2026-12-17) khusus Clipper gogobud: IG Reel lewat Meta
    Graph API langsung -- REELS adalah SATU-SATUNYA media_type video yg
    didukung API IG sekarang (media_type=VIDEO dihentikan 9 Nov 2023), jadi
    dipakai meski video landscape 16:9 (spek IG Reel resmi: maks 15 menit/
    900dtk & 300MB). ✅17/12: dulu cuma ASUMSI di komentar "video job-X pasti
    masuk batas" -- TERBUKTI SALAH begitu job-10 baru (34 menit/1,1GB,
    hasil export VN Editor) muncul, jauh di luar batas. WAJIB dicek ffprobe+
    ukuran file SEBELUM upload (pola sama spt threads_direct), video yg
    tak muat di-skip PERMANEN, bukan dicoba lalu gagal samar. Butuh video_url
    publik -- di-hardlink ke ig-media/ (nama 'clipper-gogobud-direct__
    <filename>', idempotent) baru create+poll+publish, pola sama persis
    stage_for_ig()/create-ig/publish-ig di social_publish_meta.py. Poll
    tiap 20dtk (bukan 5dtk) sampai ~13 menit (video terpanjang yg LOLOS
    batas durasi butuh waktu proses lebih lama dari Reel pendek biasa)."""
    if not local_path or not os.path.isfile(local_path):
        print(f"  target ig_reel_direct: GAGAL -- file lokal tak ada: {local_path}")
        return {"ok": False}

    duration = _video_duration_seconds(local_path)
    size = os.path.getsize(local_path)
    if duration > 900:
        print(f"  target ig_reel_direct: DILEWATI -- durasi {duration:.0f}dtk > batas IG Reels 900dtk (15 menit).")
        return {"ok": True, "skipped_permanently": True,
                "summary": f"IG Reel: dilewati (durasi {duration:.0f}dtk > 900dtk)"}
    if size > 300 * 1024 * 1024:
        print(f"  target ig_reel_direct: DILEWATI -- ukuran {size} byte > batas IG Reels 300MB.")
        return {"ok": True, "skipped_permanently": True,
                "summary": f"IG Reel: dilewati (ukuran {size} byte > 300MB)"}

    print(f"  target ig_reel_direct: IG Reel (Graph API langsung, Clipper gogobud, durasi {duration:.0f}dtk OK) "
          f"privacy={'PUBLIC (UPLOAD NYATA)' if go else 'DRY-RUN (tak upload)'}")
    if not go:
        return {"ok": True, "dry_run": True}

    sys.path.insert(0, f"{HOME}/akses-vps/fb-page-editor")
    import meta_graph_api as meta  # noqa: E402

    print("  [IG] staging video ke ig-media/ (hardlink, publik, perlu utk Meta fetch)...")
    os.makedirs(IGMEDIA_DIR, exist_ok=True)
    staged_name = f"clipper-gogobud-direct__{os.path.basename(local_path)}"
    dest = f"{IGMEDIA_DIR}/{staged_name}"
    if os.path.exists(dest):
        os.remove(dest)
    os.link(local_path, dest)
    video_url = f"{MEDIA_BASE}/{staged_name}"

    rc = meta.ig_create_container(video_url, caption)
    if not rc.get("ok"):
        print(f"  [IG] create container GAGAL: {rc.get('error')}")
        return {"ok": False}
    creation_id = rc["creation_id"]
    print(f"  [IG] creation_id={creation_id}, polling status_code tiap 20dtk sampai FINISHED (maks ~13 menit)...")
    code = None
    for _ in range(40):
        time.sleep(20)
        rs = meta.ig_container_status(creation_id)
        code = rs.get("status_code") if rs.get("ok") else None
        if code in ("FINISHED", "ERROR"):
            break
    if code != "FINISHED":
        print(f"  [IG] GAGAL/timeout -- status_code terakhir={code}, creation_id={creation_id} "
              f"(cek manual: python3 -c \"...meta.ig_container_status('{creation_id}')\")")
        return {"ok": False, "creation_id": creation_id}
    rp = meta.ig_publish(creation_id)
    if not rp.get("ok"):
        print(f"  [IG] publish GAGAL: {rp.get('error')}")
        return {"ok": False, "creation_id": creation_id}
    media_id = rp["media_id"]
    print(f"  [IG] PUBLISHED -- ig_media_id={media_id}")
    # file tetap di ig-media/ (TAK dihapus di sini) -- cleanup manual spt
    # pola cleanup-ig di social_publish_meta.py, biar aman kalau Meta masih
    # perlu fetch ulang.
    return {"ok": True, "summary": f"IG Reel: media_id {media_id}", "media_id": media_id}


def _video_duration_seconds(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", path],
        capture_output=True, text=True, timeout=30,
    )
    return float(out.stdout.strip())


def _approve_threads_direct(local_path, caption, go):
    """Target BARU (2026-12-17) khusus Clipper gogobud: post ke Threads
    @clippergogobud lewat threads_api.py (graph.threads.net, token TERPISAH
    TOTAL dari FB/IG -- sudah proven live 7/12 utk job-10-clip1/2). Spek
    resmi Threads (dicek via threads_api.py docstring, dibuat 7/12 dari
    dokumentasi resmi): video maks 300 DETIK & 1GB -- BEDA dari FB (video
    biasa, nol batas durasi praktis) & IG Reel (maks 15 menit). WAJIB dicek
    duration lokal dgn ffprobe SEBELUM upload -- kalau >300dtk, SKIP dgn
    pesan jelas (bukan coba upload lalu gagal samar di sisi Meta). Reuse
    staging publik SAMA PERSIS dgn ig_reel_direct (nama file identik) --
    kalau IG sudah stage duluan, tinggal pakai hardlink yg sama, nol biaya
    disk tambahan (1 filesystem)."""
    if not local_path or not os.path.isfile(local_path):
        print(f"  target threads_direct: GAGAL -- file lokal tak ada: {local_path}")
        return {"ok": False}

    duration = _video_duration_seconds(local_path)
    size = os.path.getsize(local_path)
    if duration > 300:
        print(f"  target threads_direct: DILEWATI -- durasi {duration:.0f}dtk > batas Threads 300dtk "
              "(video ini TERLALU PANJANG utk Threads, bukan masalah IG/FB).")
        return {"ok": True, "skipped_permanently": True,
                "summary": f"Threads: dilewati (durasi {duration:.0f}dtk > 300dtk)"}
    if size > 1024 * 1024 * 1024:
        print(f"  target threads_direct: DILEWATI -- ukuran {size} byte > batas Threads 1GB.")
        return {"ok": True, "skipped_permanently": True,
                "summary": f"Threads: dilewati (ukuran {size} byte > 1GB)"}

    print(f"  target threads_direct: post ke Threads @clippergogobud (durasi {duration:.0f}dtk, OK) "
          f"privacy={'PUBLIC (UPLOAD NYATA)' if go else 'DRY-RUN (tak upload)'}")
    if not go:
        return {"ok": True, "dry_run": True}

    sys.path.insert(0, f"{HOME}/akses-vps/fb-page-editor")
    import threads_api as threads  # noqa: E402

    print("  [Threads] staging video ke ig-media/ (hardlink, publik, reuse nama sama dgn ig_reel_direct)...")
    os.makedirs(IGMEDIA_DIR, exist_ok=True)
    staged_name = f"clipper-gogobud-direct__{os.path.basename(local_path)}"
    dest = f"{IGMEDIA_DIR}/{staged_name}"
    if not os.path.exists(dest):
        os.link(local_path, dest)
    video_url = f"{MEDIA_BASE}/{staged_name}"

    # ✅17/12: Threads API batasi text MAKS 500 karakter -- caption asli (ditulis
    # utk YouTube/FB/IG, jauh lebih longgar) HAMPIR SELALU lebih panjang dari
    # itu (terbukti: 5 dari 5 caption job yg dicoba > 500 char). Potong di
    # batas kata biar tak mentah di tengah kata, simpan hook pembuka (bagian
    # paling penting scr algoritma engagement), tambah "..." kalau terpotong.
    threads_caption = caption
    if len(threads_caption) > 500:
        cut = threads_caption[:497].rsplit(" ", 1)[0]
        threads_caption = cut + "..."
        print(f"  [Threads] caption dipotong {len(caption)} -> {len(threads_caption)} char (batas Threads 500).")

    rc = threads.create_container(threads_caption, video_url=video_url, media_type="VIDEO")
    if not rc.get("ok"):
        print(f"  [Threads] create container GAGAL: {rc.get('error')}")
        return {"ok": False}
    creation_id = rc["creation_id"]
    print(f"  [Threads] creation_id={creation_id}, polling status tiap 15dtk sampai FINISHED (maks ~10 menit)...")
    status = None
    for _ in range(40):
        time.sleep(15)
        rs = threads.container_status(creation_id)
        status = rs.get("status") if rs.get("ok") else None
        if status in ("FINISHED", "ERROR", "EXPIRED"):
            break
    if status != "FINISHED":
        print(f"  [Threads] GAGAL/timeout -- status terakhir={status}, creation_id={creation_id}")
        return {"ok": False, "creation_id": creation_id}
    rp = threads.publish(creation_id)
    if not rp.get("ok"):
        print(f"  [Threads] publish GAGAL: {rp.get('error')}")
        return {"ok": False, "creation_id": creation_id}
    media_id = rp["media_id"]
    perma = threads.get_permalink(media_id)
    permalink = perma.get("permalink") if perma.get("ok") else None
    print(f"  [Threads] PUBLISHED -- media_id={media_id} permalink={permalink}")
    return {"ok": True, "summary": f"Threads: media_id {media_id}" + (f" {permalink}" if permalink else ""),
            "media_id": media_id}


def _parse_platform_caption(raw):
    """Pecah caption gabungan 3-platform (pola job-31, header '[1] YOUTUBE
    (...)' / '[2] INSTAGRAM / TIKTOK (...)' / '[3] FACEBOOK / THREADS / X
    (...)') jadi per-platform. Caption TANPA marker begini (pola job-34/36,
    satu blok polos) balik {'default': raw} -- dipakai sama utk semua
    platform, nol parsing/risiko salah potong."""
    pattern = re.compile(r'^\[\d+\]\s*([A-Z][A-Z /]+?)\s*(?:\(.*\))?\s*$', re.MULTILINE)
    matches = list(pattern.finditer(raw))
    if not matches:
        return {"default": raw.strip()}
    sections = {}
    for i, m in enumerate(matches):
        header = m.group(1).upper()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(raw)
        body = re.sub(r'^[\s\-]*\n', '', raw[start:end]).strip()
        if "YOUTUBE" in header:
            sections["youtube"] = body
        if "INSTAGRAM" in header or "TIKTOK" in header:
            sections["instagram"] = body
        if "FACEBOOK" in header or "THREADS" in header:
            sections["facebook"] = body
    return sections


def _extract_youtube_description(text):
    """Section '[1] YOUTUBE' job-31 diawali 'Pilihan Judul:' (dipakai manusia
    milih --title, BUKAN bagian description) baru 'Deskripsi:' -- ambil cuma
    bagian sesudah 'Deskripsi:' kalau markernya ada. Caption polos job-34/36
    (nol marker 'Deskripsi:') balik apa adanya, tak ada yg berubah."""
    m = re.search(r'Deskripsi\s*:\s*\n(.*)', text, re.DOTALL)
    return m.group(1).strip() if m else text.strip()


def _find_full_fb_permalink(state, account, base_job_id):
    """Cari permalink_url FB video job PENUH (variant='full') dgn base_job_id
    sama yg SUDAH published -- dipakai utk link wajib di caption IG Reel
    job-N-short (permintaan user 23/12). Generik per base_job_id, bukan
    hardcode job tertentu -- otomatis berlaku utk pasangan short/penuh
    manapun ke depan.

    ✅2026-12-23: permalink_url dari meta.fb_video_status() TERBUKTI relatif
    (mis. '/reel/1187454553642766/', dicek live job-34) -- BUKAN URL absolut.
    Tanpa fix ini link di caption IG jadi rusak/tak bisa diklik. Tambah
    domain SEKALI di sini (satu titik), bukan di tiap caller."""
    for e in state.values():
        if e.get("account") == account and e.get("base_job_id") == base_job_id and e.get("variant") == "full":
            fb = e.get("targets_published", {}).get("fb_video_direct", {})
            link = fb.get("permalink_url") if fb.get("ok") else None
            if link:
                return link if link.startswith("http") else f"https://www.facebook.com{link}"
    return None


def _build_platform_captions(entry, cli_caption):
    """Bangun caption per-platform (youtube/fb/ig/threads) dari caption_raw
    tersimpan (stage-vn) + source_url, ATAU fallback caption CLI polos utk
    entri lama/akun lain (go-go-bud) yg tak lewat stage-vn. Atribusi sumber
    ('Sumber video: <url>') ditambah ke SEMUA platform kecuali threads
    (threads dapat perlakuan khusus budget-karakter, lihat caller) --
    permintaan user 23/12 'tambahkan link video source dari Title.md'."""
    raw = entry.get("caption_raw")
    source_url = entry.get("source_url")
    if raw:
        sections = _parse_platform_caption(raw)
        default = sections.get("default", "")
        base = {
            "youtube": _extract_youtube_description(sections.get("youtube", default)),
            "fb": sections.get("facebook", default),
            "ig": sections.get("instagram", default),
            "threads": sections.get("facebook", default),
        }
    else:
        base = {k: (cli_caption or "") for k in ("youtube", "fb", "ig", "threads")}
    if source_url:
        for k in ("youtube", "fb", "ig"):
            base[k] = base[k].rstrip() + f"\n\nSumber video: {source_url}"
    return base, source_url


def cmd_approve(args):
    state = load_state()
    entry = state.get(args.name)
    if not entry:
        print(f"'{args.name}' tak ditemukan di state (jalankan 'scan' dulu, atau cek 'list').")
        return 1
    account = entry.get("account")
    if not account or account not in ACCOUNTS:
        print(f"'{args.name}' tak punya 'account' yg dikenal (entri lama pra-migrasi?) -- "
              "approve otomatis multi-akun tak berlaku utk entri ini, tangani manual.")
        return 1

    media_url = entry.get("media_url")
    local_path = entry.get("local_path")
    size = entry.get("size")
    variant = entry.get("variant")
    label = ACCOUNTS[account]["label"]

    if not args.caption and not entry.get("caption_raw"):
        print(f"'{args.name}' tak punya caption tersimpan (bukan hasil stage-vn?) DAN "
              "'<caption>' CLI tak diisi -- wajib salah satu.")
        return 1
    captions, source_url = _build_platform_captions(entry, args.caption)

    # ✅2026-12-20: 2 insiden (17/12, 20/12) publish salah sumber -- Remotion
    # render (/sdcard/Movies/Seal/remotion/job-N_repro-*.mp4, bahan mentah
    # analisis) dipublish padahal VN Editor export (/sdcard/DCIM/VN/job-N.mp4)
    # sudah ada. Sumber VALID SATU-SATUNYA = VN export (lihat
    # feedback_vn_export_only_publish_source.md) -- tolak keras, bukan cuma
    # warning, kalau nama file masih mengandung penanda Remotion.
    if local_path and "_repro-" in os.path.basename(local_path):
        print(f"  TOLAK -- local_path '{local_path}' mengandung '_repro-' (ciri render Remotion mentah, "
              "BUKAN VN Editor export). Sumber publish yg valid HANYA /sdcard/DCIM/VN/job-<id>.mp4 -- "
              "pakai 'stage-vn <job-id>' dulu, atau cek apakah VN export sudah ada.")
        return 1

    print(f"=== Rencana publish '{args.name}' [{label}] (variant={variant or '?'}) ===")
    if media_url:
        print(f"  media_url  : {media_url}")
    if source_url:
        print(f"  source_url : {source_url}")
    for k, v in captions.items():
        print(f"  caption[{k}]: {v[:80]}{'...' if len(v) > 80 else ''}")

    done = entry.setdefault("targets_published", {})
    results = []
    for target in account_targets_for_entry(account, entry):
        ttype = target["type"]
        prev = done.get(ttype)
        if prev and prev.get("ok") and not prev.get("dry_run") and not prev.get("skipped_pending") and not args.force:
            if prev.get("skipped_permanently"):
                print(f"  target {ttype}: DILEWATI PERMANEN sebelumnya ({prev.get('summary', '(tanpa ringkasan)')}) "
                      "-- BUKAN sudah published, cuma tak memenuhi syarat platform (mis. durasi).")
            else:
                print(f"  target {ttype}: SUDAH published sebelumnya ({prev.get('summary', '(tanpa ringkasan)')}) "
                      "-- dilewati, pakai --force utk upload/publish ULANG (duplikat nyata).")
            results.append({"ok": True, "skipped": True})
            continue
        try:
            if ttype == "ig_fb_reel":
                r = _approve_ig_fb_reel(target, media_url, size, captions["fb"], args.go)
            elif ttype == "youtube":
                r = _approve_youtube(local_path, args.title, captions["youtube"], args.go,
                                      thumbnail=args.thumbnail or entry.get("thumbnail"),
                                      is_short=(variant == "short"))
            elif ttype == "fb_video_direct":
                r = _approve_fb_video_direct(local_path, args.title, captions["fb"], args.go)
            elif ttype == "fb_reel_direct":
                r = _approve_fb_reel_direct(local_path, captions["fb"], args.go)
            elif ttype == "ig_reel_direct":
                ig_caption = captions["ig"]
                if variant == "short":
                    fb_link = _find_full_fb_permalink(state, account, entry.get("base_job_id"))
                    if not fb_link:
                        print(f"  target ig_reel_direct: DITUNDA -- menunggu job-{entry.get('base_job_id')} "
                              "(full) published ke FB dulu (caption IG short WAJIB berisi link ini).")
                        r = {"ok": True, "skipped_pending": True,
                             "summary": "IG Reel: ditunda, menunggu FB job penuh published"}
                        results.append(r)
                        continue
                    ig_caption = ig_caption.rstrip() + f"\n\nTonton versi lengkap di Facebook: {fb_link}"
                r = _approve_ig_reel_direct(local_path, ig_caption, args.go)
            elif ttype == "threads_direct":
                threads_caption = captions["threads"]
                if source_url:
                    source_line = f"\n\nSumber video: {source_url}"
                    budget = 500 - len(source_line)
                    if len(threads_caption) > budget:
                        threads_caption = threads_caption[:budget - 3].rsplit(" ", 1)[0] + "..."
                    threads_caption = threads_caption + source_line
                r = _approve_threads_direct(local_path, threads_caption, args.go)
            else:
                print(f"  target tak dikenal: {ttype}")
                r = {"ok": False}
        except Exception as e:
            print(f"  target {ttype}: EXCEPTION -- {e}")
            r = {"ok": False, "error": str(e)}
        results.append(r)
        if args.go and r.get("ok") and not r.get("dry_run") and not r.get("skipped_pending"):
            done[ttype] = r
            save_state(state)

    if not args.go:
        print("\n[DRY-RUN] Tak ada yang diubah/dipublish. Tambahkan --go utk eksekusi nyata.")
        return 0

    # skipped_pending (IG short menunggu FB job penuh) BUKAN kegagalan permanen --
    # jangan tandai 'partial-failure' krn itu nanti otomatis kelar sendiri begitu
    # job penuhnya published, approve ulang (tanpa --force) retry target ini saja.
    all_ok = all(r.get("ok") for r in results)
    entry["status"] = "published" if all_ok else "partial-failure"
    entry["published_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    entry["caption"] = captions.get("fb") or args.caption
    save_state(state)

    summary_lines = [r.get("summary", "") for r in results if r.get("summary")]
    status_emoji = "✅" if all_ok else "⚠️"
    telegram(
        f"{status_emoji} [{label}] {args.name}:\n" + "\n".join(summary_lines) +
        f"\n\nCek manual akun {label} utk konfirmasi tayang (jangan percaya status API saja)."
    )
    return 0 if all_ok else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan")
    sub.add_parser("list")
    p_skip = sub.add_parser("skip")
    p_skip.add_argument("name")
    p_draft = sub.add_parser("draft-caption")
    p_draft.add_argument("name")
    p_draft.add_argument("--story", required=True, help="path ke <job>.story-script.md")
    p_appr = sub.add_parser("approve")
    p_appr.add_argument("name", help="kunci state komposit '<account>/<filename>' (lihat 'list')")
    p_appr.add_argument("caption", nargs="?", default=None,
                         help="override manual caption IG/FB/YouTube/Threads -- OPSIONAL kalau entri "
                              "sudah punya 'caption_raw' tersimpan (hasil stage-vn), WAJIB kalau tidak")
    p_appr.add_argument("--title", default=None, help="WAJIB utk akun bertarget youtube (judul publik video)")
    p_appr.add_argument("--thumbnail", default=None, help="opsional, path lokal gambar thumbnail custom (target youtube saja)")
    p_appr.add_argument("--go", action="store_true")
    p_appr.add_argument("--force", action="store_true",
                         help="upload/publish ULANG target yg sudah pernah sukses (duplikat nyata di platform)")
    p_vn = sub.add_parser("stage-vn", help="pull video job-<id> dari /sdcard/DCIM/VN/ (VN Editor export) -- "
                                            "SATU-SATUNYA sumber sah utk Clipper gogobud, lihat "
                                            "feedback_vn_export_only_publish_source.md")
    p_vn.add_argument("job_id", help="angka job, mis. '26' (dicari sbg job-26.mp4)")
    p_vn.add_argument("--account", default="clipper-gogobud")
    args = ap.parse_args()
    fn = {"scan": cmd_scan, "list": cmd_list, "skip": cmd_skip,
          "draft-caption": cmd_draft_caption, "approve": cmd_approve,
          "stage-vn": cmd_stage_vn}[args.cmd]
    if args.cmd == "scan":
        # cron tiap 15mnt, tanpa pengawasan -- jangan biarkan exception tak
        # terduga (network/API eksternal apa pun) jadi traceback mentah di
        # log; cukup WARN, tick berikutnya coba lagi sendiri.
        try:
            sys.exit(fn(args) or 0)
        except Exception as e:
            log(f"WARN scan gagal tak terduga: {e}")
            sys.exit(0)
    sys.exit(fn(args) or 0)


if __name__ == "__main__":
    main()
