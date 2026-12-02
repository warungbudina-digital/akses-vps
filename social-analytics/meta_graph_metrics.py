#!/usr/bin/env python3
"""Panen metrik via Meta Graph API: akun+konten sendiri (profil manapun yg
punya kredensial, lihat --profile) ke creator.*, plus Business Discovery
kompetitor niche-nya sendiri (kalau ada) ke trend.social_account_snapshot.

(2026-11-18, permintaan user) Digeneralisasi dari hardcode 1 akun (Clipper
gogobud) -> generik per --profile, supaya jalan utk akun MANAPUN yg progress
ke depan, bukan cuma satu. Konfigurasi non-token (lokasi file kredensial,
IG business id kalau tak ada di env file, daftar kompetitor niche) dibaca
dari creator.profile.meta->'graph' (DB-VPS) -- bukan hardcode Python lagi.

Kredensial: ~/.config/<env_dir>/app.env (PAGE_ID, PAGE_ACCESS_TOKEN,
META_APP_ID, META_APP_SECRET). Tak pernah di-print/log mentah.

PENTING (insiden 16/11): respons Graph API utk list endpoint (mis. /insights)
menyisipkan access_token di field paging.previous/next. paging DIBUANG
seketika setelah parse JSON, SEBELUM log/insert apa pun menyentuhnya.
"""
import argparse
import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request
import datetime as dt

API = "https://graph.facebook.com/v23.0"
MEDIA_INSIGHT_CANDIDATES = ["impressions", "reach", "saved", "likes", "comments",
                            "shares", "total_interactions", "views"]
DB_CMD = ["ssh", "-o", "BatchMode=yes", "db-vps",
          "sudo -n -u postgres psql -d scraper -v ON_ERROR_STOP=1 -q -f -"]
TELEGRAM = "/home/warungbudina/akses-vps/backup/send-telegram.sh"


def log(msg):
    print(f"[meta-graph-metrics {dt.datetime.now(dt.timezone.utc):%H:%M:%S}Z] {msg}", flush=True)


def load_env(path):
    env = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def assert_no_token_leak(s, token):
    """Jaga-jaga (insiden 16/11): tolak mentah2 kalau token kelihatan di string."""
    if token and token in s:
        raise RuntimeError("REFUSED: token kedeteksi mentah di string yg mau di-log/insert.")
    if "access_token=" in s:
        raise RuntimeError("REFUSED: 'access_token=' kedeteksi mentah (kemungkinan paging URL).")


def graph_get(path, params, token):
    params = dict(params)
    params["access_token"] = token
    url = f"{API}/{path}?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=20) as r:
        raw = r.read().decode()
    data = json.loads(raw)
    # Buang paging SEKETIKA — field itu menyisipkan access_token di URL-nya.
    data.pop("paging", None)
    return data


def q(v):
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("\x00", "").replace("'", "''") + "'"


def run_sql(sql, token):
    assert_no_token_leak(sql, token)
    p = subprocess.run(DB_CMD, input="SET ROLE scraper;\n" + sql, text=True,
                        capture_output=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError("psql gagal: " + p.stderr.strip()[-400:])
    return p.stdout


def get_platform_account_id(profile_id, platform_code, handle, token):
    out = run_sql(
        f"SELECT id FROM creator.platform_account WHERE profile_id={q(profile_id)} "
        f"AND platform_code={q(platform_code)} AND handle={q(handle)};",
        token)
    m = re.search(r"^\s*(\d+)\s*$", out, re.M)
    if not m:
        raise RuntimeError(f"platform_account tak ketemu: {platform_code}/{handle}")
    return int(m.group(1))


def resolve_profile(code):
    """Baca creator.profile (id + meta->'graph') -- TAK butuh token, dijalankan
    SEBELUM env kredensial di-load (lihat docstring modul: konfigurasi non-token
    kini DB-driven, bukan hardcode Python)."""
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", "db-vps",
                         "sudo -n -u postgres psql -d scraper -tAc "
                         f"\"SET ROLE scraper; SELECT id, meta::text FROM creator.profile "
                         f"WHERE code={q(code)};\""],
                        text=True, capture_output=True, timeout=30)
    if p.returncode != 0:
        raise RuntimeError("psql gagal baca creator.profile: " + p.stderr.strip()[-300:])
    # -tAc dgn 2 statement (SET ROLE; SELECT) ikut mencetak ack "SET" di baris
    # sendiri pada sebagian versi psql -- buang baris itu, ambil baris data (ada "|").
    lines = [l for l in p.stdout.strip().splitlines() if "|" in l]
    if not lines:
        raise RuntimeError(f"profile tak ketemu: {code}")
    profile_id_s, meta_s = lines[0].split("|", 1)
    meta = json.loads(meta_s) if meta_s.strip() else {}
    graph = meta.get("graph") or {}
    if not graph.get("env_dir"):
        raise RuntimeError(f"creator.profile.meta.graph.env_dir belum diset utk {code}")
    return int(profile_id_s.strip()), graph


