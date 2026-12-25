#!/usr/bin/env python3
"""ir_to_vn.py — PENERJEMAH IR (viral_analyzer) -> cetak-biru reproduksi VN editor.

Ambil hasil analisa (ViralAnalysis IR) lalu petakan ke "pemahaman yang bisa
dibangun ulang" oleh VN editor di Infinix. Target = FIDELITY STRUKTURAL
(rasio/durasi/ritme-cut/beat/caption/hook), BUKAN pixel-identik.

Output (4 berkas + ringkasan ke stdout):
  <out>.srt               — caption siap IMPOR ke VN (flAddAddSubtitlesFormSRT)
  <out>.vn-blueprint.json  — rencana terstruktur (machine-readable)
  <out>.vn-recipe.md      — langkah build VN + storyboard fase (human-readable)
  <out>.story-script.md   — alur cerita babak-per-babak (bahasa naratif) + arahan
                             "apa yang harus direkam" per babak, buat kreator/model
                             AI kreatif menulis naskah rekam-ulang yang match pesan
                             video sumber. DIHASILKAN OTOMATIS TIAP ANALISA VIDEO.

Sebelum .srt/.story-script ditulis, teks subtitle (whisper, kata-demi-kata
dari video sumber) DITULIS ULANG via Gemini (gemini_common.py) -- restrukturisasi
kalimat + bingkai ulang klaim orang-pertama/identitas reporter-asli jadi
sudut-pandang pihak ketiga BER-ATRIBUSI ("Forbes melaporkan...", "menurut
laporan Kompas TV..." -- lihat --source-name), BUKAN cuma ganti sinonim.
Keputusan 13/12 (sumber video sebagian besar kanal berita spt Forbes/Kompas
TV -- mempertajam logika ini AGAR narasi TAK terdengar seperti liputan asli/
kreator asli bicara sendiri): fabrikasi fakta/kutipan DILARANG eksplisit,
kutipan langsung diubah jadi tidak-langsung, baris CTA/sign-off tanpa info
JANGAN dikosongkan (ganti jembatan netral). Ini MEMPERKECIL risiko narasi
(impersonasi/klaim liputan asli/misatribusi) -- TAK membuat pemakaian ulang
rekaman sumbernya otomatis "aman" dari klaim hak cipta/Content ID/kebijakan
reused-content YouTube, itu soal visual+audio asli, bukan soal framing teks.
Best-effort: kalau ~/.config/gemini/credentials.env belum diisi atau API
gagal, teks ASLI dipakai + WARNING ke stderr (job TAK pernah gagal gara-gara
ini). Nonaktifkan sementara dgn --no-gemini-rewrite.

Pakai:  ir_to_vn.py <ir.json> [--out DIR/basename] [--min-phase-sec 6] [--no-gemini-rewrite] [--no-short]
"""
import json, sys, os, time, argparse, re, shlex, subprocess
from collections import Counter
import gemini_common

# ✅2026-12-21 (permintaan user): selain output video utama, ir_to_vn.py SEKARANG
# juga menghasilkan "short" -- potongan <90dtk (muat FB Reels asli 3-90dtk & YouTube
# Shorts <=3menit) dari bagian paling menarik, WAJIB vertikal 9:16, WAJIB lewat edit
# manual VN Editor SAMA SEPERTI video utama (lihat pick_short_window()/build_short_ir()
# + build_vn_outputs() dipanggil 2x di main()). Short diperlakukan sbg "job sibling"
# id `<job>-short` di SELURUH tahap hilir (remotion_api.py/premiere_pipeline.py cuma
# string-interpolate job id, nol kode baru perlu di situ).
SHORT_SKIP_IF_TOTAL_UNDER_SEC = 90  # video sumber sudah pendek -> short tak perlu
SHORT_MIN_SEC = 20   # di bawah ini, gabung fase berikutnya (jaga "unit pikiran utuh")
SHORT_MAX_SEC = 70   # sisakan ruang CTA (~4dtk) spy total tetap <90dtk
SHORT_CTA_TEXT = "Untuk video lengkapnya, kunjungi channel ini"
SHORT_CTA_DUR_SEC = 3.5
SHORT_CTA_GAP_SEC = 0.3  # jeda kecil sebelum CTA muncul, bukan nempel langsung

GEMINI_GROUP_SIZE = 20  # segmen/panggilan -- (2026-12-14) DIKECILKAN dari 40 --
# job-25 KONSISTEN gagal format di grup pertama (40 segmen ASR padat/pendek
# gaya Forbes Daily Briefing, respons Gemini keliru gabung beberapa baris jadi
# lebih sedikit dari 40 walau instruksi eksplisit "JAGA jumlah baris PERSIS")
# -- gagal 2x berturut di grup SAMA (bukan transient 429, beda pesan error
# tiap percobaan: 34 vs 40, lalu 25 vs 40), baru hilang total begitu grup
# diperkecil ke 20. Juga sengaja menambah jumlah panggilan/video (blast-radius
# makin kecil per grup) -- trade-off masuk akal skrg krn sleep antar-grup juga
# sudah naik ke 4.5dtk (lihat bawah), kuota RPM 15/menit msh jauh dari penuh.

# rescore_keywords() -- lihat fungsi di bawah. Konstanta SAMA dgn orchestrator.py
# (duplikasi sengaja, skrip ini dipanggil orchestrator SEBAGAI subprocess
# terpisah -- bukan import -- jadi tak ada 1 titik sumber utk konstanta kecil
# ini; kalau C50/ANALYZER berubah, update DUA tempat).
C50_SOCK = "/tmp/c50.sock"
C50 = "warungbudina@10.66.66.50"
ANALYZER = "http://127.0.0.1:9021"
# diukur empiris 2026-12-09 (video sintetis 3-scene): ~2.7dtk/scene -- budget
# ini < separuh batas subprocess ir_to_vn.py (600dtk, lihat orchestrator.py
# build_reproduction()) spy Gemini rewrite + tulis file msh kebagian waktu
# kalau rescore lambat/.50 sibuk, BUKAN menghabiskan seluruh anggaran.
RESCORE_TIMEOUT = 300


