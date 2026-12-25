#!/usr/bin/env python3
"""Laporan HARIAN kandidat video viral YouTube hasil auto-discover
(`youtube_discover.py` -> trend.youtube_discovery_*) -> Markdown + Telegram.

Beda dari social_trend_report.py (MINGGUAN, akun watchlist, ranking per-
pengikut): laporan ini HARIAN -- video viral basi dlm hitungan hari, beda
sifat dari akun watchlist yg performanya stabil mingguan. Tak ada baseline
per-akun (channel sembarangan, bukan watchlist) jadi ranking pakai
**view-velocity** (views ÷ jam sejak tayang) sbg proxy objektif seberapa
cepat video itu "meledak" -- bukan views mentah (video lama menang telak)
atau rasio per-pengikut (channel acak, followers count tak dipanen di sini).

Kandidat yg URL-nya SUDAH ada di media.video_ingest (artinya sudah pernah
di-submit manual ke analyzer .50 lewat input.html) DIKECUALIKAN dari
laporan -- ini laporan "mana yg BELUM dipertimbangkan", bukan daftar ulang.

✅ 2026-12-25 — FILTER SKOR (permintaan user "dapat url yang tepat"): 3 sub-
skor 1..5 digabung tertimbang (bobot & ambang di youtube_discover_config.json
blok "scoring", bisa disetel tanpa ubah kode -- pola sama scorecard.config.json
punya viral_scorecard.py):
  - **Relevansi** (bobot default 0.5, paling besar -- "tepat" = relevan dulu,
    baru viral): jumlah niche_keywords yg cocok di title+description+tags.
  - **Engagement** (0.25): (like+komentar) ÷ views -- sinyal kualitas intrinsik,
    tak butuh baseline per-akun spt viral_scorecard asli.
  - **Velocity** (0.25): views ÷ jam sejak tayang (skala log, lihat bucket_score).
Kandidat dgn skor total < min_score **DIBUANG** dari laporan (bukan cuma
diurutkan ulang) -- itu bedanya "filter" dari sekadar ranking sebelumnya.

Pakai:
  youtube_discover_report.py                 # tulis reports/youtube-discovery-<tgl>.md
  youtube_discover_report.py --hours 48       # jendela snapshot (default 24)
  youtube_discover_report.py --telegram       # juga kirim ringkasan ke Telegram
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "youtube_discover_config.json")
REPORTS = os.path.join(HERE, "reports")
TELEGRAM = os.path.expanduser("~/akses-vps/backup/send-telegram.sh")
WITA = dt.timezone(dt.timedelta(hours=8))
DB_CMD = ["ssh", "-o", "BatchMode=yes", "db-vps",
          "sudo -n -u postgres psql -d scraper -v ON_ERROR_STOP=1 -At -f -"]

QUERY = """
SELECT json_build_object('candidates', (SELECT coalesce(json_agg(x), '[]') FROM (
  SELECT v.video_id, v.channel_title, v.title, v.description, v.tags, v.url,
         v.published_at, v.duration_sec, v.category_id,
         s.view_count, s.like_count, s.comment_count, s.source, s.taken_at
  FROM trend.youtube_discovery_video v
  JOIN LATERAL (
    SELECT * FROM trend.youtube_discovery_snapshot s2
    WHERE s2.video_id = v.video_id ORDER BY taken_at DESC LIMIT 1
  ) s ON true
  WHERE s.taken_at > now() - make_interval(hours => %(hours)d)
    AND NOT EXISTS (
      SELECT 1 FROM media.video_ingest vi
      WHERE vi.platform = 'youtube' AND vi.external_id = v.video_id)
) x));
"""


def fetch(hours):
    p = subprocess.run(DB_CMD, input=QUERY % {"hours": hours}, text=True,
                       capture_output=True, timeout=120)
    if p.returncode != 0:
        sys.exit("query gagal: " + p.stderr.strip()[-400:])
    out = p.stdout
    return json.loads(out[out.index("{"): out.rindex("}") + 1])["candidates"]


def fmt(n):
    if n is None:
        return "–"
    for unit, div in (("jt", 1e6), ("rb", 1e3)):
        if abs(n) >= div:
            return f"{n / div:.1f}{unit}".replace(".0", "")
    return str(int(n))


def enrich(candidates, now):
    for c in candidates:
        pub = dt.datetime.fromisoformat(c["published_at"].replace("Z", "+00:00")) if c.get("published_at") else None
        hrs = max((now - pub).total_seconds() / 3600, 1) if pub else None
        c["hours_since_pub"] = hrs
        c["velocity"] = (c["view_count"] / hrs) if hrs and c.get("view_count") is not None else None
    return candidates


def bucket_score(value, buckets):
    """value -> 1..5 via 4 ambang menaik (buckets[0..3]). value None -> 1
    (bukan skor tertinggi -- data hilang tak boleh menang lewat kekosongan)."""
    if value is None:
        return 1
    score = 1
    for b in buckets:
        if value >= b:
            score += 1
    return min(score, 5)


def relevance_count(c, keywords):
    text = " ".join([c.get("title") or "", c.get("description") or "",
                      " ".join(c.get("tags") or [])]).lower()
    return sum(1 for k in keywords if k in text)


def score_candidate(c, cfg):
    s = cfg["scoring"]
    engagement = (((c.get("like_count") or 0) + (c.get("comment_count") or 0)) / c["view_count"]) \
        if c.get("view_count") else None
    c["s_relevance"] = bucket_score(relevance_count(c, s["niche_keywords"]), s["relevance_buckets"])
    c["s_engagement"] = bucket_score(engagement, s["engagement_buckets"])
    c["s_velocity"] = bucket_score(c.get("velocity"), s["velocity_buckets"])
    w = s["weights"]
    c["total_score"] = (c["s_relevance"] * w["relevance"] + c["s_engagement"] * w["engagement"]
                         + c["s_velocity"] * w["velocity"])
    return c


def table(rows, cols):
    head = "| " + " | ".join(c[0] for c in cols) + " |\n|" + "---|" * len(cols) + "\n"
    return head + "".join("| " + " | ".join(c[1](r) for c in cols) + " |\n" for r in rows)


def group_of(c):
    """'trending' (kategori Tech umum, view tinggi tapi belum tentu niche) vs
    'niche' (hasil search query AI/automation, lihat youtube_discover_config.json)
    -- SENGAJA diranking terpisah: digabung 1 daftar, trending umum selalu
    menang views/jam dan mengubur kandidat niche (keputusan user 25/12)."""
    return "trending" if c["source"].startswith("trending:") else "niche"


def section(ranked, title, note):
    out = [f"## {title}", f"_{note}_\n"]
    if not ranked:
        out.append("_Tidak ada kandidat lolos filter skor._\n")
        return out
    out.append(table(ranked, [
        ("Channel", lambda c: (c["channel_title"] or "–")[:30].replace("|", "/")),
        ("Judul", lambda c: (c["title"] or "–")[:60].replace("|", "/")),
        ("Views", lambda c: fmt(c["view_count"])),
        ("Views/jam", lambda c: fmt(c["velocity"])),
        ("Skor", lambda c: f"{c['total_score']:.1f} (R{c['s_relevance']}/E{c['s_engagement']}/V{c['s_velocity']})"),
        ("Durasi", lambda c: f"{c['duration_sec']}dtk" if c.get("duration_sec") else "–"),
        ("Sumber", lambda c: c["source"]),
        ("Link", lambda c: f"[buka]({c['url']})")]))
    return out


def build_md(ranked, hours, now, min_score, dropped):
    out = [f"# Kandidat video viral YouTube (auto-discover)",
           f"_Dibuat {now.astimezone(WITA):%d %b %Y %H:%M} WITA · jendela {hours} jam · "
           f"{len(ranked)} kandidat lolos filter skor ≥{min_score} "
           f"({dropped} dibuang, belum pernah di-submit ke analyzer)_\n",
           "_Skor = Relevansi(R)·0.5 + Engagement(E)·0.25 + Velocity(V)·0.25, "
           "tiap sub-skor 1..5 -- lihat docstring utk detail bucket._\n"]
    if not ranked:
        out.append("_Tidak ada kandidat lolos filter di jendela ini._\n")
        return "\n".join(out)
    niche = [c for c in ranked if group_of(c) == "niche"]
    trending = [c for c in ranked if group_of(c) == "trending"]
    out += section(niche, "🎯 Niche AI/automation (urut skor)",
                   "hasil search query -- paling relevan buat konten")
    out += section(trending, "📈 Trending umum kategori Tech (urut skor)",
                   "ID+US chart=mostPopular -- viral tapi belum tentu relevan niche")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--telegram", action="store_true")
    args = ap.parse_args()

    cfg = json.load(open(CONFIG))
    now = dt.datetime.now(dt.timezone.utc)
    candidates = [score_candidate(c, cfg) for c in enrich(fetch(args.hours), now)]
    min_score = cfg["scoring"]["min_score"]
    passed = [c for c in candidates if c["total_score"] >= min_score]
    dropped = len(candidates) - len(passed)
    ranked_all = sorted(passed, key=lambda c: -c["total_score"])

    md = build_md(ranked_all, args.hours, now, min_score, dropped)
    os.makedirs(REPORTS, exist_ok=True)
    path = os.path.join(REPORTS, f"youtube-discovery-{dt.datetime.now(WITA):%Y-%m-%d}.md")
    open(path, "w").write(md)
    print(path)

    if args.telegram:
        lines = [f"🔍 Kandidat video viral YouTube ({args.hours} jam terakhir, auto-discover)",
                 f"{len(ranked_all)} lolos filter skor ≥{min_score} ({dropped} dibuang)"]
        if not ranked_all:
            lines.append("Tidak ada kandidat lolos filter.")

        def fmt_item(c):
            vel = f"{fmt(c['velocity'])} views/jam" if c.get("velocity") is not None else "velocity n/a"
            return (f"• {(c['channel_title'] or '–')[:25]} — {(c['title'] or '–')[:55]}\n"
                    f"  skor {c['total_score']:.1f} · {fmt(c['view_count'])} views · {vel} · {c['url']}")

        niche = [c for c in ranked_all if group_of(c) == "niche"]
        trending = [c for c in ranked_all if group_of(c) == "trending"]
        lines.append(f"\n🎯 Niche AI/automation ({len(niche)}):")
        lines += [fmt_item(c) for c in niche[:args.top]] or ["  (kosong)"]
        lines.append(f"\n📈 Trending umum Tech ({len(trending)}):")
        lines += [fmt_item(c) for c in trending[:args.top]] or ["  (kosong)"]
        lines.append(f"\nLaporan lengkap: {path}")
        rc = subprocess.run([TELEGRAM, "\n".join(lines)], timeout=60).returncode
        print("telegram:", "terkirim" if rc == 0 else f"GAGAL (rc={rc})")
        if rc != 0:
            sys.exit(1)


if __name__ == "__main__":
    main()