def collect_own_account(token, ig_pa_id, ig_business_id):
    prof = graph_get(ig_business_id, {"fields": "followers_count,follows_count,media_count"}, token)
    insights = graph_get(f"{ig_business_id}/insights",
                          {"metric": "reach,profile_views", "period": "day",
                           "metric_type": "total_value"}, token)
    metrics = {}
    for row in insights.get("data", []):
        row.pop("paging", None)
        metrics[row["name"]] = row.get("total_value", {}).get("value")
    sql = (
        "INSERT INTO creator.account_snapshot "
        "(platform_account_id, captured_at, window_label, followers, reach, impressions, metrics) "
        f"VALUES ({ig_pa_id}, now(), 'graph-api-daily', "
        f"{q(prof.get('followers_count'))}, {q(metrics.get('reach'))}, "
        f"{q(metrics.get('profile_views'))}, {q(json.dumps(metrics))}::jsonb);\n"
        "UPDATE creator.platform_account SET followers=" + q(prof.get("followers_count")) +
        f", following={q(prof.get('follows_count'))}, updated_at=now() WHERE id={ig_pa_id};\n"
    )
    run_sql(sql, token)
    log(f"own account snapshot: followers={prof.get('followers_count')} "
        f"media_count={prof.get('media_count')} reach={metrics.get('reach')} "
        f"profile_views={metrics.get('profile_views')}")


def collect_own_media(token, ig_pa_id, ig_business_id):
    media = graph_get(f"{ig_business_id}/media",
                       {"fields": "id,caption,media_type,timestamp,like_count,comments_count,permalink",
                        "limit": 25}, token)
    inserts = []
    for item in media.get("data", []):
        extra = {}
        for m in MEDIA_INSIGHT_CANDIDATES:
            try:
                r = graph_get(f"{item['id']}/insights", {"metric": m}, token)
                for row in r.get("data", []):
                    row.pop("paging", None)
                    vals = row.get("values", [])
                    if vals:
                        extra[row["name"]] = vals[-1].get("value")
            except Exception:
                pass  # metrik itu tak berlaku utk media_type ini — lewati, jangan gagalkan baris
        inserts.append(
            "INSERT INTO creator.content_item "
            "(platform_account_id, platform_code, content_type, external_id, permalink, "
            "caption, published_at, reach, impressions, reactions, comments, metrics) "
            f"VALUES ({ig_pa_id}, 'instagram', {q(item.get('media_type', '').lower())}, "
            f"{q(item['id'])}, {q(item.get('permalink'))}, {q(item.get('caption'))}, "
            f"{q(item.get('timestamp'))}, {q(extra.get('reach'))}, {q(extra.get('impressions'))}, "
            f"{q(item.get('like_count'))}, {q(item.get('comments_count'))}, {q(json.dumps(extra))}::jsonb) "
            "ON CONFLICT (platform_account_id, external_id) DO UPDATE SET "
            "reach=EXCLUDED.reach, impressions=EXCLUDED.impressions, "
            "reactions=EXCLUDED.reactions, comments=EXCLUDED.comments, "
            "metrics=EXCLUDED.metrics, captured_at=now();"
        )
    if inserts:
        run_sql("\n".join(inserts), token)
    log(f"own media: {len(media.get('data', []))} item diproses")