def rewrite_segments_gemini(segs, target_lang=None, source_name=None):
    """Tulis ulang field 'text' tiap segmen subtitle via Gemini, IN-PLACE, SEBELUM
    dipakai build_srt()/build_story_script() -- satu titik suntik, .srt +
    .story-script.md + referensi srt_file di vn-blueprint.json semua otomatis
    mewarisi teks yang sudah direvisi (nol duplikasi rewrite di hilir).

    target_lang (mis. "id"): kalau diisi, SEKALIGUS terjemahkan ke bahasa itu
    dalam prompt YANG SAMA (bukan panggilan Gemini kedua) -- dipicu orchestrator.py
    cuma saat job.language sumber == "en" (lihat build_reproduction()). BEDA
    kebijakan gagal dari rewrite same-language biasa: kelompok yg gagal
    diterjemahkan DICOBA ULANG sekali, dan kalau tetap gagal dilaporkan KERAS
    (bukan "normal") krn fallback-nya = teks Inggris nyasar ke narasi akhir,
    beda dari fallback rewrite biasa (teks asli, bahasa tetap sama) yg memang
    harmless.

    source_name (mis. "Forbes", "Kompas TV" -- dari yt-dlp info.json
    channel/uploader, lihat orchestrator.py fetch_title()): dipakai Gemini
    KHUSUS saat mengonversi baris self-referential (klaim orang-pertama
    reporter/presenter ASLI, sign-off, CTA subscribe) jadi framing pihak-
    ketiga ber-atribusi jelas ("Forbes melaporkan..."). Baris LAIN (faktual,
    tak menyebut diri si reporter) TAK diinstruksikan menyebut source_name
    sama sekali -- sengaja TAK dibatasi ke kelompok pertama saja (sign-off
    reporter di video berita BIASANYA ada di AKHIR, bukan awal, terbukti di
    job-19/job-22 nyata -- membatasi ke kelompok pertama malah akan melewatkan
    momen yang justru paling butuh atribusi). Kalau kosong (channel/uploader
    tak tersedia), fallback framing generik "laporan/sumber ini" -- TAK PERNAH
    "video ini" (video YANG DIHASILKAN pipeline ini sendiri juga video baru,
    frasa itu rawan salah rujuk ke video yang SEDANG dibuat, bukan sumbernya).

    Per KELOMPOK (bukan per-job): kelompok yang gagal (key absen/HTTP error/
    JSON tak valid/panjang balasan beda) PAKAI TEKS ASLI utk kelompok itu +
    WARNING stderr, lanjut ke kelompok berikutnya -- nol segmen hilang, nol
    job gagal gara-gara langkah bantu ini. Balikkan (jumlah_ditulis_ulang,
    jumlah_tetap_asli, jumlah_kelompok_gagal) utk dilaporkan ke stdout oleh
    main()."""
    idx = [i for i, s in enumerate(segs) if (s.get("text") or "").strip()]
    if not idx:
        return 0, 0, 0
    try:
        api_key, model = gemini_common.load_key()
    except Exception as e:
        print(f"[gemini] rewrite DILEWATI (belum disetup: {e})", file=sys.stderr)
        return 0, len(idx), 0
    done = 0
    failed_groups = 0
    if source_name:
        attribution_example = (
            f"'{source_name} melaporkan...', 'menurut laporan {source_name}...', "
            f"'disiarkan {source_name}...'"
        )
    else:
        attribution_example = "'menurut laporan ini...', 'sumber ini menyebutkan...'"

    self_ref_rule = (
        "Kalau sebuah baris memuat klaim orang-pertama ATAU identitas diri milik "
        "pembuat/reporter/presenter video ASLI -- bukan cuma 'aku'/'channel-ku', tapi "
        "juga pola berita (mis. 'kami dari [outlet]', sign-off reporter 'Nama Reporter, "
        "[outlet], [kota]', sapaan pembuka presenter, ajakan subscribe/like) -- ubah jadi "
        f"sudut pandang pihak ketiga (contoh: {attribution_example}). Baris LAIN yang "
        "murni faktual (bukan klaim/identitas/sign-off reporter) JANGAN diubah framing-nya "
        "sama sekali -- JANGAN sisipkan nama sumber di baris yang tak relevan, atribusi "
        "HANYA muncul di baris yang memang aslinya self-referential itu. Kalau baris "
        "self-referential itu PURE cuma CTA/sign-off/sapaan tanpa informasi (mis. 'Selamat "
        "tinggal!', 'jangan lupa subscribe'), JANGAN dikosongkan -- ganti kalimat jembatan "
        "netral pendek yang menjaga alur (BUKAN tempel ulang CTA aslinya, BUKAN string "
        "kosong). Kalau baris memuat KUTIPAN LANGSUNG orang yang diwawancarai/disebut "
        "(bukan reporter/presenter sendiri), ubah jadi kalimat TIDAK LANGSUNG (mis. 'Ia "
        "menyatakan bahwa...') tanpa mengubah makna kutipan itu."
    )
    no_fabrication_rule = (
        "JANGAN PERNAH menambahkan fakta, angka, nama, kutipan, atau opini yang TIDAK ADA "
        "di baris asli -- restrukturisasi kalimat, bukan mengarang isi baru."
    )

    for g0 in range(0, len(idx), GEMINI_GROUP_SIZE):
        group_idx = idx[g0:g0 + GEMINI_GROUP_SIZE]
        texts = [segs[i]["text"].strip() for i in group_idx]
        if target_lang:
            prompt = (
                "Kamu editor naskah video DAN penerjemah profesional. Tulis ULANG tiap "
                "baris transkrip berikut dengan kata-kata SENDIRI (restrukturisasi "
                "kalimat, bukan sekadar ganti sinonim, JAGA makna persis sama) "
                f"SEKALIGUS terjemahkan ke bahasa '{target_lang}' yang natural & "
                "mengalir untuk DIBACAKAN sebagai narasi (bukan terjemahan kata-per-kata "
                "kaku). Pertahankan nama orang/perusahaan/produk/angka/mata uang APA "
                f"ADANYA (jangan diterjemahkan/diubah). {self_ref_rule} {no_fabrication_rule} "
                f"JAGA jumlah baris PERSIS {len(texts)} (satu hasil per baris input, "
                "urutan sama). Balas HANYA array JSON of string, tanpa teks lain.\n\n"
                + json.dumps(texts, ensure_ascii=False)
            )
        else:
            prompt = (
                "Kamu editor naskah video. Tulis ULANG tiap baris transkrip berikut "
                "dengan kata-kata SENDIRI (restrukturisasi kalimat, bukan sekadar "
                f"ganti sinonim) tapi JAGA makna persis sama. {self_ref_rule} "
                f"{no_fabrication_rule} "
                "PERTAHANKAN BAHASA ASLI tiap baris APA ADANYA (baris Inggris -> tulis "
                "ulang TETAP dalam Inggris; baris Indonesia -> tetap Indonesia; dst) -- "
                "JANGAN PERNAH menerjemahkan ke bahasa lain, walau kamu bisa. "
                f"JAGA jumlah baris PERSIS {len(texts)} (satu rewrite per baris input, "
                "urutan sama). Balas HANYA array JSON of string, tanpa teks lain.\n\n"
                + json.dumps(texts, ensure_ascii=False)
            )
        rewritten = None
        last_err = None
        attempts = 2  # SIMETRIS utk translate MAUPUN rewrite biasa -- sblm 13/12 cuma
        # translate yg dicoba ulang (attempts=1 utk rewrite biasa), jadi 1 kegagalan
        # transient (429/503) di jalur rewrite-biasa LANGSUNG permanen fallback teks
        # asli tanpa kesempatan kedua -- akar nyata job-22/23 (0/0% ditulis ulang,
        # lihat project_gemini_rewrite_caption.md).
        for attempt in range(attempts):
            try:
                raw = gemini_common.generate(prompt, api_key, model, json_mode=True)
                cand = json.loads(raw)
                if not isinstance(cand, list) or len(cand) != len(texts):
                    got = len(cand) if isinstance(cand, list) else type(cand).__name__
                    raise ValueError(f"panjang/format balasan tak cocok ({got} vs {len(texts)})")
                rewritten = cand
                break
            except Exception as e:
                last_err = e
                if attempt + 1 < attempts:
                    # 429 (rate-limit) butuh napas lebih panjang drpd error lain (mis.
                    # JSON cacat) -- retry cepat utk itu percuma, limit RPM blm reset.
                    time.sleep(10 if "429" in str(e) else 2)
        if rewritten is None:
            failed_groups += 1
            label = "PENTING: terjemahan GAGAL, teks ASLI (belum diterjemahkan) tetap terpakai" if target_lang else "pakai teks asli"
            print(f"[gemini] kelompok segmen {g0}-{g0+len(texts)} GAGAL ({last_err}) -- {label}.", file=sys.stderr)
            continue
        for i, new_txt in zip(group_idx, rewritten):
            if (new_txt or "").strip():
                segs[i]["text"] = new_txt.strip()
        done += len(group_idx)
        if g0 + GEMINI_GROUP_SIZE < len(idx):
            # (2026-12-14) 1.5dtk SALAH -- izinkan sampai 40 panggilan/menit, padahal
            # limit resmi TERVERIFIKASI gemini-3.5-flash-lite cuma 15 RPM (lihat
            # gemini_common.py baris ~30). 4.5dtk = jaga di bawah 15/menit + marjin.
            # Akar nyata kegagalan job-21/22/23/25/26/27 saat >1 job diproses back-to-
            # back dlm 1 siklus drain (kuota RPM terbagi antar-job, bukan per-job).
            time.sleep(4.5)
    if target_lang and failed_groups:
        print(f"[gemini] PERINGATAN KERAS: {failed_groups} kelompok GAGAL diterjemahkan ke "
              f"'{target_lang}' -- story-script.md/.srt job ini CAMPUR bahasa, WAJIB cek manual "
              "sebelum dipakai sbg sumber TTS.", file=sys.stderr)
    return done, len(idx) - done, failed_groups

