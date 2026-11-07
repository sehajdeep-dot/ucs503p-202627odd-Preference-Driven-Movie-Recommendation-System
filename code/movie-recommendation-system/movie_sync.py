"""
Automatic Movie Database Synchronisation Service for Preference-Driven Movie Recommendation System.
Performs scheduled and on-demand synchronisation between TMDB and local SQLite catalogue.
Maintains sync_logs, respects rate limits with exponential backoff, and ensures single-instance execution.
"""

import os
import re
import sys
import time
import json
import ssl
import random
import sqlite3
import argparse
import threading
import urllib.request
import urllib.parse
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv

# Ensure environment is loaded from application directory or parent
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_DIR = os.path.dirname(BASE_DIR)
load_dotenv(os.path.join(BASE_DIR, ".env"))
if not os.getenv("TMDB_API_TOKEN"):
    load_dotenv(os.path.join(PARENT_DIR, ".env"))

DATA_DIR = os.path.join(BASE_DIR, "data")
TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE_URL = "https://image.tmdb.org/t/p/w500"
SSL_CONTEXT = ssl.create_default_context()

# Standard TMDB Genre Mapping to Canonical Genre Names
TMDB_GENRE_MAP = {
    28: "Action",
    12: "Adventure",
    16: "Animation",
    35: "Comedy",
    80: "Crime",
    99: "Documentary",
    18: "Drama",
    10751: "Children",  # Map TMDB Family to MovieLens Children/Family
    14: "Fantasy",
    36: "History",
    27: "Horror",
    10402: "Musical",
    9648: "Mystery",
    10749: "Romance",
    878: "Sci-Fi",
    10770: "TV Movie",
    53: "Thriller",
    10752: "War",
    37: "Western",
}


def get_db_path():
    env_db = os.getenv("DATABASE_FILE")
    if env_db:
        return env_db
    if os.getenv("VERCEL") or (os.path.exists("/tmp") and os.name != "nt"):
        return "/tmp/movie_users.db"
    return os.path.join(DATA_DIR, "movie_users.db")


def get_db_connection(db_path=None):
    if db_path is None:
        db_path = get_db_path()
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn


class TMDBClient:
    """Robust TMDB API client with rate limiting, timeouts, and exponential backoff."""

    def __init__(self, api_token=None, max_retries=3, base_delay=1.0):
        self.api_token = (api_token or os.getenv("TMDB_API_TOKEN") or "").strip()
        self.max_retries = max_retries
        self.base_delay = base_delay
        self._last_request_time = 0.0
        self._min_interval = 0.25  # Max ~4 requests/second to respect rate limits

    def get(self, endpoint_or_url, params=None):
        if not self.api_token:
            return None

        if endpoint_or_url.startswith("http"):
            url = endpoint_or_url
        else:
            endpoint = endpoint_or_url.lstrip("/")
            url = f"{TMDB_BASE_URL}/{endpoint}"

        query_params = params.copy() if params else {}

        # Support Bearer token and v3 API key styles
        headers = {
            "Accept": "application/json",
            "User-Agent": "Preference-Driven-Movie-Recommender-Sync/2.0",
        }

        if self.api_token.startswith("ey"):
            headers["Authorization"] = f"Bearer {self.api_token}"
        else:
            query_params["api_key"] = self.api_token

        if query_params:
            delim = "&" if "?" in url else "?"
            url = f"{url}{delim}{urllib.parse.urlencode(query_params)}"

        # Rate limiting throttle
        elapsed = time.time() - self._last_request_time
        if elapsed < self._min_interval:
            time.sleep(self._min_interval - elapsed)

        for attempt in range(self.max_retries + 1):
            try:
                self._last_request_time = time.time()
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, context=SSL_CONTEXT, timeout=12) as response:
                    raw_data = response.read().decode("utf-8")
                    return json.loads(raw_data)
            except urllib.error.HTTPError as e:
                # 429 Too Many Requests or 5xx Server Errors -> retry with backoff
                if e.code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    retry_after = e.headers.get("Retry-After")
                    sleep_time = float(retry_after) if retry_after else (self.base_delay * (2 ** attempt) + random.uniform(0.1, 0.5))
                    time.sleep(sleep_time)
                    continue
                # Permanent client error (404, 401, 403)
                return None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if attempt < self.max_retries:
                    sleep_time = self.base_delay * (2 ** attempt) + random.uniform(0.1, 0.5)
                    time.sleep(sleep_time)
                    continue
                return None
            except Exception:
                return None

        return None