def collect_competitors(token, ig_business_id, competitors):
    if not competitors:
        log("competitor: tak ada competitors_instagram di creator.profile.meta.graph utk profil ini — skip "
            "(niche belum punya watchlist terverifikasi, lihat [[project_viral_scorecard_audit]])")
        return
    run_id = dt.datetime.now(dt.timezone.utc).strftime("graphapi-%Y%m%dT%H%M%SZ")
    rows = []
    for handle in competitors:
        try:
            r = graph_get(ig_business_id,
                          {"fields": f"business_discovery.username({handle})"
                                     "{username,followers_count,media_count,name}"}, token)
            bd = r.get("business_discovery")
            if not bd:
                rows.append(f"INSERT INTO trend.social_account_snapshot "
                            f"(run_id, platform, handle, status, error) VALUES "
                            f"({q(run_id)}, 'instagram', {q(handle)}, 'error', "
                            f"'business_discovery kosong (mungkin akun non-business/creator)');")
                continue
            rows.append(
                "INSERT INTO trend.social_account_snapshot "
                "(run_id, platform, handle, status, name, followers, posts) VALUES "
                f"({q(run_id)}, 'instagram', {q(handle)}, 'ok', {q(bd.get('name'))}, "
                f"{q(bd.get('followers_count'))}, {q(bd.get('media_count'))});")
            log(f"competitor {handle}: followers={bd.get('followers_count')} "
                f"media_count={bd.get('media_count')}")
        except Exception as e:
            rows.append(f"INSERT INTO trend.social_account_snapshot "
                        f"(run_id, platform, handle, status, error) VALUES "
                        f"({q(run_id)}, 'instagram', {q(handle)}, 'error', {q(str(e)[:300])});")
            log(f"competitor {handle}: GAGAL — {e}")
    run_sql("\n".join(rows), token)


def check_token_expiry(token, app_id, app_secret, display_name):
    try:
        r = graph_get("debug_token", {"input_token": token}, f"{app_id}|{app_secret}")
        data = r.get("data", {})
        exp = data.get("data_access_expires_at")
        if not exp:
            return
        remain_days = (exp - dt.datetime.now(dt.timezone.utc).timestamp()) / 86400
        log(f"token data_access_expires_at: {dt.datetime.fromtimestamp(exp, dt.timezone.utc)} "
            f"({remain_days:.1f} hari lagi)")
        if remain_days < 14:
            subprocess.run([TELEGRAM,
                             f"⚠️ Meta Graph API token ({display_name}) habis akses data dlm "
                             f"{remain_days:.1f} hari ({dt.datetime.fromtimestamp(exp, dt.timezone.utc):%Y-%m-%d}). "
                             f"Perlu re-consent via Graph API Explorer."],
                            timeout=20)
    except Exception as e:
        log(f"cek expiry gagal (non-fatal): {e}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Panen metrik Graph API (akun sendiri + kompetitor niche) utk 1 profil")
    ap.add_argument("--profile", required=True,
                     help="code di creator.profile, mis. profil-clippergogobud (lihat meta.graph utk konfigurasi)")
    args = ap.parse_args()

    profile_id, graph = resolve_profile(args.profile)
    env = load_env(f"/home/warungbudina/.config/{graph['env_dir']}/app.env")
    TOKEN = env.get("PAGE_ACCESS_TOKEN") or env.get("PAGE_TOKEN")
    if not TOKEN:
        sys.exit(f"GAGAL: tak ada PAGE_ACCESS_TOKEN/PAGE_TOKEN di env {graph['env_dir']}")
    USER_TOKEN = env.get("USER_ACCESS_TOKEN_LONGLIVED", TOKEN)
    IG_BUSINESS_ID = graph.get("ig_user_id") or env.get("IG_BUSINESS_ID") or env.get("IG_USER_ID")
    IG_HANDLE = graph.get("ig_handle") or env.get("IG_HANDLE")
    if not IG_BUSINESS_ID or not IG_HANDLE:
        sys.exit(f"GAGAL: ig_user_id/ig_handle tak ketemu (cek creator.profile.meta.graph atau env {graph['env_dir']})")
    COMPETITORS = graph.get("competitors_instagram") or []
    APP_ID = env.get("META_APP_ID") or env.get("APP_ID")
    APP_SECRET = env.get("META_APP_SECRET") or env.get("APP_SECRET")

    try:
        ig_pa_id = get_platform_account_id(profile_id, "instagram", IG_HANDLE, TOKEN)
        collect_own_account(TOKEN, ig_pa_id, IG_BUSINESS_ID)
        collect_own_media(TOKEN, ig_pa_id, IG_BUSINESS_ID)
        collect_competitors(TOKEN, IG_BUSINESS_ID, COMPETITORS)
        if APP_ID and APP_SECRET:
            check_token_expiry(USER_TOKEN, APP_ID, APP_SECRET, args.profile)
        log("selesai, ok.")
    except Exception as e:
        log(f"GAGAL: {e}")
        sys.exit(1)