def rescore_keywords(video_path, scene_requests):
    """Panggil /rescore_keywords di .50 (endpoint commit a23d520 tool-analisa-video)
    lewat SSH ControlPath yg SUDAH dibuka orchestrator.py (TAK bikin sesi baru) --
    1 request HTTP bawa SEMUA scene sekaligus, BUKAN 1 panggilan SSH per scene
    (biaya nyata: re-grab-frame+encode CLIP per scene, video panjang bisa
    puluhan scene). Best-effort PENUH spt rewrite_segments_gemini(): gagal/
    timeout/.50 tak terjangkau -> None, caller WAJIB jaga highlighted_word lama
    analyzer (dari transkrip asli) + label 'thd transkrip asli', TAK PERNAH
    gagalkan seluruh job gara-gara ini."""
    if not scene_requests:
        return None
    payload = json.dumps({"video_path": video_path, "scenes": scene_requests})
    cmd = (f"curl -s --max-time {RESCORE_TIMEOUT} -X POST {ANALYZER}/rescore_keywords "
           f"-H 'Content-Type: application/json' -d {shlex.quote(payload)}")
    try:
        r = subprocess.run(["ssh", "-o", f"ControlPath={C50_SOCK}", "-p", "22", C50, cmd],
                           capture_output=True, text=True, timeout=RESCORE_TIMEOUT + 30)
        if r.returncode != 0:
            print(f"[rescore] ssh/.50 gagal (rc={r.returncode}) -- pakai highlighted_word analyzer asli.",
                  file=sys.stderr)
            return None
        data = json.loads(r.stdout)
        results = data.get("results")
        if not isinstance(results, list):
            raise ValueError(f"respons tanpa 'results' list: {r.stdout[:200]}")
        return results
    except Exception as e:
        print(f"[rescore] gagal ({e!r}) -- pakai highlighted_word analyzer asli.", file=sys.stderr)
        return None

def pick_short_window(segs, ph, strong_hook_ts, total_dur):
    """Pilih 1 jendela waktu [start,end] utk jadi "short" (<90dtk). Best-effort
    PENUH, pola sama rewrite_segments_gemini() -- gagal API/respons tak valid
    JANGAN PERNAH gagalkan job utama, cukup fallback atau None (main() lantas
    skip short sepenuhnya).

    Minta Gemini pilih 1 INDEKS fase dari `ph` (phases(), sudah dikelompokkan
    jadi beat naratif) -- BUKAN minta Gemini mengarang timestamp bebas, LLM
    lemah di aritmatika presisi & rawan hasilkan rentang invalid/overlap;
    memilih dari daftar kandidat yang sudah pasti valid jauh lebih aman."""
    if total_dur <= SHORT_SKIP_IF_TOTAL_UNDER_SEC or not ph:
        return None
    candidates = []
    for i, p in enumerate(ph):
        text = " ".join(_subs_in_range(segs, p["start"], p["end"])).strip()
        if not text:
            continue
        has_hook = any(p["start"] <= t <= p["end"] for t in strong_hook_ts)
        candidates.append({"idx": i, "start": p["start"], "end": p["end"],
                            "dur": p["dur_sec"], "semantic": p["semantic"],
                            "text": text, "strong_hook": has_hook})
    if not candidates:
        return None

    def _fallback(reason):
        hooked = [c for c in candidates if c["strong_hook"]]
        long_enough = [c for c in candidates if c["dur"] >= SHORT_MIN_SEC]
        pick = (hooked or long_enough or candidates)[0]
        print(f"[short] fallback ({reason}): fase {pick['idx']} ({pick['semantic']}, {pick['dur']}dtk)",
              file=sys.stderr)
        return dict(pick, reason=f"fallback: {reason}")

    picked = None
    try:
        api_key, model = gemini_common.load_key()
        listing = "\n".join(
            f"{c['idx']}. [{c['dur']:.0f}dtk, {c['semantic']}" + (", strong-hook" if c["strong_hook"] else "") +
            f"] {c['text'][:400]}"
            for c in candidates
        )
        prompt = (
            "Kamu editor video short-form. Berikut daftar segmen (fase) dari 1 video, "
            "tiap baris diawali indeks. Pilih SATU indeks paling menarik/bikin penasaran "
            "utk dijadikan teaser berdiri-sendiri (<90 detik) yang mendorong penonton "
            "menonton video lengkapnya -- segmen WAJIB bisa dipahami TANPA konteks "
            "sebelumnya (unit pikiran utuh, bukan potongan kalimat di tengah). "
            "Balas HANYA JSON {\"phase_index\": <int>, \"reason\": \"<alasan singkat>\"}, tanpa teks lain.\n\n"
            + listing
        )
        raw = gemini_common.generate(prompt, api_key, model, json_mode=True)
        cand = json.loads(raw)
        idx = cand.get("phase_index") if isinstance(cand, dict) else None
        match = next((c for c in candidates if c["idx"] == idx), None)
        picked = dict(match, reason=(cand.get("reason") or "").strip()) if match else _fallback(
            f"indeks balasan {idx!r} tak valid")
    except Exception as e:
        print(f"[short] Gemini gagal ({e!r}) -- pakai fallback.", file=sys.stderr)
        picked = _fallback(repr(e))

    start, end = picked["start"], picked["end"]
    pos = next((n for n, c in enumerate(candidates) if c["idx"] == picked["idx"]), None)
    if end - start < SHORT_MIN_SEC and pos is not None and pos + 1 < len(candidates):
        nxt = candidates[pos + 1]
        if nxt["start"] <= end + 1:  # bersebelahan, bukan lompat jauh ke fase tak terkait
            end = nxt["end"]
    if end - start > SHORT_MAX_SEC:
        limit = start + SHORT_MAX_SEC
        boundary = [s.get("end", 0) for s in segs if start < (s.get("end", 0) or 0) <= limit]
        end = max(boundary) if boundary else limit
    if end - start < 5:
        print(f"[short] jendela akhir ({end-start:.1f}dtk) terlalu pendek, short dibatalkan.", file=sys.stderr)
        return None
    return {"start": round(start, 2), "end": round(end, 2), "phase_index": picked["idx"],
            "semantic": picked["semantic"], "reason": picked["reason"]}


def build_short_ir(d, scenes, segs, window):
    """IR turunan utk short: scene_analysis+subtitle_segments dipotong ke
    window lalu DI-RETIME ke 0, + 1 baris CTA sintetis di akhir .srt. width/
    height DIPAKSA 1080x1920 (vertikal WAJIB, keputusan 21/12) -- komposisi
    Remotion "ExplainerFromSpec" baca width/height dari props via
    calculateMetadata(), jadi field ini SAJA sudah cukup, nol kode render baru."""
    t0, t1 = window["start"], window["end"]

    def _clip_retime(items):
        out = []
        for it in items:
            s0, s1 = it.get("start", 0) or 0, it.get("end", 0) or 0
            if s1 <= t0 or s0 >= t1:
                continue
            new = dict(it)
            new["start"] = round(max(s0, t0) - t0, 2)
            new["end"] = round(min(s1, t1) - t0, 2)
            out.append(new)
        return out

    scenes_short = _clip_retime(scenes)
    segs_short = _clip_retime(segs)
    last_end = segs_short[-1]["end"] if segs_short else round(t1 - t0, 2)
    cta_start = round(last_end + SHORT_CTA_GAP_SEC, 2)
    cta_end = round(cta_start + SHORT_CTA_DUR_SEC, 2)
    segs_short.append({"start": cta_start, "end": cta_end, "text": SHORT_CTA_TEXT})

    d_short = dict(d)
    d_short["width"] = 1080
    d_short["height"] = 1920
    d_short["aspect_ratio"] = "9:16"
    d_short["duration_sec"] = cta_end  # TERMASUK hold CTA -- lihat ir_to_remotion.py
    # (pakai duration_sec ini sbg total_frames render, BUKAN end scene terakhir --
    # kalau tidak, render short akan terpotong SEBELUM caption CTA sempat tampil).
    d_short["scene_analysis"] = scenes_short
    d_short["subtitle_segments"] = segs_short
    d_short["short_of"] = {
        "source_start_sec": t0, "source_end_sec": t1,
        "phase_index": window["phase_index"], "semantic": window["semantic"],
        "reason": window["reason"], "cta_text": SHORT_CTA_TEXT,
        "cta_hold_sec": round(cta_end - last_end, 2),
    }
    return d_short, scenes_short, segs_short