class MovieSyncService:
    """Coordinates daily and on-demand synchronisation between TMDB and SQLite."""

    _lock = threading.Lock()
    _sync_running = False

    def __init__(self, db_path=None, client=None):
        self.db_path = db_path or get_db_path()
        self.client = client or TMDBClient()

    def is_lock_active(self):
        """Check whether another sync process or worker is currently active."""
        if MovieSyncService._sync_running:
            return True

        conn = get_db_connection(self.db_path)
        try:
            # Check if there is a running sync started in the last 20 minutes
            twenty_mins_ago = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
            row = conn.execute("""
                SELECT id FROM sync_logs
                WHERE status = 'RUNNING' AND started_at > ?
            """, (twenty_mins_ago,)).fetchone()
            return row is not None
        except Exception:
            return False
        finally:
            conn.close()

    def get_last_successful_sync(self):
        """Return details of the last successful sync run."""
        conn = get_db_connection(self.db_path)
        try:
            row = conn.execute("""
                SELECT id, sync_type, started_at, completed_at, status,
                       records_discovered, records_inserted, records_updated
                FROM sync_logs
                WHERE status = 'SUCCESS'
                ORDER BY id DESC LIMIT 1
            """).fetchone()
            if row:
                return dict(row)
            return None
        except Exception:
            return None
        finally:
            conn.close()

    def extract_genres(self, movie_dict):
        """Extract and map genre list from TMDB movie dict."""
        genres = []
        if "genres" in movie_dict and isinstance(movie_dict["genres"], list):
            for g in movie_dict["genres"]:
                name = g.get("name") if isinstance(g, dict) else str(g)
                if name and name not in genres:
                    genres.append(name)
        elif "genre_ids" in movie_dict and isinstance(movie_dict["genre_ids"], list):
            for gid in movie_dict["genre_ids"]:
                name = TMDB_GENRE_MAP.get(gid)
                if name and name not in genres:
                    genres.append(name)
        return genres

    def upsert_movie(self, conn, movie_dict, is_detailed=False):
        """
        Upsert movie record into SQLite movies table.
        Preserves existing MovieLens mapping and first_seen_at.
        Returns ('inserted' | 'updated' | 'skipped').
        """
        tmdb_id = movie_dict.get("id") or movie_dict.get("tmdb_id")
        if not tmdb_id:
            return "skipped"

        try:
            tmdb_id = int(tmdb_id)
        except (ValueError, TypeError):
            return "skipped"

        # Exclude adult movies and non-movie records
        if movie_dict.get("adult") is True or movie_dict.get("media_type") == "tv":
            return "skipped"

        title = (movie_dict.get("title") or movie_dict.get("original_title") or "").strip()
        if not title:
            return "skipped"

        orig_title = (movie_dict.get("original_title") or title).strip()
        overview = movie_dict.get("overview") or ""
        release_date = movie_dict.get("release_date") or ""
        orig_lang = movie_dict.get("original_language") or "en"
        genres = self.extract_genres(movie_dict)
        genres_json = json.dumps(genres)

        poster_path = movie_dict.get("poster_path")
        if poster_path and not poster_path.startswith("http"):
            poster_url = f"{TMDB_IMAGE_BASE_URL}{poster_path}"
        else:
            poster_url = poster_path

        backdrop_path = movie_dict.get("backdrop_path")
        if backdrop_path and not backdrop_path.startswith("http"):
            backdrop_url = f"https://image.tmdb.org/t/p/w1280{backdrop_path}"
        else:
            backdrop_url = backdrop_path

        vote_avg = movie_dict.get("vote_average")
        tmdb_rating = round(float(vote_avg), 1) if vote_avg is not None else None
        vote_count = int(movie_dict.get("vote_count", 0) or 0)
        popularity = float(movie_dict.get("popularity", 0.0) or 0.0)
        runtime = movie_dict.get("runtime")
        if runtime is not None:
            try:
                runtime = int(runtime)
            except (ValueError, TypeError):
                runtime = None

        # Check existing row
        existing = conn.execute("SELECT tmdb_id, movie_lens_id, poster_path, overview FROM movies WHERE tmdb_id = ?", (tmdb_id,)).fetchone()

        if existing is None:
            conn.execute("""
                INSERT INTO movies (
                    tmdb_id, movie_lens_id, title, original_title, overview,
                    release_date, original_language, genres_json, poster_path,
                    backdrop_path, tmdb_rating, vote_count, popularity, runtime,
                    metadata_updated_at, first_seen_at, last_seen_at, is_active
                ) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 1)
            """, (
                tmdb_id, title, orig_title, overview, release_date,
                orig_lang, genres_json, poster_url, backdrop_url, tmdb_rating,
                vote_count, popularity, runtime
            ))
            return "inserted"
        else:
            # Update existing preserving movie_lens_id and first_seen_at
            conn.execute("""
                UPDATE movies SET
                    title = ?,
                    original_title = COALESCE(?, original_title),
                    overview = CASE WHEN ? != '' THEN ? ELSE overview END,
                    release_date = CASE WHEN ? != '' THEN ? ELSE release_date END,
                    original_language = COALESCE(?, original_language),
                    genres_json = CASE WHEN ? != '[]' THEN ? ELSE genres_json END,
                    poster_path = COALESCE(?, poster_path),
                    backdrop_path = COALESCE(?, backdrop_path),
                    tmdb_rating = COALESCE(?, tmdb_rating),
                    vote_count = MAX(?, vote_count),
                    popularity = MAX(?, popularity),
                    runtime = COALESCE(?, runtime),
                    metadata_updated_at = CURRENT_TIMESTAMP,
                    last_seen_at = CURRENT_TIMESTAMP,
                    is_active = 1
                WHERE tmdb_id = ?
            """, (
                title, orig_title, overview, overview, release_date, release_date,
                orig_lang, genres_json, genres_json, poster_url, backdrop_url,
                tmdb_rating, vote_count, popularity, runtime, tmdb_id
            ))
            return "updated"

    def fetch_full_metadata(self, tmdb_id):
        """Fetch full movie details including runtime and watch providers."""
        return self.client.get(f"/movie/{tmdb_id}", params={"append_to_response": "watch/providers"})

    def sync(self, mode="daily", max_pages=None, enrich_details_limit=30):
        """
        Execute synchronisation run.
        Modes:
          - 'daily': standard 24h background sync (popular, now_playing, upcoming, trending, discover, changes)
          - 'quick': fast verification run (1 page each)
        """
        if not self.client.api_token:
            return {"status": "FAILED", "error": "TMDB_API_TOKEN is not configured."}

        with MovieSyncService._lock:
            if MovieSyncService._sync_running:
                return {"status": "SKIPPED", "message": "Synchronisation already running."}
            MovieSyncService._sync_running = True

        conn = get_db_connection(self.db_path)
        cur = conn.cursor()

        # Log start
        cur.execute("""
            INSERT INTO sync_logs (sync_type, started_at, status, records_discovered, records_inserted, records_updated)
            VALUES (?, CURRENT_TIMESTAMP, 'RUNNING', 0, 0, 0)
        """, (f"{mode.upper()}_SYNC",))
        sync_log_id = cur.lastrowid
        conn.commit()

        records_discovered = 0
        records_inserted = 0
        records_updated = 0
        errors = []
        discovered_tmdb_ids = set()

        if mode == "quick":
            pages_per_category = max_pages or 1
            enrich_details_limit = min(enrich_details_limit, 5)
        else:
            pages_per_category = max_pages or 3

        try:
            endpoints = [
                ("/movie/popular", "Popular"),
                ("/movie/now_playing", "Now Playing"),
                ("/movie/upcoming", "Upcoming"),
                ("/trending/movie/day", "Trending Day"),
                ("/discover/movie", "Discover Popular"),
            ]

            for endpoint, category_name in endpoints:
                for page in range(1, pages_per_category + 1):
                    try:
                        params = {"page": page, "language": "en-US", "include_adult": "false"}
                        if "discover" in endpoint:
                            params["sort_by"] = "popularity.desc"

                        data = self.client.get(endpoint, params=params)
                        if not data or "results" not in data:
                            break

                        for item in data.get("results", []):
                            t_id = item.get("id")
                            if not t_id or t_id in discovered_tmdb_ids:
                                continue
                            discovered_tmdb_ids.add(t_id)
                            records_discovered += 1

                            res = self.upsert_movie(conn, item)
                            if res == "inserted":
                                records_inserted += 1
                            elif res == "updated":
                                records_updated += 1

                        conn.commit()
                    except Exception as e:
                        errors.append(f"{category_name} page {page}: {str(e)}")

            # TMDB Change-tracking endpoint for modified movies in last 24h
            try:
                today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
                changes_data = self.client.get("/movie/changes", params={"start_date": yesterday, "end_date": today, "page": 1})
                if changes_data and "results" in changes_data:
                    for item in changes_data.get("results", [])[:25]:
                        t_id = item.get("id")
                        if t_id and t_id not in discovered_tmdb_ids:
                            discovered_tmdb_ids.add(t_id)
                            records_discovered += 1
                            # Fetch updated details
                            details = self.fetch_full_metadata(t_id)
                            if details:
                                res = self.upsert_movie(conn, details, is_detailed=True)
                                if res == "inserted":
                                    records_inserted += 1
                                elif res == "updated":
                                    records_updated += 1
                    conn.commit()
            except Exception as e:
                errors.append(f"Changes endpoint: {str(e)}")

            # Enrich top newly discovered items with full metadata (runtime, full overview)
            enriched_count = 0
            for t_id in list(discovered_tmdb_ids)[:enrich_details_limit]:
                try:
                    # Check if runtime or poster is missing
                    row = conn.execute("SELECT runtime, poster_path FROM movies WHERE tmdb_id = ?", (t_id,)).fetchone()
                    if row and (row["runtime"] is None or not row["poster_path"]):
                        details = self.fetch_full_metadata(t_id)
                        if details:
                            self.upsert_movie(conn, details, is_detailed=True)
                            enriched_count += 1
                except Exception:
                    pass

            conn.commit()

            status = "SUCCESS" if not errors else "PARTIAL"
            err_msg = "; ".join(errors[:5]) if errors else None
            checkpoint_info = f"Discovered {records_discovered}, inserted {records_inserted}, updated {records_updated}, enriched {enriched_count}"

            cur.execute("""
                UPDATE sync_logs SET
                    completed_at = CURRENT_TIMESTAMP,
                    status = ?,
                    records_discovered = ?,
                    records_inserted = ?,
                    records_updated = ?,
                    errors = ?,
                    checkpoint = ?
                WHERE id = ?
            """, (status, records_discovered, records_inserted, records_updated, err_msg, checkpoint_info, sync_log_id))
            conn.commit()

            return {
                "status": status,
                "sync_log_id": sync_log_id,
                "records_discovered": records_discovered,
                "records_inserted": records_inserted,
                "records_updated": records_updated,
                "errors": errors,
            }

        except Exception as e:
            conn.rollback()
            cur.execute("""
                UPDATE sync_logs SET
                    completed_at = CURRENT_TIMESTAMP,
                    status = 'FAILED',
                    errors = ?
                WHERE id = ?
            """, (str(e), sync_log_id))
            conn.commit()
            return {"status": "FAILED", "error": str(e)}

        finally:
            conn.close()
            with MovieSyncService._lock:
                MovieSyncService._sync_running = False


