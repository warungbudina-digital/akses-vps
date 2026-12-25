#!/usr/bin/env python3
"""Auto-discover video YouTube trending/viral via YouTube Data API v3 resmi
(bukan scraping) → DB-VPS `trend.youtube_discovery_{video,snapshot}`.

Beda dari social_trend.py (yt_fetch): itu memantau WATCHLIST akun tetap
(RSS+/about, tanpa API key). Script ini SEBALIKNYA — tak ada watchlist,
menemukan video BARU dari channel SEMBARANGAN lewat dua jalur:
  - trending : videos.list?chart=mostPopular (1 unit/call) — trending resmi
    per region+kategori.
  - search   : search.list (100 unit/call) + videos.list detail (1 unit/
    call per ≤50 id) — kata kunci niche (lihat youtube_discover_config.json),
    dibatasi publishedAfter supaya hanya video baru yg relevan.
Kandidat ditulis ke tabel sendiri (youtube_discovery_schema.sql), BUKAN
trend.social_post — lihat alasan di kepala file schema itu (tak ada baseline
per-akun utk video dari channel sembarangan).

Kredensial: API KEY (bukan OAuth token upload punya premiere_pipeline.py —
itu di project GCP yg sama tapi scope beda & refresh token-nya kedaluwarsa
~7 hari krn app masih mode Testing, tak cocok dipakai cron tak-berpenjaga).
Taruh key polos (satu baris, tanpa newline ganda) di:
    ~/.config/clawapp810-youtube/api_key.txt
Generate di GCP Console project `claw-app-515506` (YouTube Data API v3 sudah
aktif di situ) → Credentials → Create API key → restrict ke "YouTube Data
API v3" saja.

Pakai:
    youtube_discover.py                    # run penuh (cron): trending+search
    youtube_discover.py --only trending
    youtube_discover.py --only search
    youtube_discover.py --dry-run          # fetch+print, tak tulis DB
    youtube_discover.py --check "kata kunci"   # tes 1 query search, tak tulis DB
Exit: 0 ok · 1 semua sumber gagal (termasuk API key tak ada/invalid).
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "youtube_discover_config.json")
API_KEY_FILE = os.path.expanduser("~/.config/clawapp810-youtube/api_key.txt")
API_BASE = "https://www.googleapis.com/youtube/v3"
DB_CMD = ["ssh", "-o", "BatchMode=yes", "db-vps",
          "sudo -n -u postgres psql -d scraper -v ON_ERROR_STOP=1 -q -f -"]


def log(msg):
    print(f"[youtube-discover {dt.datetime.now(dt.timezone.utc):%H:%M:%S}Z] {msg}", flush=True)


def q(v):
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return str(v)
    return "'" + str(v).replace("\x00", "").replace("'", "''") + "'"


def q_arr(items):
    return "ARRAY[" + ",".join(q(i) for i in items) + "]::text[]" if items else "'{}'::text[]"


def run_sql(sql, dry):
    if dry:
        return
    p = subprocess.run(DB_CMD, input="SET ROLE scraper;\n" + sql, text=True,
                       capture_output=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError("psql gagal: " + p.stderr.strip()[-400:])


def api_key():
    try:
        k = open(API_KEY_FILE).read().strip()
    except FileNotFoundError:
        raise RuntimeError(f"API key tak ditemukan di {API_KEY_FILE} — lihat docstring utk cara generate.")
    if not k:
        raise RuntimeError(f"API key kosong di {API_KEY_FILE}")
    return k


def http_json(url, params):
    full = url + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(full, timeout=25) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(body)["error"]["message"]
        except Exception:
            msg = body[:200]
        raise RuntimeError(f"HTTP {e.code}: {msg}")


def parse_duration(iso):
    """'PT1M30S' -> 90 detik. None kalau kosong/tak cocok."""
    if not iso:
        return None
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", iso)
    if not m:
        return None
    h, mn, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mn * 60 + s


def video_from_item(item):
    """Parse 1 item videos.list (part=snippet,contentDetails,statistics) -> dict."""
    sn = item.get("snippet", {})
    cd = item.get("contentDetails", {})
    st = item.get("statistics", {})
    return {
        "video_id": item["id"],
        "channel_id": sn.get("channelId"),
        "channel_title": sn.get("channelTitle"),
        "title": sn.get("title"),
        "description": (sn.get("description") or "")[:2000],
        "published_at": sn.get("publishedAt"),
        "duration_sec": parse_duration(cd.get("duration")),
        "category_id": sn.get("categoryId"),
        "tags": sn.get("tags") or [],
        "url": f"https://www.youtube.com/watch?v={item['id']}",
        "view_count": int(st["viewCount"]) if "viewCount" in st else None,
        "like_count": int(st["likeCount"]) if "likeCount" in st else None,
        "comment_count": int(st["commentCount"]) if "commentCount" in st else None,
    }


def videos_list(ids, key):
    """videos.list batch (<=50 id/call, 1 unit/call terlepas jumlah id)."""
    out = []
    for i in range(0, len(ids), 50):
        batch = ids[i:i + 50]
        d = http_json(f"{API_BASE}/videos", {
            "part": "snippet,contentDetails,statistics",
            "id": ",".join(batch), "key": key})
        out.extend(video_from_item(it) for it in d.get("items", []))
    return out


def fetch_trending(region, category, max_results, key):
    """videos.list?chart=mostPopular -- 1 unit/call, sudah lengkap snippet+stats."""
    d = http_json(f"{API_BASE}/videos", {
        "part": "snippet,contentDetails,statistics", "chart": "mostPopular",
        "regionCode": region, "videoCategoryId": category,
        "maxResults": max_results, "key": key})
    return [video_from_item(it) for it in d.get("items", [])]


def fetch_search(query, published_after_hours, max_results, key):
    """search.list (100 unit) -> id video -> videos.list detail (1 unit/batch)."""
    after = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=published_after_hours)) \
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    d = http_json(f"{API_BASE}/search", {
        "part": "snippet", "q": query, "type": "video", "order": "viewCount",
        "publishedAfter": after, "maxResults": max_results, "key": key})
    ids = [it["id"]["videoId"] for it in d.get("items", []) if it.get("id", {}).get("videoId")]
    if not ids:
        return []
    return videos_list(ids, key)


def save(run_id, video, source, rank, dry):
    sql = f"""INSERT INTO trend.youtube_discovery_video
      (video_id, channel_id, channel_title, title, description, published_at,
       duration_sec, category_id, tags, url, first_seen_via)
      VALUES ({q(video['video_id'])}, {q(video['channel_id'])}, {q(video['channel_title'])},
              {q(video['title'])}, {q(video['description'])}, {q(video['published_at'])},
              {q(video['duration_sec'])}, {q(video['category_id'])}, {q_arr(video['tags'])},
              {q(video['url'])}, {q(source.split(':', 1)[0])})
      ON CONFLICT (video_id) DO UPDATE SET
        channel_title = EXCLUDED.channel_title, title = EXCLUDED.title,
        description = EXCLUDED.description,
        duration_sec = COALESCE(trend.youtube_discovery_video.duration_sec, EXCLUDED.duration_sec),
        tags = EXCLUDED.tags;
    INSERT INTO trend.youtube_discovery_snapshot
      (run_id, video_id, source, rank, view_count, like_count, comment_count)
      VALUES ({q(run_id)}, {q(video['video_id'])}, {q(source)}, {q(rank)},
              {q(video['view_count'])}, {q(video['like_count'])}, {q(video['comment_count'])});"""
    run_sql(sql, dry)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["trending", "search"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--check", metavar="QUERY")
    args = ap.parse_args()
    cfg = json.load(open(CONFIG))

    try:
        key = api_key()
    except RuntimeError as e:
        log(f"FATAL: {e}")
        return 1

    if args.check:
        try:
            vids = fetch_search(args.check, cfg["search_published_after_hours"],
                                 cfg["search_max_results"], key)
        except RuntimeError as e:
            log(f"--check gagal: {e}")
            return 1
        for v in vids:
            log(f"{v['video_id']} · {v['channel_title']} · {v['title'][:60]!r} "
                f"· views={v['view_count']} · durasi={v['duration_sec']}s · {v['published_at']}")
        log(f"{len(vids)} video (query {args.check!r}, tak ditulis DB)")
        return 0

    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    units_spent = 0
    ok_sources, fail_sources = 0, 0
    seen = set()  # (video_id, source) -- cegah duplikat snapshot dlm 1 run

    def handle_batch(vids, source, units):
        nonlocal units_spent, ok_sources, fail_sources
        units_spent += units
        try:
            for rank, v in enumerate(vids, 1):
                key_seen = (v["video_id"], source)
                if key_seen in seen:
                    continue
                seen.add(key_seen)
                save(run_id, v, source, rank, args.dry_run)
            ok_sources += 1
            log(f"{source}: {len(vids)} video ok")
        except Exception as e:
            fail_sources += 1
            log(f"{source}: GAGAL simpan ({e})")

    if not args.only or args.only == "trending":
        for t in cfg["trending"]:
            source = f"trending:{t['region']}:{t['category']}"
            try:
                vids = fetch_trending(t["region"], t["category"], t["max_results"], key)
            except RuntimeError as e:
                fail_sources += 1
                log(f"{source}: GAGAL fetch ({e})")
                continue
            handle_batch(vids, source, 1)
            time.sleep(1)

    if not args.only or args.only == "search":
        for query in cfg["search_queries"]:
            source = f"search:{query}"
            try:
                vids = fetch_search(query, cfg["search_published_after_hours"],
                                     cfg["search_max_results"], key)
            except RuntimeError as e:
                fail_sources += 1
                log(f"{source}: GAGAL fetch ({e})")
                continue
            handle_batch(vids, source, 101)  # 100 search + ~1 videos.list
            time.sleep(2)

    log(f"ringkasan: {ok_sources} sumber ok · {fail_sources} gagal · "
        f"~{units_spent} unit kuota terpakai run ini")
    return 0 if ok_sources else 1


if __name__ == "__main__":
    sys.exit(main())