def fmt_ts(t):  # detik -> SRT "HH:MM:SS,mmm"
    if t < 0: t = 0
    ms = int(round(t * 1000)); h, ms = divmod(ms, 3600000); m, ms = divmod(ms, 60000); s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def dur_of(s):
    return s.get("duration") or max(0.0, (s.get("end", 0) or 0) - (s.get("start", 0) or 0))

def top(counter, n=6):
    return dict(Counter(x for x in counter if x is not None).most_common(n))

def ratio_from_ir(d):
    """Rasio dari meta IR. Sejak analyzer commit de9f18a: aspect_ratio/width/height
    ada di TOP-LEVEL IR. IR lama (cuma `video` string) -> TAK DIKETAHUI. (label, tahu?)."""
    ar = d.get("aspect_ratio")
    w, h = d.get("width"), d.get("height")
    if ar:
        return (f"{ar} ({w}x{h})" if w and h else ar), True
    if w and h:
        r = w / h
        lab = "9:16" if r < 0.85 else "1:1" if r < 1.15 else "16:9"
        return f"{lab} ({w}x{h})", True
    return "TAK DIKETAHUI (IR lama tak simpan resolusi)", False

def build_srt(segs):
    out = []
    for i, s in enumerate(segs, 1):
        txt = (s.get("text") or "").strip()
        if not txt: continue
        out.append(f"{i}\n{fmt_ts(s.get('start',0))} --> {fmt_ts(s.get('end',0))}\n{txt}\n")
    return "\n".join(out)

def _vote_excl_unknown(values):
    """Modus suatu field CLIP (semantic/emotion) dlm 1 fase, ABAIKAN 'unknown'
    kecuali SEMUA scene di fase itu 'unknown' -- sejak semantic.py analyzer
    kasih 'unknown' per-scene saat confidence rendah/wajah absen (bukan cuma
    saat model absen spt sebelumnya), 'unknown' jadi jauh lebih sering muncul
    campur dgn label asli dlm 1 fase gabungan; tanpa ini modus bisa salah
    pilih 'unknown' walau mayoritas scene PUNYA label asli yg lebih informatif."""
    known = [v for v in values if v and v != "unknown"]
    pool = known if known else list(values)
    return Counter(pool).most_common(1)[0][0] if pool else "unknown"


def phases(scenes, min_phase_sec):
    """Kelompokkan scene beruntun ber-semantic sama jadi FASE (storyboard).
    Fase pendek digabung ke tetangga supaya jumlahnya manusiawi."""
    raw = []
    for s in scenes:
        sem = s.get("semantic") or "unknown"
        if raw and raw[-1]["semantic"] == sem:
            raw[-1]["scenes"].append(s)
        else:
            raw.append({"semantic": sem, "scenes": [s]})
    # gabung fase < min_phase_sec ke fase sebelumnya
    merged = []
    for ph in raw:
        d = sum(dur_of(s) for s in ph["scenes"])
        if merged and d < min_phase_sec:
            merged[-1]["scenes"].extend(ph["scenes"])
        else:
            merged.append(ph)
    res = []
    for ph in merged:
        sc = ph["scenes"]
        d = sum(dur_of(s) for s in sc)
        res.append({
            "start": round(sc[0].get("start", 0), 2),
            "end":   round(sc[-1].get("end", 0), 2),
            "dur_sec": round(d, 2),
            "n_cuts": len(sc),
            "avg_cut_sec": round(d / len(sc), 2),
            "semantic": _vote_excl_unknown([s.get("semantic") for s in sc]),
            "emotion":  _vote_excl_unknown([s.get("emotion")  for s in sc]),
            "camera":   top((s.get("camera_movement") for s in sc), 3),
            "beat_sync_ratio": round(sum(1 for s in sc if s.get("beat_sync")) / len(sc), 2),
        })
    return res

CAMERA_DESC = {
    "static":    "kamera diam (tripod/statis), framing stabil",
    "pan":       "kamera bergerak menyamping (pan) mengikuti aksi",
    "shake":     "kamera goyang/handheld — kesan mentah dan energik",
    "fast_move": "kamera bergerak cepat — energi tinggi, mengejar aksi",
    "zoom_in":   "kamera zoom IN (mendekat) — menekankan detail/emosi",
    "zoom_out":  "kamera zoom OUT (menjauh) — membuka konteks",
    "zoom":      "kamera zoom (arah tak spesifik di IR lama)",
}

def _camera_desc(cams):
    if not cams:
        return "tidak ada gerakan kamera dominan terdeteksi"
    return "; ".join(f"{CAMERA_DESC.get(c, c)} ({n}x)" for c, n in cams.items())

def _lighting_desc(bl, cl, tl):
    parts = []
    if bl == "dark": parts.append("pencahayaan REDUP/gelap")
    elif bl == "bright": parts.append("pencahayaan TERANG/high-key")
    elif bl: parts.append("pencahayaan normal")
    if cl == "low": parts.append("kontras rendah (flat/lembut)")
    elif cl == "high": parts.append("kontras tinggi (tegas/dramatis)")
    if tl == "warm": parts.append("nuansa warna HANGAT (oranye/kuning)")
    elif tl == "cool": parts.append("nuansa warna DINGIN (biru)")
    return ", ".join(parts) if parts else "tidak ada data pencahayaan"

def _subs_in_range(segs, t0, t1):
    return [s.get("text", "").strip() for s in segs
            if s.get("text", "").strip() and (s.get("start", 0) or 0) < t1 and (s.get("end", 0) or 0) > t0]

def _framing_desc(scenes_in_phase):
    has_face = any((s.get("framing") or {}).get("faces") for s in scenes_in_phase)
    positions = top(((s.get("framing") or {}).get("speaker_position") for s in scenes_in_phase), 2)
    if has_face:
        pos = "/".join(positions.keys()) if positions and next(iter(positions)) != "unknown" else "tidak spesifik"
        return f"ADA wajah/orang di frame (posisi: {pos}) → rekam gaya talking-head/wajah menghadap kamera"
    return "TIDAK ada wajah terdeteksi → shot objek/teks/B-roll, bukan talking-head"

def _shot_direction(is_hook, is_penutup, p, scenes_in_phase, bl):
    has_face = any((s.get("framing") or {}).get("faces") for s in scenes_in_phase)
    parts = []
    if is_hook:
        parts.append("buat 1-3 detik pertama SANGAT jelas & langsung nyantol (mengejutkan/relate) — ini penentu penonton lanjut nonton atau scroll")
    if is_penutup:
        parts.append("pastikan pesan/ajakan mendarat jelas di sini — ini yang paling diingat penonton setelah video selesai")
    if has_face:
        parts.append("posisikan wajah/tubuh presenter menghadap kamera, ekspresi harus cocok mood babak ini")
    else:
        parts.append("ambil footage objek/teks/aksi (B-roll) sesuai tema babak, tanpa perlu wajah di kamera")
    if p["n_cuts"] > 1 and p["avg_cut_sec"] < 2.5:
        parts.append(f"siapkan minimal {p['n_cuts']} klip pendek terpisah (~{p['avg_cut_sec']}s/klip) untuk di-jump-cut, jangan 1 take panjang")
    else:
        parts.append(f"1 take ~{p['dur_sec']}s cukup, tidak perlu banyak potongan")
    if bl == "dark":
        parts.append("syuting di lokasi/waktu minim cahaya, atau turunkan exposure saat editing")
    elif bl == "bright":
        parts.append("syuting di tempat terang/siang hari")
    return "; ".join(parts) + "."

def _bold_word(text, word):
    """Bold markdown **word** di text (whole-word, case-insensitive). Balikkan
    (text_baru, ketemu:bool) -- 'ketemu' dipakai caller utk tahu apa bold-nya
    BENAR kena, bukan diam2 tak ngefek krn kata tak muncul verbatim."""
    pat = re.compile(r'\b(' + re.escape(word) + r')\b', re.IGNORECASE)
    new_text, n = pat.subn(r'**\1**', text)
    return new_text, n > 0

