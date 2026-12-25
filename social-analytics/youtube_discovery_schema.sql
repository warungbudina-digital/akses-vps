-- Tabel kandidat auto-discover YouTube (trending + search niche via YouTube Data
-- API v3, lihat youtube_discover.py) di DB-VPS db `scraper`, schema `trend`.
-- Idempoten. Pakai: cat youtube_discovery_schema.sql | ssh db-vps 'sudo -n -u postgres psql -d scraper -v ON_ERROR_STOP=1 -f -'
--
-- SENGAJA tabel BARU, bukan reuse trend.social_post/social_post_snapshot:
-- kolom `handle` di sana NOT NULL dan viral_scorecard.py menghitung
-- TrendJacking sbg plays/median-plays-PER-HANDLE (baseline riwayat akun yg
-- sudah di-watchlist) -- video hasil auto-discover datang dari channel
-- SEMBARANGAN (bukan akun watchlist persisten), jadi tak punya baseline itu.
-- Video dim (youtube_discovery_video) + snapshot per-run (youtube_discovery_
-- snapshot) sengaja dipisah, pola sama trend.social_post/_snapshot, supaya
-- view-velocity (views / jam sejak publish) bisa dihitung lintas beberapa run
-- tanpa baseline per-akun.
SET ROLE scraper;
CREATE SCHEMA IF NOT EXISTS trend;

CREATE TABLE IF NOT EXISTS trend.youtube_discovery_video (
  video_id       text        PRIMARY KEY,
  channel_id     text        NOT NULL,
  channel_title  text,
  title          text,
  description    text,
  published_at   timestamptz,
  duration_sec   integer,
  category_id    text,
  tags           text[]      NOT NULL DEFAULT '{}',
  url            text,
  first_seen     timestamptz NOT NULL DEFAULT now(),
  first_seen_via text                      -- 'trending' | 'search'
);

CREATE TABLE IF NOT EXISTS trend.youtube_discovery_snapshot (
  id            bigserial   PRIMARY KEY,
  run_id        text        NOT NULL,
  video_id      text        NOT NULL REFERENCES trend.youtube_discovery_video(video_id) ON DELETE CASCADE,
  taken_at      timestamptz NOT NULL DEFAULT now(),
  source        text        NOT NULL,      -- mis. 'trending:ID:28' atau 'search:ai tools'
  rank          integer,                   -- posisi di hasil trending/search (kalau ada)
  view_count    bigint,
  like_count    bigint,
  comment_count bigint
);
CREATE INDEX IF NOT EXISTS youtube_discovery_snapshot_idx ON trend.youtube_discovery_snapshot (video_id, taken_at DESC);
CREATE INDEX IF NOT EXISTS youtube_discovery_snapshot_run_idx ON trend.youtube_discovery_snapshot (run_id);