# =========================================================
# BACKGROUND SCHEDULER (DAILY 24H CADENCE)
# =========================================================

_scheduler_started = False
_scheduler_lock = threading.Lock()


def run_scheduler_loop(interval_hours=24):
    """Background worker that executes daily sync every 24 hours."""
    service = MovieSyncService()
    while True:
        try:
            last = service.get_last_successful_sync()
            should_sync = False
            if not last:
                should_sync = True
            else:
                last_time_str = last.get("completed_at") or last.get("started_at")
                if last_time_str:
                    try:
                        # SQLite CURRENT_TIMESTAMP format: YYYY-MM-DD HH:MM:SS
                        last_dt = datetime.strptime(last_time_str.split(".")[0], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                        now_dt = datetime.now(timezone.utc)
                        if (now_dt - last_dt).total_seconds() >= (interval_hours * 3600):
                            should_sync = True
                    except Exception:
                        should_sync = True
                else:
                    should_sync = True

            if should_sync and not service.is_lock_active():
                service.sync(mode="daily")

        except Exception as e:
            pass

        # Check every 10 minutes
        time.sleep(600)


def start_daily_scheduler():
    """Start daemon scheduler thread cleanly ensuring single-instance execution."""
    global _scheduler_started
    with _scheduler_lock:
        if _scheduler_started:
            return False

        # In Flask dev server, avoid running in the reloader parent process
        if os.getenv("WERKZEUG_RUN_MAIN") == "false":
            return False

        t = threading.Thread(target=run_scheduler_loop, daemon=True, name="TMDB-Daily-Sync-Scheduler")
        t.start()
        _scheduler_started = True
        return True


# =========================================================
# CLI INTERFACE
# =========================================================

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Movie Database Synchronisation Service")
    parser.add_argument("--mode", choices=["daily", "quick", "status"], default="daily", help="Sync mode")
    parser.add_argument("--pages", type=int, default=None, help="Max pages per category")
    parser.add_argument("--scheduler", action="store_true", help="Start background scheduler")
    args = parser.parse_args()

    service = MovieSyncService()

    if args.mode == "status":
        last = service.get_last_successful_sync()
        conn = get_db_connection()
        total_movies = conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0]
        recent_syncs = conn.execute("SELECT id, sync_type, started_at, completed_at, status, records_discovered, records_inserted, records_updated FROM sync_logs ORDER BY id DESC LIMIT 5").fetchall()
        conn.close()

        print("=== MOVIE SYNCHRONISATION STATUS ===")
        print(f"Total Movies in SQLite: {total_movies}")
        print(f"Last Successful Sync: {last}")
        print("\nRecent Sync Logs:")
        for r in recent_syncs:
            print(f"  ID {r['id']} | {r['sync_type']} | {r['status']} | Discovered: {r['records_discovered']} | Inserted: {r['records_inserted']} | Updated: {r['records_updated']} | Started: {r['started_at']}")
        sys.exit(0)

    if args.scheduler:
        print("Starting TMDB daily background scheduler daemon...")
        start_daily_scheduler()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("Scheduler stopped.")
            sys.exit(0)

    print(f"Executing TMDB movie synchronisation (mode: {args.mode})...")
    res = service.sync(mode=args.mode, max_pages=args.pages)
    print(f"Sync Result: {json.dumps(res, indent=2)}")