def _render_subs_and_highlights(scenes_in_phase, segs):
    """Render teks subtitle fase ini PER SCENE (bukan gabung level-fase spt
    sebelumnya) supaya highlighted_word tiap scene cuma di-bold di subtitle yg
    BENAR overlap scene itu -- scene lain dlm fase yg sama bisa punya kata
    highlight BEDA, bold level-fase akan salah tempat.

    Kata di highlighted_word BISA berasal dari teks SUDAH-di-rescore thd hasil
    tulis-ulang Gemini (lihat main(), --rescore-video-path) -- kalau rescore itu
    jalan, kata dijamin ketemu verbatim di teks final, bold inline AMAN. Kalau
    TIDAK (rescore dilewati/gagal), kata itu dari transkrip ASLI (pra-rewrite)
    dan mungkin TAK muncul lagi di teks final -- _bold_word() balikkan
    ketemu=False utk kasus itu, scene itu MASUK daftar fallback (ditampilkan
    terpisah dgn label 'thd transkrip asli', bukan diam2 tanpa tanda apapun)."""
    seen, parts, fallback = set(), [], []
    for s in scenes_in_phase:
        texts = _subs_in_range(segs, s.get("start", 0) or 0, s.get("end", 0) or 0)
        hw = s.get("highlighted_word")
        bolded_here = False
        for t in texts:
            if t in seen:
                continue
            seen.add(t)
            if hw:
                nt, found = _bold_word(t, hw)
                bolded_here = bolded_here or found
                parts.append(nt)
            else:
                parts.append(t)
        if hw and not bolded_here:
            fallback.append((s.get("start", 0) or 0, s.get("end", 0) or 0, hw, s.get("highlighted_word_conf") or 0))
    return parts, fallback

def _core_message(bp, ph, segs):
    all_text = " ".join(s.get("text", "") for s in segs if s.get("text", "").strip())
    cta_words = ["komen", "follow", "like", "share", "subscribe", "dm", "save",
                 "bagikan", "klik", "link di bio", "tonton sampai habis"]
    has_cta = any(w in all_text.lower() for w in cta_words)
    lines = []
    if all_text.strip():
        lines.append(f'Narasi suara yang tertangkap: "{all_text.strip()}"')
    else:
        lines.append("Tidak ada narasi suara yang tertangkap — pesan kemungkinan besar disampaikan lewat "
                      "TEKS DI LAYAR (on-screen text), bukan suara. Pastikan naskah rekam-ulang menuliskan "
                      "teks overlay yang jelas per babak, jangan andalkan dialog.")
    if has_cta:
        lines.append("Terdeteksi pola AJAKAN AKSI (CTA) dalam narasi — pastikan versi rekam ulang punya CTA "
                      "setara (komen kata kunci / follow / tonton sampai akhir) supaya efek engagement ikut "
                      "ter-reproduksi, bukan cuma visualnya.")
    hook_lab = bp["hook"]["opening_semantic"] or "tidak diketahui"
    lines.append(f"Struktur keseluruhan: buka dengan **{hook_lab}** dalam {bp['hook']['opening_dur_sec']}s "
                 f"pertama, lalu {len(ph)} babak mengalir dengan ritme **{bp['pacing']['style']}**, "
                 f"ditutup di babak bertema **{ph[-1]['semantic'] if ph else hook_lab}**. Reproduksi yang "
                 f"benar bukan cuma meniru visualnya, tapi menjaga URUTAN dan RITME transisi antar-babak ini.")
    return "\n\n".join(lines)

def build_story_script(scenes, segs, ph, bp, base):
    """Alur cerita babak-per-babak (naratif, bukan tabel teknis) supaya kreator/model
    AI kreatif bisa membayangkan visualnya dan menulis naskah rekam-ulang yang match
    dengan pesan video sumber. Dipanggil OTOMATIS tiap analisa (bukan on-request)."""
    r = []
    r.append(f"# Alur Cerita & Panduan Rekam — {os.path.basename(base)}\n")
    r.append(f"> Dibaca oleh **kreator/model AI kreatif** untuk membayangkan visual & menulis naskah rekam "
             f"ulang. Durasi total {bp['format']['duration_mmss']} ({bp['format']['duration_sec']}s), "
             f"rasio {bp['source']['aspect_ratio']}.\n")
    r.append("> Kata yang **di-bold** di 'Teks/dialog' = saran AI (CLIP) ttg kata yang paling cocok "
             "visualnya dengan footage di detik itu — bukan keputusan pasti, cuma penanda.\n")
    opening_sem = bp["hook"]["opening_semantic"] or "tidak diketahui"
    on_beat_txt = (f"selaras irama musik ({int(bp['beat']['on_beat_ratio']*100)}% on-beat)"
                   if bp["beat"]["on_beat_ratio"] else "tanpa data selaras-beat")
    r.append(f"**Premis 1-kalimat:** video ini membuka dengan *{opening_sem}* lalu bergerak lewat "
             f"{len(ph)} babak visual sebelum berakhir di *{ph[-1]['semantic'] if ph else opening_sem}*, "
             f"disokong {bp['pacing']['cuts']} potongan ({bp['pacing']['style']}), {on_beat_txt}.\n")

    r.append("## Alur cerita, langkah demi langkah\n")
    n = len(ph)
    for i, p in enumerate(ph):
        scenes_in_phase = [s for s in scenes if p["start"] <= (s.get("start", 0) or 0) <= p["end"]] or scenes
        is_hook = (n == 1) or (i == 0)
        is_penutup = (n == 1) or (i == n - 1)
        if n == 1:
            label = "HOOK + ISI + PENUTUP (video super pendek, satu napas)"
        elif i == 0:
            label = "HOOK (pembuka — menentukan apakah penonton lanjut nonton)"
        elif i == n - 1:
            label = "PENUTUP / PAYOFF-CTA (pesan mendarat / ajakan aksi)"
        else:
            label = f"ISI / BUILD-UP {i}"

        strong_here = [t for t in bp["hook"]["strong_hook_timestamps"] if p["start"] <= t <= p["end"]]
        lg = [s.get("lighting") for s in scenes_in_phase if s.get("lighting")]
        bl = next(iter(top((l.get("brightness_label") for l in lg), 1)), None)
        cl = next(iter(top((l.get("contrast_label") for l in lg), 1)), None)
        tl = next(iter(top((l.get("temperature_label") for l in lg), 1)), None)
        sub_parts, hl_fallback = _render_subs_and_highlights(scenes_in_phase, segs)
        sub_txt = " / ".join(f'"{t}"' for t in sub_parts) if sub_parts else \
            "_(tidak ada narasi suara terdeteksi di sini — kemungkinan pesan lewat teks-di-layar)_"

        r.append(f"### Babak {i+1} — {label}\n")
        r.append(f"**Waktu:** {p['start']}s – {p['end']}s ({p['dur_sec']}s, {p['n_cuts']} potongan)\n")
        r.append(f"**Apa yang terlihat di layar:** adegan bertipe **{p['semantic']}**, nuansa emosi "
                 f"**{p['emotion']}** (sinyal AI, arah bukan pasti), {_camera_desc(p['camera'])}.\n")
        r.append(f"**Kondisi cahaya:** {_lighting_desc(bl, cl, tl)}.\n")
        r.append(f"**Framing:** {_framing_desc(scenes_in_phase)}.\n")
        r.append(f"**Teks/dialog di segmen ini:** {sub_txt}\n")
        if hl_fallback:
            hl_txt = ", ".join(f'"{w}" ({st:.1f}-{en:.1f}s, conf {c:.2f})' for st, en, w, c in hl_fallback)
            r.append(f"**Kata visual menonjol lainnya (saran CLIP thd transkrip asli, bukan keputusan pasti):** {hl_txt}\n")
        if strong_here:
            r.append(f"**⚡ Titik hook kuat** di detik {strong_here} — momen yang PALING menahan perhatian, "
                     f"jangan lewatkan saat rekam ulang (ekspresi/aksi harus tegas di sini).\n")
        r.append(f"**Yang harus kamu REKAM di babak ini:** "
                 f"{_shot_direction(is_hook, is_penutup, p, scenes_in_phase, bl)}\n")

    r.append("## Pesan inti yang harus tersampaikan ke penonton\n")
    r.append(_core_message(bp, ph, segs) + "\n")

    r.append("## Checklist rekam cepat\n")
    for i, p in enumerate(ph):
        cam_short = _camera_desc(p["camera"]).split(";")[0]
        r.append(f"- [ ] Babak {i+1} ({p['dur_sec']}s): {p['semantic']} — {cam_short}")
    r.append("")
    return "\n".join(r)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ir"); ap.add_argument("--out"); ap.add_argument("--min-phase-sec", type=float, default=6.0)
    ap.add_argument("--no-gemini-rewrite", action="store_true",
                     help="lewati rewrite Gemini, pakai teks whisper asli (debug/uji cepat)")
    ap.add_argument("--no-short", action="store_true",
                     help="lewati pembuatan short <90dtk (job-<id>-short.*) -- debug/uji cepat, atau "
                          "video yg memang tak perlu versi short")
    ap.add_argument("--rescore-video-path", default=None,
                     help="path video DI .50 (/data/input/job-N.ext) -- kalau diisi, scene yg subtitle "
                          "overlap-nya BERUBAH stlh rewrite Gemini di-rescore ulang CLIP thd teks BARU "
                          "(panggil /rescore_keywords, video WAJIB msh ada di .50 -- lihat rescore_keywords())")
    ap.add_argument("--translate-to", default=None,
                     help="kode bahasa target (mis. 'id') -- rewrite Gemini SEKALIGUS menerjemahkan ke "
                          "bahasa ini (1 panggilan, bukan dua). Dipicu orchestrator.py HANYA saat "
                          "job.language sumber == 'en' (lihat build_reproduction()) -- video sumber "
                          "Indonesia tak pernah lewat jalur ini.")
    ap.add_argument("--source-name", default=None,
                     help="nama outlet/channel ASLI video sumber (mis. 'Forbes', 'Kompas TV' -- dari "
                          "yt-dlp info.json channel/uploader, lihat orchestrator.py fetch_title()). "
                          "Dipakai rewrite_segments_gemini() utk atribusi pihak-ketiga yang jelas "
                          "saat baris self-referential dikonversi. Kosong = fallback framing generik.")
    a = ap.parse_args()
    d = json.load(open(a.ir))
    base = a.out or os.path.splitext(a.ir)[0]

    scenes = d.get("scene_analysis") or []
    segs   = d.get("subtitle_segments") or []
    # overlap-text ASLI per scene (SEBELUM rewrite memutasi segs in-place) --
    # dipakai nanti utk tahu scene MANA yg subtitle-nya BENAR berubah stlh
    # rewrite, supaya rescore_keywords() cuma dipanggil utk scene yg perlu
    # (CLIP re-grab-frame+encode bukan gratis).
    orig_overlap = {i: " ".join(_subs_in_range(segs, s.get("start", 0) or 0, s.get("end", 0) or 0))
                    for i, s in enumerate(scenes)} if a.rescore_video_path else {}
    # ✅2026-12-24 (permintaan user, insiden job-35/36/37 -- lihat
    # project_narration_timing_gate_incident.md): kelompok gagal terjemahan
    # SEBELUMNYA cuma stderr+Telegram yg ternyata tak ada yg pantau -- job
    # lanjut diam² ke TTS/render dgn konten CAMPUR bahasa. Marker file ini
    # dibaca orchestrator.py::build_reproduction() utk MEMBLOKIR
    # trigger_auto_tts() (bukan cuma log) kalau translate tak lengkap.
    # Ditulis/dihapus TIAP RUN (idempotent) -- supaya re-run stlh .srt
    # diperbaiki manual otomatis bersihkan flag lama, nol tersangkut selamanya.
    translate_incomplete_path = base + ".translate-incomplete.json"
    if segs and not a.no_gemini_rewrite:
        n_ok, n_asli, n_failed = rewrite_segments_gemini(segs, target_lang=a.translate_to, source_name=a.source_name)
        if n_ok or n_asli:
            suffix = f" (+ terjemahan ke '{a.translate_to}')" if a.translate_to else ""
            print(f"gemini rewrite: {n_ok} segmen ditulis ulang{suffix}, {n_asli} tetap teks asli "
                  f"(cek stderr kalau ada kelompok gagal)")
        # Gerbang pakai n_asli (BUKAN n_failed) -- n_failed==0 BUKAN jaminan
        # semua tertranslate: kalau load_key() sendiri raise (mis. Vertex OAuth
        # gagal total: SA file hilang/openssl absen/network mati), rewrite_
        # segments_gemini() balikkan (0, len(idx), 0) -- n_asli=SEMUA segmen,
        # n_failed=0 krn gagalnya SEBELUM loop batch sempat jalan. Gate thd
        # n_failed doang bakal LOLOS kasus "100% Inggris" ini diam-diam --
        # PERSIS kelas bug yg mau ditutup gerbang ini.
        if a.translate_to and n_asli:
            print(f"gemini rewrite: PERINGATAN {n_asli} segmen ({n_failed} kelompok gagal) TETAP bahasa "
                  f"asli, BUKAN '{a.translate_to}' -- cek stderr.")
            with open(translate_incomplete_path, "w", encoding="utf-8") as f:
                json.dump({"target_lang": a.translate_to, "failed_groups": n_failed,
                           "segments_untranslated": n_asli, "group_size": GEMINI_GROUP_SIZE,
                           "written": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
                          f, ensure_ascii=False, indent=2)
        elif os.path.isfile(translate_incomplete_path):
            os.remove(translate_incomplete_path)

        # rescore CLIP thd subtitle SUDAH-ditulis-ulang -- highlighted_word
        # analyzer dihitung thd transkrip whisper SEBELUM rewrite ini, jadi
        # bisa tak lagi cocok dgn naskah final. Cuma scene yg overlap-text-nya
        # BENAR berubah yg di-rescore (hemat panggilan CLIP); scene gagal-
        # rewrite (fallback teks asli, lihat rewrite_segments_gemini) otomatis
        # terlewati krn teksnya memang sama persis spt sebelum rewrite.
        if a.rescore_video_path:
            req_scenes, req_idx = [], []
            for i, s in enumerate(scenes):
                new_txt = " ".join(_subs_in_range(segs, s.get("start", 0) or 0, s.get("end", 0) or 0))
                if new_txt and new_txt != orig_overlap.get(i, ""):
                    req_scenes.append({"start": s.get("start", 0) or 0, "end": s.get("end", 0) or 0, "text": new_txt})
                    req_idx.append(i)
            if req_scenes:
                results = rescore_keywords(a.rescore_video_path, req_scenes)
                if results and len(results) == len(req_idx):
                    n_hit = sum(1 for res in results if res.get("highlighted_word"))
                    for idx, res in zip(req_idx, results):
                        scenes[idx]["highlighted_word"] = res.get("highlighted_word")
                        scenes[idx]["highlighted_word_conf"] = res.get("highlighted_word_conf")
                    print(f"rescore keyword: {len(req_idx)} scene subtitle-nya berubah stlh rewrite, "
                          f"{n_hit} dapat kata visual dari teks BARU.")
                elif results is not None:
                    print(f"[rescore] jumlah hasil ({len(results)}) tak cocok jumlah scene diminta "
                          f"({len(req_idx)}) -- dilewati, pakai highlighted_word analyzer asli.", file=sys.stderr)

        # bug nyata ditemukan 6/12: rewrite cuma hidup di 'd' in-memory proses INI --
        # ir_to_remotion.py dipanggil orchestrator sbg subprocess TERPISAH, baca ulang
        # a.ir dari disk, jadi selalu dapat teks asli walau rewrite di atas sukses.
        # Tulis balik 'd' (sudah termutasi in-place oleh rewrite_segments_gemini) ke
        # a.ir supaya caption remotion-props.json ikut warisan teks rewrite juga --
        # genapi niat "satu titik suntik" di docstring rewrite_segments_gemini().
        try:
            json.dump(d, open(a.ir, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[gemini] gagal tulis balik {a.ir} dgn teks rewrite ({e}) -- "
                  f"ir_to_remotion.py akan tetap pakai teks asli.", file=sys.stderr)

    bp, ph = build_vn_outputs(d, scenes, segs, base, a.min_phase_sec, os.path.basename(a.ir))

    # ✅2026-12-21: short <90dtk, SAMA jalur dgn video utama (wajib edit manual
    # VN + handoff zip + render input_remotion.html) -- diperlakukan sbg "job
    # sibling" id `<job>-short` di tahap hilir (orchestrator.py yg akan
    # memanggil ir_to_remotion.py/package_remotion_handoff.py sekali lagi utk
    # id itu, nol kode baru perlu di script lain -- lihat build_short_ir()).
    if segs and scenes and not a.no_short:
        total_dur = sum(dur_of(s) for s in scenes)
        strong_hook_ts = [s.get("start", 0) or 0 for s in scenes if s.get("hook_strength") == "strong_hook"]
        window = pick_short_window(segs, ph, strong_hook_ts, total_dur)
        if window:
            d_short, scenes_short, segs_short = build_short_ir(d, scenes, segs, window)
            short_base = base + "-short"
            try:
                json.dump(d_short, open(short_base + ".ir.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            except Exception as e:
                print(f"[short] gagal tulis {short_base}.ir.json ({e}) -- short dibatalkan.", file=sys.stderr)
            else:
                build_vn_outputs(d_short, scenes_short, segs_short, short_base, a.min_phase_sec,
                                  os.path.basename(a.ir))
                print(f"SHORT: {window['start']}s-{window['end']}s (fase {window['phase_index']}, "
                      f"'{window['semantic']}', alasan: {window['reason']}) -> {short_base}.* "
                      f"(+ {short_base}.ir.json utk ir_to_remotion.py)")
        else:
            print("SHORT: dilewati (video sumber <=90dtk, atau nol kandidat fase valid).")


def build_vn_outputs(d, scenes, segs, base, min_phase_sec, ir_basename):
    """Tulis 6 berkas (.srt/.vn-blueprint.json/.cutlist.txt/.segments.json/
    .vn-recipe.md/.story-script.md) utk SATU video (scenes+segs+metadata d).
    Dipanggil main() 1x utk video utama, 1x lagi (base+'-short', d/scenes/segs
    hasil potong+retime dari build_short_ir()) kalau short-window ketemu --
    LOGIKA SAMA PERSIS, nol cabang if/else berbeda antara main/short (short
    memang 'video penuh' versi pendek, bukan kasus spesial)."""
    durs   = [dur_of(s) for s in scenes]
    total  = sum(durs)
    ratio_lab, ratio_known = ratio_from_ir(d)
    n_fade = sum(1 for s in scenes if s.get("transition") == "fade")
    n_cut  = sum(1 for s in scenes if s.get("transition") == "cut")
    beat_on = sum(1 for s in scenes if s.get("beat_sync"))
    strong = [round(s.get("start", 0), 1) for s in scenes if s.get("hook_strength") == "strong_hook"]
    med = sorted(durs)[len(durs)//2] if durs else 0
    ss = d.get("subtitle_style") or {}
    ph = phases(scenes, min_phase_sec)
    # titik-cut = batas antar-scene (start scene ke-2 dst) = tempat split di VN
    cut_points = [round(s.get("start", 0), 2) for s in scenes if (s.get("start", 0) or 0) > 0.05]
    # momen zoom (analyzer >=734c838 pisah zoom_in/zoom_out; IR lama = "zoom" tanpa arah)
    zoom_moments = [{"t": round(s.get("start", 0), 2),
                     "dir": s.get("camera_movement"),
                     "vn": {"zoom_in": "Perbesar", "zoom_out": "Perkecil"}.get(s.get("camera_movement"), "Perbesar/Perkecil?")}
                    for s in scenes if s.get("camera_movement") in ("zoom_in", "zoom_out", "zoom")]
    # pencahayaan (analyzer >=d769792; IR lama tak punya field `lighting`)
    lit = [s.get("lighting") for s in scenes if s.get("lighting")]
    lighting_summary = {}
    if lit:
        avg = lambda k: round(sum(l.get(k, 0) for l in lit) / len(lit), 3)
        lighting_summary = {
            "avg_brightness": avg("brightness"), "avg_contrast": avg("contrast"),
            "avg_warmth": avg("warmth"), "avg_saturation": avg("saturation"),
            "brightness": top((l.get("brightness_label") for l in lit), 3),
            "contrast": top((l.get("contrast_label") for l in lit), 3),
            "temperature": top((l.get("temperature_label") for l in lit), 3),
        }

    # RENCANA PER-SEGMEN — wiring tiap scene ke aksi VN (zoom clipZoom + Adjust pencahayaan).
    # Dikonsumsi orchestrator vn_reproduce.py (segmen VN = scene IR, syarat: footage sama).
    def _adjust_from_lighting(lg):
        acts = []
        if not lg:
            return acts
        bl, cl, tl = lg.get("brightness_label"), lg.get("contrast_label"), lg.get("temperature_label")
        if bl == "dark":    acts.append({"param": "KECERAHAN", "dir": "naik"})
        elif bl == "bright": acts.append({"param": "KECERAHAN", "dir": "turun"})
        if cl == "low":     acts.append({"param": "KONTRAS", "dir": "naik"})
        elif cl == "high":  acts.append({"param": "KONTRAS", "dir": "turun"})
        if tl == "warm":    acts.append({"param": "SUHU", "dir": "hangat"})
        elif tl == "cool":  acts.append({"param": "SUHU", "dir": "dingin"})
        return acts
    segments = []
    for idx, s in enumerate(scenes):
        cm = s.get("camera_movement")
        zoom = None
        if cm in ("zoom_in", "zoom_out"):
            zoom = {"dir": cm, "vn": {"zoom_in": "Perbesar", "zoom_out": "Perkecil"}[cm]}
        elif cm == "zoom":
            zoom = {"dir": "zoom", "vn": "Perbesar/Perkecil?"}  # IR lama, arah tak diketahui
        segments.append({
            "i": idx, "start": round(s.get("start", 0), 2), "end": round(s.get("end", 0), 2),
            "dur": round(s.get("duration", 0), 2),
            "zoom": zoom, "adjust": _adjust_from_lighting(s.get("lighting")),
            # CLIP kata-subtitle-vs-frame (SARAN bukan keputusan, lihat GOTCHA
            # confidence di memory project_viral_analyzer -- tak bisa pisahkan
            # bersih kata abstrak kebetulan menang dari kata benar relevan).
            "highlighted_word": s.get("highlighted_word"),
            "highlighted_word_conf": s.get("highlighted_word_conf"),
        })
    n_seg_zoom = sum(1 for x in segments if x["zoom"])
    n_seg_adj = sum(1 for x in segments if x["adjust"])

    bp = {
        "source": {"bpm": d.get("bpm"), "total_sec": round(total, 2),
                   "aspect_ratio": ratio_lab, "aspect_ratio_known": ratio_known},
        "format": {"orientation_hint": ratio_lab, "duration_sec": round(total, 2),
                   "duration_mmss": f"{int(total//60)}:{int(total%60):02d}", "long_form": total > 90},
        "pacing": {"n_scenes": len(scenes), "cuts": n_cut, "fades": n_fade,
                   "median_cut_sec": round(med, 2), "min_cut_sec": round(min(durs), 2) if durs else 0,
                   "max_cut_sec": round(max(durs), 2) if durs else 0,
                   "style": "jump-cut cepat" if med < 3.5 else "cut sedang",
                   "cut_points_sec": cut_points},
        "camera": top((s.get("camera_movement") for s in scenes)),
        "zoom_moments": zoom_moments,
        "lighting": lighting_summary,
        "beat":  {"bpm": d.get("bpm"), "on_beat_ratio": round(beat_on/len(scenes), 2) if scenes else 0},
        "captions": {"n_segments": len(segs), "words_avg": ss.get("word_count_avg"),
                     "speed": ss.get("speed"), "srt_file": base + ".srt",
                     "total_chars": sum(len(s.get("text","")) for s in segs)},
        "hook": {"opening_semantic": scenes[0].get("semantic") if scenes else None,
                 "opening_dur_sec": round(durs[0], 2) if durs else None,
                 "strong_hook_count": len(strong), "strong_hook_timestamps": strong[:20]},
        "clip_semantics": top((s.get("semantic") for s in scenes), 8),
        "emotion_signal_noisy": top((s.get("emotion") for s in scenes)),
        "phases": ph,
        "segments": segments,
    }

    # tulis SRT + blueprint json + cutlist (satu timestamp/baris, utk otomasi split VN)
    open(base + ".srt", "w").write(build_srt(segs))
    json.dump(bp, open(base + ".vn-blueprint.json", "w"), ensure_ascii=False, indent=2)
    open(base + ".cutlist.txt", "w").write("\n".join(f"{t:.2f}" for t in cut_points) + "\n")
    # rencana per-segmen utk orchestrator vn_reproduce.py
    json.dump({"segments": segments, "aspect_ratio": ratio_lab}, open(base + ".segments.json", "w"),
              ensure_ascii=False, indent=1)

    # recipe markdown (langkah VN + storyboard)
    r = []
    r.append(f"# Cetak-biru reproduksi VN — {ir_basename}\n")
    r.append(f"Target: **fidelity struktural** (kerangka), bukan pixel-identik. "
             f"Durasi {bp['format']['duration_mmss']} ({bp['format']['duration_sec']}s), "
             f"{'LONG-FORM' if bp['format']['long_form'] else 'short-form'}.\n")
    r.append("## Langkah build di VN (Infinix)\n")
    r.append(f"1. **Rasio** (`llFrameType`): {ratio_lab}."
             + ("" if ratio_known else " ⚠️ IR tak simpan resolusi — konfirmasi dari sumber; default reel = 9:16.") + "\n")
    r.append(f"2. **Impor footage** lalu potong (`editor_toolbar_split`) mengikuti ritme "
             f"**{bp['pacing']['style']}** (median {bp['pacing']['median_cut_sec']}s/cut, "
             f"{bp['pacing']['cuts']} cut + {bp['pacing']['fades']} fade). Jump-cut = buang jeda antar kalimat. "
             f"**Titik-cut presisi ({len(cut_points)}) di `{os.path.basename(base)}.cutlist.txt`** (satu detik/baris) "
             f"— split di tiap timestamp; tiap fase punya kepadatan cut sendiri (lihat storyboard).\n")
    r.append(f"3. **Caption**: impor `{os.path.basename(base)}.srt` via `flAddAddSubtitlesFormSRT` "
             f"({bp['captions']['n_segments']} segmen, ~{bp['captions']['words_avg']} kata, {bp['captions']['speed']}). "
             f"Caption menerus = alat retensi utama video ini.\n")
    r.append(f"4. **Musik + beat**: bpm **{bp['beat']['bpm']}**, {int(bp['beat']['on_beat_ratio']*100)}% cut on-beat "
             f"→ tambah musik lalu beat-sync (`UseMusicDetailActivity`→Ketukan, atau AutoCut).\n")
    nzi = sum(1 for z in zoom_moments if z['dir'] == 'zoom_in')
    nzo = sum(1 for z in zoom_moments if z['dir'] == 'zoom_out')
    nzq = sum(1 for z in zoom_moments if z['dir'] == 'zoom')  # IR lama, arah tak diketahui
    zline = (f"5. **Dinamika kamera** {json.dumps(bp['camera'], ensure_ascii=False)}. "
             f"**Zoom: {len(zoom_moments)} momen** ({nzi} in→`Perbesar`, {nzo} out→`Perkecil`"
             + (f", {nzq} arah-tak-diketahui (IR lama)" if nzq else "") + "). "
             f"Terapkan `editor_toolbar_clipZoom` per arah di timestamp momen (lihat `zoom_moments` di blueprint).")
    if zoom_moments:
        zline += " Momen: " + ", ".join(f"{z['t']}s→{z['vn']}" for z in zoom_moments[:12])
        if len(zoom_moments) > 12: zline += " …"
    r.append(zline + "\n")
    if lighting_summary:
        ls = lighting_summary
        bl = next(iter(ls["brightness"]), "normal"); cl = next(iter(ls["contrast"]), "normal"); tl = next(iter(ls["temperature"]), "neutral")
        adj = []
        if bl == "dark":   adj.append("naikkan **Kecerahan/Eksposur**")
        elif bl == "bright": adj.append("turunkan **Kecerahan/Eksposur**")
        if cl == "low":    adj.append("naikkan **Kontras**")
        elif cl == "high": adj.append("turunkan **Kontras**")
        if tl == "warm":   adj.append("geser **Suhu** ke hangat")
        elif tl == "cool": adj.append("geser **Suhu** ke dingin")
        adj_txt = ("; ".join(adj) or "biarkan (sudah netral/normal)")
        r.append(f"6. **Pencahayaan** (dominan: {bl}/{cl}/{tl}; rata brightness {ls['avg_brightness']}, "
                 f"contrast {ls['avg_contrast']}, warmth {ls['avg_warmth']}) → VN **Adjust** ("
                 f"`editor_toolbar_filter`→Sesuaikan): {adj_txt}. Terapkan per-klip untuk scene yang menyimpang.\n")
    else:
        r.append("6. **Pencahayaan**: IR ini belum punya data pencahayaan (analyzer lama) — re-analisa untuk dapat panduan Adjust.\n")
    r.append(f"7. **Hook** (3 detik pertama menentukan): buka dengan **{bp['hook']['opening_semantic']}** "
             f"({bp['hook']['opening_dur_sec']}s). {bp['hook']['strong_hook_count']} momen 'strong hook' di "
             f"detik: {bp['hook']['strong_hook_timestamps'][:10]} — jadikan titik tekanan/emphasis.\n")
    r.append(f"\n## Storyboard fase ({len(scenes)} scene → fase yang bisa diikuti)\n")
    r.append("| # | mulai | durasi | cut | rata cut | jenis konten | emosi(CLIP,noisy) | kamera |\n|---|---|---|---|---|---|---|---|")
    for i, p in enumerate(ph, 1):
        r.append(f"| {i} | {p['start']}s | {p['dur_sec']}s | {p['n_cuts']} | {p['avg_cut_sec']}s | "
                 f"{p['semantic']} | {p['emotion']} | {'/'.join(p['camera'].keys())} |")
    r.append(f"\n_{len(ph)} fase. Sinyal semantic/emotion dari CLIP zero-shot = ARAH, bukan kebenaran mutlak._\n")
    if d.get("short_of"):
        so = d["short_of"]
        r.append(f"\n## Catatan SHORT (potongan dari video sumber)\n")
        r.append(f"Short ini = potongan {so['source_start_sec']}s–{so['source_end_sec']}s dari video sumber "
                 f"(fase '{so['semantic']}', alasan Gemini: {so['reason']}). Setelah scene terakhir di atas, "
                 f"**tahan frame terakhir / extend b-roll ~{so['cta_hold_sec']:.1f} detik** utk caption CTA "
                 f"penutup (\"{so['cta_text']}\") -- sudah ada di `.srt` ini TAPI di LUAR storyboard scene "
                 f"(nol footage asli utk durasi itu, sengaja). **WAJIB render vertikal 9:16** (lihat "
                 f"`source.aspect_ratio` di `.vn-blueprint.json`, sudah {ratio_lab}) utk lolos klasifikasi "
                 f"YouTube Shorts/FB Reels, BUKAN landscape seperti video utama.\n")
    open(base + ".vn-recipe.md", "w").write("\n".join(r))

    # alur cerita naratif (OTOMATIS tiap analisa — lihat build_story_script)
    story = build_story_script(scenes, segs, ph, bp, base)
    open(base + ".story-script.md", "w").write(story)

    # ringkasan stdout
    print(f"IR: {ir_basename}  |  durasi {bp['format']['duration_mmss']}  |  rasio {ratio_lab}  |  base={os.path.basename(base)}")
    print(f"pacing: {bp['pacing']['n_scenes']} scene, {bp['pacing']['cuts']} cut/{bp['pacing']['fades']} fade, "
          f"median {bp['pacing']['median_cut_sec']}s ({bp['pacing']['style']})")
    print(f"beat: bpm {bp['beat']['bpm']}, {int(bp['beat']['on_beat_ratio']*100)}% on-beat")
    print(f"caption: {bp['captions']['n_segments']} segmen -> {base}.srt")
    print(f"hook: buka '{bp['hook']['opening_semantic']}', {bp['hook']['strong_hook_count']} strong-hook")
    print(f"fase storyboard: {len(ph)}")
    print(f"tulis: {base}.srt , {base}.vn-blueprint.json , {base}.vn-recipe.md , {base}.story-script.md")
    return bp, ph


if __name__ == "__main__":
    main()
