import os
import re
import json
import ssl
import time
import sqlite3
import secrets
import queue
import urllib.request
import urllib.parse
import concurrent.futures

import pandas as pd
from flask import (
    Flask,
    request,
    jsonify,
    render_template,
    session,
    redirect,
    Response,
    stream_with_context,
)
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash

from recommender import MovieRecommender

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_DIR = os.path.dirname(BASE_DIR)
# Prioritize loading .env from application directory, fallback to parent directory if present
load_dotenv(os.path.join(BASE_DIR, ".env"))
if not os.getenv("TMDB_API_TOKEN"):
    load_dotenv(os.path.join(PARENT_DIR, ".env"))
load_dotenv()

from migrations import run_migrations
from movie_sync import MovieSyncService, start_daily_scheduler, TMDB_GENRE_MAP
from streaming_service import StreamingAvailabilityService
import party_service


def get_streaming_service():
    db_path = app.config.get("DATABASE_FILE") or os.getenv("DATABASE_FILE") or DATABASE_FILE
    return StreamingAvailabilityService(db_path=db_path)

DATA_DIR = os.path.join(BASE_DIR, "data")


def get_database_path():
    env_db = os.getenv("DATABASE_FILE")
    if env_db:
        return env_db
    if os.getenv("VERCEL") or (os.path.exists("/tmp") and os.name != "nt"):
        return "/tmp/movie_users.db"
    return os.path.join(DATA_DIR, "movie_users.db")


DATABASE_FILE = get_database_path()
CACHE_FILE = os.path.join(DATA_DIR, "poster_cache.json")
MOVIES_CSV = os.path.join(DATA_DIR, "movies.csv")
RATINGS_CSV = os.path.join(DATA_DIR, "ratings.csv")
LINKS_CSV = os.path.join(DATA_DIR, "links.csv")

app = Flask(__name__)

is_prod = os.getenv("FLASK_ENV") == "production" or os.getenv("PRODUCTION", "").lower() in ("1", "true", "yes")
secret_key = os.getenv("FLASK_SECRET_KEY")
if is_prod and (not secret_key or secret_key == "movie-recommender-secret-key-change-this"):
    raise RuntimeError("FLASK_SECRET_KEY must be configured with a strong secret in production mode.")

app.secret_key = secret_key or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=is_prod
)

TMDB_API_TOKEN = os.getenv("TMDB_API_TOKEN")
WATCHMODE_API_KEY = os.getenv("WATCHMODE_API_KEY")

if not TMDB_API_TOKEN:
    print("[INFO] TMDB_API_TOKEN is not configured. Live TMDB search and live metadata will gracefully fallback to local dataset.")
if not WATCHMODE_API_KEY:
    print("[INFO] WATCHMODE_API_KEY is not configured. Live Watchmode India streaming sources will use cached/local metadata.")

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE_URL = "https://image.tmdb.org/t/p/w500"
WATCHMODE_BASE_URL = "https://api.watchmode.com/v1"


def parse_json(val, default=None):
    if default is None:
        default = []
    if not val:
        return default
    if isinstance(val, (list, dict)):
        return val
    try:
        return json.loads(val)
    except Exception:
        return default


# Standard secure TLS context with certificate & hostname verification
SSL_CONTEXT = ssl.create_default_context()


def get_db():
    db_path = app.config.get("DATABASE_FILE") or os.getenv("DATABASE_FILE") or DATABASE_FILE
    db_dir = os.path.dirname(db_path)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_database():
    conn = get_db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS movie_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            movie_id TEXT NOT NULL,
            movie_title TEXT,
            feedback TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, movie_id),
            FOREIGN KEY(user_id)
                REFERENCES users(id)
                ON DELETE CASCADE
        )
    """)

    try:
        conn.execute("ALTER TABLE movie_feedback ADD COLUMN poster TEXT")
    except Exception:
        pass

    try:
        conn.execute("ALTER TABLE movie_feedback ADD COLUMN tmdb_rating REAL")
    except Exception:
        pass

    try:
        conn.execute("ALTER TABLE movie_feedback ADD COLUMN overview TEXT")
    except Exception:
        pass

    conn.execute("""
        CREATE TABLE IF NOT EXISTS pending_watch (
            user_id INTEGER PRIMARY KEY,
            movie_id TEXT NOT NULL,
            movie_title TEXT,
            tmdb_id TEXT,
            poster TEXT,
            tmdb_rating TEXT,
            overview TEXT,
            started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id)
                REFERENCES users(id)
                ON DELETE CASCADE
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS watchlist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            movie_id TEXT NOT NULL,
            movie_title TEXT,
            tmdb_id TEXT,
            poster TEXT,
            tmdb_rating TEXT,
            overview TEXT,
            added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, movie_id),
            FOREIGN KEY(user_id)
                REFERENCES users(id)
                ON DELETE CASCADE
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_preferences (
            user_id INTEGER PRIMARY KEY,
            genres TEXT,
            languages TEXT,
            favourite_movies TEXT,
            ott_platforms TEXT,
            moods TEXT,
            onboarding_completed INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id)
                REFERENCES users(id)
                ON DELETE CASCADE
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS watch_parties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            host_name TEXT NOT NULL,
            host_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS party_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            party_code TEXT NOT NULL,
            member_name TEXT NOT NULL,
            genres TEXT,
            joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(party_code)
                REFERENCES watch_parties(code)
                ON DELETE CASCADE
        )
    """)

    
    conn.execute("""
        CREATE TABLE IF NOT EXISTS parties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            party_name TEXT NOT NULL,
            unique_code TEXT UNIQUE NOT NULL,
            host_user_id INTEGER,
            host_name TEXT NOT NULL,
            host_session_token TEXT,
            selected_movie_id TEXT NOT NULL,
            selected_movie_title TEXT NOT NULL,
            selected_movie_poster TEXT,
            selected_movie_year TEXT,
            status TEXT DEFAULT 'WAITING_FOR_PARTICIPANTS',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            started_at TIMESTAMP,
            FOREIGN KEY(host_user_id)
                REFERENCES users(id)
                ON DELETE CASCADE
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS party_participants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            party_code TEXT NOT NULL,
            user_id INTEGER,
            display_name TEXT NOT NULL,
            ready_status TEXT DEFAULT 'NOT_READY',
            session_token TEXT,
            joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(party_code, display_name),
            FOREIGN KEY(party_code)
                REFERENCES parties(unique_code)
                ON DELETE CASCADE
        )
    """)

    # Safe migration for existing databases
    try:
        conn.execute("ALTER TABLE parties ADD COLUMN host_session_token TEXT")
    except Exception:
        pass
    try:
        conn.execute("ALTER TABLE party_participants ADD COLUMN session_token TEXT")
    except Exception:
        pass

    # Non-destructive migration of legacy watch_parties to parties
    try:
        wp_rows = conn.execute("SELECT code, name, host_name, host_id, created_at FROM watch_parties").fetchall()
        for wp in wp_rows:
            exists = conn.execute("SELECT 1 FROM parties WHERE unique_code = ?", (wp["code"],)).fetchone()
            if not exists:
                conn.execute("""
                    INSERT INTO parties (
                        party_name, unique_code, host_user_id, host_name,
                        selected_movie_id, selected_movie_title, selected_movie_poster, selected_movie_year,
                        status, created_at
                    ) VALUES (?, ?, ?, ?, '1', 'Toy Story', '', '1995', 'COMPLETED', ?)
                """, (wp["name"], wp["code"], wp["host_id"], wp["host_name"], wp["created_at"]))
    except Exception:
        pass

    conn.commit()
    conn.close()

    # Safe migrations for dynamic movies catalogue and sync_logs
    try:
        db_path = app.config.get("DATABASE_FILE") or os.getenv("DATABASE_FILE") or DATABASE_FILE
        run_migrations(db_path)
    except Exception as e:
        print("[MIGRATION WARNING] Failed to apply safe catalogue migrations:", e)


init_database()

# Start background daily synchronisation scheduler (24h cadence)
if not app.config.get("TESTING") and not is_prod:
    try:
        start_daily_scheduler()
    except Exception as e:
        print("[SCHEDULER WARNING] Could not start daily synchronisation scheduler:", e)


engine = MovieRecommender(
    MOVIES_CSV,
    RATINGS_CSV,
    LINKS_CSV,
    TMDB_API_TOKEN,
    DATABASE_FILE
)


def normalize_provider_entry(provider):
    if not isinstance(provider, dict):
        return None
    name = provider.get("name") or provider.get("provider_name")
    if not name:
        return None
    name = str(name).strip()
    logo_path = provider.get("logo_path")
    logo = provider.get("logo")

    if not logo_path and logo:
        if "/w92" in logo:
            logo_path = logo.split("/w92")[-1]
        elif "/t/p/" in logo:
            parts = logo.split("/t/p/")[-1].split("/", 1)
            if len(parts) == 2:
                logo_path = "/" + parts[1]

    if not logo and logo_path:
        logo = f"https://image.tmdb.org/t/p/w92{logo_path}"

    return {
        "name": name,
        "logo": logo,
        "logo_path": logo_path
    }


def load_cache():
    if not os.path.exists(CACHE_FILE):
        return {}

    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)

        # Normalize cached provider records
        for movie_id, payload in data.items():
            if isinstance(payload, dict):
                raw_providers = payload.get("streaming_providers", [])
                if isinstance(raw_providers, list):
                    normalized = []
                    seen = set()
                    for p in raw_providers:
                        norm = normalize_provider_entry(p)
                        if norm and norm["name"] not in seen:
                            seen.add(norm["name"])
                            normalized.append(norm)
                    payload["streaming_providers"] = normalized
                else:
                    payload["streaming_providers"] = []
        return data

    except Exception as e:
        print("Could not read cache file:", e)
        return {}


def save_cache(cache_data):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache_data, f, indent=2)
    except Exception as e:
        print("Could not save cache file:", e)


POSTER_CACHE = load_cache()


def load_tmdb_mapping():
    try:
        links = pd.read_csv(LINKS_CSV)
        links = links[["movieId", "tmdbId"]]
        links["tmdbId"] = pd.to_numeric(links["tmdbId"], errors="coerce")
        links = links.dropna(subset=["tmdbId"])
        links["tmdbId"] = links["tmdbId"].astype(int)
        return dict(zip(links["movieId"], links["tmdbId"]))
    except Exception as e:
        print("Could not load links.csv:", e)
        return {}


tmdb_mapping = load_tmdb_mapping()
reverse_tmdb_mapping = {int(v): int(k) for k, v in tmdb_mapping.items() if v}


def clean_title_for_tmdb(title):
    if not title:
        return ""

    cleaned = re.sub(r"\s*\(\d{4}\)\s*$", "", title).strip()

    if "," in cleaned:
        parts = cleaned.rsplit(",", 1)
        if parts[1].strip().lower() in ["the", "a", "an"]:
            cleaned = f"{parts[1].strip()} {parts[0].strip()}"

    cleaned = re.sub(r"\s*\([^)]*\)", "", cleaned)
    return cleaned.strip()


def resolve_canonical_movie_title(mid, cache_entry=None, tmdb_id=None):
    """
    Resolve movie title in strict priority order:
    1. Valid cached canonical title (cache_entry.get("title") or POSTER_CACHE).
    2. Valid matching MovieLens title (via engine.movies if mid is numeric or can be mapped).
    3. Valid TMDB title fetched using the exact TMDB ID.
    Never output generic "Movie" as a normal movie title.
    Returns canonical title string, or None if unresolvable.
    """
    # 1. Valid cached canonical title
    if cache_entry and isinstance(cache_entry, dict):
        c_title = cache_entry.get("title")
        if c_title and isinstance(c_title, str) and c_title.strip().lower() != "movie":
            return c_title.strip()

    mid_str = str(mid).strip() if mid is not None else ""
    if mid_str and mid_str in POSTER_CACHE:
        entry = POSTER_CACHE[mid_str]
        if isinstance(entry, dict):
            c_title = entry.get("title")
            if c_title and isinstance(c_title, str) and c_title.strip().lower() != "movie":
                return c_title.strip()

    # 2. Valid matching MovieLens title
    ml_id = None
    try:
        if mid_str.isdigit():
            ml_id = int(mid_str)
        elif mid_str.startswith("tmdb:"):
            t_num = mid_str.split(":", 1)[1]
            if t_num.isdigit():
                ml_id = reverse_tmdb_mapping.get(int(t_num))
    except (ValueError, TypeError):
        ml_id = None

    if ml_id is None and tmdb_id:
        try:
            if str(tmdb_id).isdigit():
                ml_id = reverse_tmdb_mapping.get(int(tmdb_id))
        except (ValueError, TypeError):
            ml_id = None

    if ml_id is not None:
        try:
            m_row = engine.movies[engine.movies["movieId"] == ml_id]
            if not m_row.empty:
                raw_title = m_row.iloc[0]["title"]
                cleaned = clean_title_for_tmdb(raw_title)
                if cleaned and cleaned.lower() != "movie":
                    if cache_entry and isinstance(cache_entry, dict):
                        cache_entry["title"] = cleaned
                    if mid_str and mid_str in POSTER_CACHE:
                        POSTER_CACHE[mid_str]["title"] = cleaned
                    return cleaned
        except Exception:
            pass

    # 3. Valid TMDB title fetched using exact TMDB ID
    target_tmdb_id = tmdb_id
    if not target_tmdb_id and cache_entry and isinstance(cache_entry, dict):
        target_tmdb_id = cache_entry.get("tmdb_id")
    if not target_tmdb_id and mid_str.startswith("tmdb:"):
        parts = mid_str.split(":", 1)
        if len(parts) > 1 and parts[1].isdigit():
            target_tmdb_id = int(parts[1])

    if target_tmdb_id:
        try:
            meta = get_tmdb_metadata(target_tmdb_id)
            if meta and meta.get("title") and meta["title"].strip().lower() != "movie":
                t = meta["title"].strip()
                if cache_entry and isinstance(cache_entry, dict):
                    cache_entry["title"] = t
                if mid_str and mid_str in POSTER_CACHE:
                    POSTER_CACHE[mid_str]["title"] = t
                return t
        except Exception:
            pass

    return None


def safe_tmdb_get(url):
    if not TMDB_API_TOKEN:
        return None

    # Support both v4 Bearer tokens and v3 API keys
    headers = {
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 Preference-Driven-Movie-Recommender"
    }

    token = TMDB_API_TOKEN.strip()
    if token.startswith("ey"):
        headers["Authorization"] = f"Bearer {token}"
        req_url = url
    else:
        # v3 API Key style
        delim = "&" if "?" in url else "?"
        req_url = f"{url}{delim}api_key={urllib.parse.quote(token)}"

    req = urllib.request.Request(req_url, headers=headers)

    try:
        with urllib.request.urlopen(req, context=SSL_CONTEXT, timeout=10) as response:
            raw_data = response.read().decode("utf-8")
            return json.loads(raw_data)
    except Exception as e:
        print("TMDB ERROR:", e)
        return None


def safe_watchmode_get(url):
    if not WATCHMODE_API_KEY:
        return None

    req = urllib.request.Request(
        url,
        headers={
            "X-API-Key": WATCHMODE_API_KEY,
            "Accept": "application/json",
            "User-Agent": "Preference-Driven-Movie-Recommendation-System"
        }
    )

    try:
        with urllib.request.urlopen(req, context=SSL_CONTEXT, timeout=10) as response:
            raw_data = response.read().decode("utf-8")
            return json.loads(raw_data)
    except Exception as e:
        print("WATCHMODE ERROR:", e)
        return None


def get_watchmode_sources(tmdb_id):
    if not WATCHMODE_API_KEY or not tmdb_id:
        return []

    try:
        tmdb_id = int(tmdb_id)
    except (ValueError, TypeError):
        return []

    watchmode_id = f"movie-{tmdb_id}"
    encoded_id = urllib.parse.quote(watchmode_id)
    url = f"{WATCHMODE_BASE_URL}/title/{encoded_id}/sources?regions=IN"

    data = safe_watchmode_get(url)
    if not isinstance(data, list):
        return []

    providers = []
    seen = set()

    for source in data:
        web_url = source.get("web_url")
        name = source.get("name")
        if not web_url or not name:
            continue

        key = (name, source.get("type"), web_url)
        if key in seen:
            continue
        seen.add(key)

        providers.append({
            "name": name,
            "type": source.get("type"),
            "region": source.get("region", "IN"),
            "web_url": web_url,
            "price": source.get("price")
        })

    return providers


def enrich_watchmode_sources(metadata):
    if not metadata:
        return metadata

    tmdb_id = metadata.get("tmdb_id")
    metadata["watchmode_sources"] = get_watchmode_sources(tmdb_id)
    return metadata


def get_tmdb_metadata(tmdb_id):
    url = f"{TMDB_BASE_URL}/movie/{tmdb_id}?append_to_response=watch/providers"
    data = safe_tmdb_get(url)

    if not data:
        return {}

    poster_path = data.get("poster_path")
    poster_url = f"{TMDB_IMAGE_BASE_URL}{poster_path}" if poster_path else None

    watch_providers = data.get("watch/providers", {})
    india = watch_providers.get("results", {}).get("IN", {})

    # In India, available streaming includes subscription (flatrate), free tiers, and ad-supported tiers
    india_stream_list = (
        india.get("flatrate", []) +
        india.get("free", []) +
        india.get("ads", [])
    )

    streaming_providers = []
    seen = set()

    for provider in india_stream_list:
        p_name = provider.get("provider_name")
        if not p_name or p_name in seen:
            continue
        seen.add(p_name)

        logo_path = provider.get("logo_path")
        logo_url = f"https://image.tmdb.org/t/p/w92{logo_path}" if logo_path else None

        streaming_providers.append({
            "name": p_name,
            "logo": logo_url,
            "logo_path": logo_path
        })

    metadata = {
        "title": data.get("title") or data.get("original_title") or "",
        "original_title": data.get("original_title") or data.get("title") or "",
        "tmdb_id": tmdb_id,
        "poster": poster_url,
        "overview": data.get("overview", "Movie description unavailable."),
        "tmdb_rating": (
            round(float(data.get("vote_average", 0)), 1)
            if data.get("vote_average")
            else "N/A"
        ),
        "release_date": data.get("release_date", ""),
        "runtime": data.get("runtime", None),
        "original_language": data.get("original_language", "en"),
        "tmdb_url": f"https://www.themoviedb.org/movie/{tmdb_id}",
        "streaming_providers": streaming_providers,
        "watchmode_sources": get_watchmode_sources(tmdb_id) if WATCHMODE_API_KEY else []
    }

    return metadata


def fetch_tmdb_by_title_search(title):
    cleaned_title = clean_title_for_tmdb(title)
    if not cleaned_title:
        return {}

    encoded_query = urllib.parse.quote(cleaned_title)
    url = (
        f"{TMDB_BASE_URL}/search/movie"
        f"?query={encoded_query}&include_adult=false&language=en-US"
    )

    data = safe_tmdb_get(url)
    if not data:
        return {}

    results = data.get("results", [])
    if not results:
        return {}

    cleaned_lower = cleaned_title.lower().strip()
    selected_movie = None

    for movie in results:
        movie_title = movie.get("title", "").strip().lower()
        if movie_title == cleaned_lower and movie.get("poster_path"):
            selected_movie = movie
            break

    if selected_movie is None:
        for movie in results:
            if movie.get("poster_path"):
                selected_movie = movie
                break

    if selected_movie is None:
        return {}

    tmdb_id = selected_movie.get("id")
    poster_path = selected_movie.get("poster_path")
    if not tmdb_id or not poster_path:
        return {}

    poster_url = f"{TMDB_IMAGE_BASE_URL}{poster_path}"

    complete_metadata = get_tmdb_metadata(tmdb_id)
    if complete_metadata:
        complete_metadata["poster"] = poster_url
        return complete_metadata

    return {
        "title": selected_movie.get("title") or selected_movie.get("original_title") or title,
        "original_title": selected_movie.get("original_title") or selected_movie.get("title") or title,
        "tmdb_id": tmdb_id,
        "poster": poster_url,
        "overview": selected_movie.get("overview", "Movie description unavailable."),
        "tmdb_rating": (
            round(float(selected_movie.get("vote_average", 0)), 1)
            if selected_movie.get("vote_average")
            else "N/A"
        ),
        "release_date": selected_movie.get("release_date", ""),
        "runtime": None,
        "original_language": selected_movie.get("original_language", "en"),
        "tmdb_url": f"https://www.themoviedb.org/movie/{tmdb_id}",
        "streaming_providers": [],
        "watchmode_sources": []
    }


def enrich_recommendations(recommendations):
    enriched = []
    cache_updated = False
    to_lookup = []

    # Fast path: instant lookup from cache or memory
    for idx, movie in enumerate(recommendations):
        movie_copy = movie.copy()
        movie_id = str(movie.get("movieId") or movie.get("movie_id"))
        movie_copy["movieId"] = int(movie_id) if movie_id.isdigit() else movie.get("movieId")
        movie_copy["movie_id"] = str(movie_id)

        existing_title = movie.get("title")
        if not existing_title or existing_title.strip().lower() == "movie":
            resolved_t = resolve_canonical_movie_title(movie_id, None, movie.get("tmdb_id"))
            if resolved_t:
                existing_title = resolved_t
                movie_copy["title"] = resolved_t

        cached_entry = POSTER_CACHE.get(movie_id)
        if (
            cached_entry
            and cached_entry.get("poster")
            and cached_entry.get("tmdb_url")
            and "streaming_providers" in cached_entry
        ):
            if not cached_entry.get("title") and existing_title and existing_title.lower() != "movie":
                cached_entry["title"] = existing_title
                cache_updated = True
            movie_copy.update(cached_entry)
            if existing_title and (not movie_copy.get("title") or movie_copy.get("title").lower() == "movie"):
                movie_copy["title"] = existing_title
            enriched.append((idx, movie_copy))
            continue

        to_lookup.append((idx, movie_id, existing_title, movie_copy))

    # Bounded concurrent lookups for uncached movies (avoids sequential stalling)
    if to_lookup:
        unique_lookups = {}
        for idx, movie_id, existing_title, movie_copy in to_lookup:
            if movie_id not in unique_lookups:
                unique_lookups[movie_id] = (existing_title, [])
            unique_lookups[movie_id][1].append((idx, movie_copy))

        def fetch_movie_meta(m_id, m_title):
            try:
                tmdb_id = None
                if m_id.startswith("tmdb:"):
                    raw_id = m_id.split(":", 1)[1]
                    if raw_id.isdigit():
                        tmdb_id = int(raw_id)
                elif m_id.isdigit():
                    tmdb_id = tmdb_mapping.get(int(m_id))

                metadata = {}
                if tmdb_id:
                    metadata = get_tmdb_metadata(tmdb_id)

                if not metadata.get("poster") and m_title and m_title.strip().lower() != "movie":
                    title_metadata = fetch_tmdb_by_title_search(m_title)
                    if title_metadata:
                        metadata = title_metadata

                return m_id, metadata
            except Exception:
                return m_id, {}

        results_by_id = {}
        max_workers = min(5, len(unique_lookups)) if unique_lookups else 1
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_id = {
                executor.submit(fetch_movie_meta, m_id, data[0]): m_id
                for m_id, data in unique_lookups.items()
            }
            for future in concurrent.futures.as_completed(future_to_id):
                m_id = future_to_id[future]
                try:
                    res_id, meta = future.result(timeout=3.5)
                    results_by_id[res_id] = meta or {}
                except Exception:
                    results_by_id[m_id] = {}

        for m_id, (m_title, item_list) in unique_lookups.items():
            metadata = results_by_id.get(m_id, {})
            try:
                tmdb_id = tmdb_mapping.get(int(m_id)) if m_id.isdigit() else None
            except Exception:
                tmdb_id = None

            canonical_title = (
                metadata.get("title")
                or (m_title if m_title and m_title.lower() != "movie" else None)
                or resolve_canonical_movie_title(m_id, metadata, tmdb_id)
                or m_title
                or "Movie"
            )

            encoded_title = urllib.parse.quote(str(canonical_title))
            fallback_poster = f"https://via.placeholder.com/500x750/1e293b/ffffff?text={encoded_title}"
            streaming_providers = metadata.get("streaming_providers", [])
            if not isinstance(streaming_providers, list):
                streaming_providers = []

            result_payload = {
                "title": canonical_title,
                "original_title": metadata.get("original_title") or canonical_title,
                "tmdb_id": metadata.get("tmdb_id", tmdb_id),
                "poster": metadata.get("poster") or fallback_poster,
                "poster_url": metadata.get("poster") or fallback_poster,
                "overview": metadata.get("overview") or "Movie description unavailable.",
                "tmdb_rating": metadata.get("tmdb_rating") or "N/A",
                "release_date": metadata.get("release_date", ""),
                "runtime": metadata.get("runtime", None),
                "original_language": metadata.get("original_language", "en"),
                "tmdb_url": metadata.get("tmdb_url", None),
                "streaming_providers": streaming_providers,
                "watchmode_sources": []
            }

            if metadata.get("poster") or metadata.get("tmdb_id") or (canonical_title and canonical_title.lower() != "movie"):
                POSTER_CACHE[m_id] = result_payload
                cache_updated = True

            for idx, movie_copy in item_list:
                movie_copy.update(result_payload)
                enriched.append((idx, movie_copy))

    # Maintain original recommendation order
    enriched.sort(key=lambda x: x[0])
    result_list = [item[1] for item in enriched]

    if cache_updated:
        save_cache(POSTER_CACHE)

    return result_list


# -------------------------------------------------------------
# CANONICAL OTT PROVIDER MATCHING FOR INDIA
# -------------------------------------------------------------

def match_ott_provider(provider_name, target_platform):
    if not provider_name or not target_platform:
        return False

    target = target_platform.strip()
    name = str(provider_name).strip()
    target_lower = target.lower()
    name_lower = name.lower()

    if target_lower in ("all", "all platforms", "all providers"):
        return True

    # 1. Netflix
    if target_lower == "netflix":
        return "netflix" in name_lower

    # 2. Amazon Prime Video
    if target_lower in ("amazon prime video", "prime video", "amazon prime"):
        # Match Amazon Prime Video, but avoid third-party add-on channels
        if "amazon prime" in name_lower or "prime video" in name_lower:
            # Exclude other channel subscriptions like 'Sony Pictures Amazon Channel'
            if "channel" in name_lower:
                return "amazon prime" in name_lower and not any(
                    ch in name_lower for ch in [
                        "sony pictures", "lionsgate", "mgm plus", "paramount", "amc"
                    ]
                )
            return True
        return False

    # 3. JioHotstar
    if target_lower in ("jiohotstar", "hotstar", "disney+ hotstar", "disney hotstar", "jiocinema"):
        cleaned = re.sub(r"[\s\+\-_]", "", name_lower)
        return any(
            h in cleaned for h in ["jiohotstar", "hotstar", "disneyhotstar", "jiocinema"]
        )

    # 4. ZEE5
    if target_lower in ("zee5", "zee 5"):
        cleaned = re.sub(r"[\s\+\-_]", "", name_lower)
        return "zee5" in cleaned

    # 5. Sony LIV
    if target_lower in ("sony liv", "sonyliv"):
        cleaned = re.sub(r"[\s\+\-_]", "", name_lower)
        # Avoid matching 'Sony Pictures Amazon Channel'
        if "amazon" in name_lower:
            return False
        return cleaned.startswith("sonyliv") or name_lower == "sony liv" or "sony liv" in name_lower

    # 6. SonyLIV
    if target_lower in ("sony liv", "sonyliv"):
        cleaned = re.sub(r"[\s\+\-_]", "", name_lower)
        if "amazon" in name_lower:
            return False
        return cleaned.startswith("sonyliv") or name_lower == "sony liv" or "sony liv" in name_lower

    # 7. Apple TV+
    if target_lower in ("apple tv", "apple tv+", "apple tv plus", "appletv"):
        cleaned = re.sub(r"[\s\+\-_]", "", name_lower)
        return "appletv" in cleaned or "apple tv" in name_lower

    # 8. Amazon MX Player
    if target_lower in ("amazon mx player", "mx player", "mxplayer", "amazon mx"):
        cleaned = re.sub(r"[\s\+\-_]", "", name_lower)
        return "mxplayer" in cleaned or "mx player" in name_lower or "amazon mx" in name_lower

    # 9. aha
    if target_lower in ("aha", "aha video"):
        cleaned = re.sub(r"[\s\+\-_]", "", name_lower)
        return cleaned == "aha" or cleaned.startswith("aha") or "aha video" in name_lower

    return target_lower in name_lower


def filter_movies_by_ott(movies, platform_name):
    if not platform_name or platform_name.strip().lower() in ("all", "all platforms"):
        return movies

    filtered = []
    for movie in movies:
        providers = movie.get("streaming_providers", [])
        if not isinstance(providers, list):
            continue

        for p in providers:
            p_name = p.get("name") if isinstance(p, dict) else str(p)
            if match_ott_provider(p_name, platform_name):
                filtered.append(movie)
                break

    return filtered


def get_current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None

    conn = get_db()
    user = conn.execute(
        "SELECT id, name, email FROM users WHERE id = ?",
        (user_id,)
    ).fetchone()
    conn.close()
    return user


def personalize_familiar_recommendations(recommendations, user_id):
    """
    Personalize ONLY Familiar recommendations using
    the user's likes, dislikes, watchlist, and taste preferences.
    """
    if not user_id or not recommendations:
        return recommendations

    conn = get_db()
    feedback_rows = conn.execute(
        "SELECT movie_id, feedback FROM movie_feedback WHERE user_id = ?",
        (user_id,)
    ).fetchall()

    watchlist_rows = conn.execute(
        "SELECT movie_id FROM watchlist WHERE user_id = ?",
        (user_id,)
    ).fetchall()

    pref_row = conn.execute(
        "SELECT genres, languages, favourite_movies, ott_platforms, moods FROM user_preferences WHERE user_id = ?",
        (user_id,)
    ).fetchone()
    conn.close()

    liked_ids = {
        str(row["movie_id"])
        for row in feedback_rows
        if row["feedback"] == "like"
    }

    disliked_ids = {
        str(row["movie_id"])
        for row in feedback_rows
        if row["feedback"] == "dislike"
    }

    watchlist_ids = {
        str(row["movie_id"])
        for row in watchlist_rows
    }

    fav_movie_ids = set()
    pref_genres = set()
    pref_languages = []
    pref_moods = []

    if pref_row:
        try:
            favs = json.loads(pref_row["favourite_movies"] or "[]")
            for f in favs:
                if isinstance(f, dict):
                    fav_movie_ids.add(str(f.get("movieId") or f.get("movie_id") or f.get("id", "")))
                else:
                    fav_movie_ids.add(str(f))
        except Exception:
            pass

        try:
            pref_genres = set(json.loads(pref_row["genres"] or "[]"))
        except Exception:
            pass

        try:
            pref_languages = [str(l).strip().lower() for l in json.loads(pref_row["languages"] or "[]")]
        except Exception:
            pass

        try:
            pref_moods = [str(m).strip().lower() for m in json.loads(pref_row["moods"] or "[]")]
        except Exception:
            pass

    # Map moods to genre affinities
    mood_genres = set()
    for mood in pref_moods:
        if "feel-good" in mood or "light" in mood:
            mood_genres.update(["Comedy", "Romance", "Animation"])
        if "intense" in mood or "thrill" in mood:
            mood_genres.update(["Action", "Thriller", "Crime"])
        if "emotional" in mood or "meaningful" in mood:
            mood_genres.update(["Drama", "Romance"])
        if "mind-bending" in mood or "thought" in mood:
            mood_genres.update(["Sci-Fi", "Mystery"])
        if "dark" in mood or "gritty" in mood:
            mood_genres.update(["Crime", "Horror", "Thriller"])

    personalized = []
    for movie in recommendations:
        movie_copy = movie.copy()
        movie_id = str(movie.get("movieId") or movie.get("movie_id"))

        if movie_id in disliked_ids:
            continue

        original_score = float(movie_copy.get("match_score", 0))
        bonus = 0.0

        if movie_id in liked_ids:
            bonus += 0.10

        if movie_id in watchlist_ids:
            bonus += 0.05

        if movie_id in fav_movie_ids:
            bonus += 0.15

        movie_genres = set(movie.get("matched_genres", []) + movie.get("extra_genres", []))
        if not movie_genres and movie.get("genres"):
            movie_genres = set(str(movie.get("genres")).split("|"))

        if pref_genres and movie_genres:
            overlap = pref_genres.intersection(movie_genres)
            if overlap:
                bonus += min(0.08, 0.03 * len(overlap))

        if mood_genres and movie_genres:
            if mood_genres.intersection(movie_genres):
                bonus += 0.04

        orig_lang = str(movie_copy.get("original_language", "")).strip().lower()
        if pref_languages:
            target_codes = set()
            if "hindi" in pref_languages:
                target_codes.add("hi")
            if "english" in pref_languages:
                target_codes.add("en")
            if orig_lang and orig_lang in target_codes:
                bonus += 0.05

        movie_copy["match_score"] = round(min(1.0, original_score + bonus), 4)
        movie_copy["personalization_bonus"] = bonus
        personalized.append(movie_copy)

    personalized.sort(
        key=lambda m: (m.get("match_score", 0), m.get("rating", 0)),
        reverse=True
    )
    return personalized


# -------------------------------------------------------------
# APPLICATION ROUTES
# -------------------------------------------------------------

@app.route("/", methods=["GET"])
def home():
    return render_template("index.html")


@app.route("/genres", methods=["GET"])
def list_genres():
    return jsonify({
        "genres": engine.get_available_genres()
    })


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        data = request.get_json(silent=True)
        if data:
            name = str(data.get("name", "")).strip()
            email = str(data.get("email", "")).strip().lower()
            password = str(data.get("password", ""))
        else:
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")

        if not name or not email or not password:
            return jsonify({
                "success": False,
                "error": "Name, email and password are required."
            }), 400

        if len(password) < 6:
            return jsonify({
                "success": False,
                "error": "Password must be at least 6 characters."
            }), 400

        conn = get_db()
        try:
            cursor = conn.execute(
                """
                INSERT INTO users (name, email, password_hash)
                VALUES (?, ?, ?)
                """,
                (name, email, generate_password_hash(password))
            )
            conn.commit()

            user_id = cursor.lastrowid
            session.clear()
            session["user_id"] = user_id
            session["user_name"] = name

            return jsonify({
                "success": True,
                "message": "Account created successfully.",
                "user": {
                    "id": user_id,
                    "name": name,
                    "email": email,
                    "onboarding_completed": False
                }
            })
        except sqlite3.IntegrityError:
            return jsonify({
                "success": False,
                "error": "An account with this email already exists."
            }), 409
        finally:
            conn.close()

    # Browser GET request: redirect to index with auth parameter
    return redirect("/?auth=signup")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        data = request.get_json(silent=True)
        if data:
            email = str(data.get("email", "")).strip().lower()
            password = str(data.get("password", ""))
        else:
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")

        conn = get_db()
        user = conn.execute(
            "SELECT * FROM users WHERE email = ?",
            (email,)
        ).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            pref_row = conn.execute(
                "SELECT onboarding_completed FROM user_preferences WHERE user_id = ?",
                (user["id"],)
            ).fetchone()
            conn.close()

            session.clear()
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]

            onboarding_completed = bool(pref_row["onboarding_completed"]) if pref_row else False

            return jsonify({
                "success": True,
                "message": "Login successful.",
                "user": {
                    "id": user["id"],
                    "name": user["name"],
                    "email": user["email"],
                    "onboarding_completed": onboarding_completed
                }
            })

        conn.close()

        return jsonify({
            "success": False,
            "error": "Invalid email or password."
        }), 401

    # Browser GET request: redirect to index with auth parameter
    return redirect("/?auth=login")


@app.route("/logout", methods=["GET", "POST"])
def logout():
    session.clear()
    if request.method == "POST":
        return jsonify({
            "success": True,
            "message": "Logged out successfully."
        })
    return redirect("/")


@app.route("/me", methods=["GET"])
def me():
    user = get_current_user()
    if not user:
        return jsonify({
            "logged_in": False
        })

    conn = get_db()
    pref_row = conn.execute(
        "SELECT onboarding_completed FROM user_preferences WHERE user_id = ?",
        (user["id"],)
    ).fetchone()
    conn.close()

    onboarding_completed = bool(pref_row["onboarding_completed"]) if pref_row else False

    return jsonify({
        "logged_in": True,
        "user": {
            "id": user["id"],
            "name": user["name"],
            "email": user["email"],
            "onboarding_completed": onboarding_completed
        }
    })


@app.route("/preferences", methods=["GET", "POST"])
def user_preferences_route():
    user = get_current_user()
    if not user:
        return jsonify({
            "success": False,
            "error": "Please login first."
        }), 401

    conn = get_db()

    if request.method == "GET":
        pref = conn.execute(
            """
            SELECT genres, languages, favourite_movies, ott_platforms, moods, onboarding_completed, updated_at
            FROM user_preferences
            WHERE user_id = ?
            """,
            (user["id"],)
        ).fetchone()
        conn.close()

        if not pref:
            return jsonify({
                "success": True,
                "preferences": {
                    "genres": [],
                    "languages": [],
                    "favourite_movies": [],
                    "ott_platforms": [],
                    "moods": []
                },
                "onboarding_completed": False
            })

        def parse_json(val, default):
            if not val:
                return default
            try:
                return json.loads(val)
            except Exception:
                return default

        return jsonify({
            "success": True,
            "preferences": {
                "genres": parse_json(pref["genres"], []),
                "languages": parse_json(pref["languages"], []),
                "favourite_movies": parse_json(pref["favourite_movies"], []),
                "ott_platforms": parse_json(pref["ott_platforms"], []),
                "moods": parse_json(pref["moods"], [])
            },
            "onboarding_completed": bool(pref["onboarding_completed"]),
            "updated_at": pref["updated_at"]
        })

    # POST
    data = request.get_json(silent=True) or {}
    genres = data.get("genres", [])
    languages = data.get("languages", [])
    favourite_movies = data.get("favourite_movies", [])
    ott_platforms = data.get("ott_platforms", [])
    moods = data.get("moods", [])
    onboarding_completed = 1 if data.get("onboarding_completed", True) else 0

    conn.execute(
        """
        INSERT INTO user_preferences
        (user_id, genres, languages, favourite_movies, ott_platforms, moods, onboarding_completed, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(user_id)
        DO UPDATE SET
            genres = excluded.genres,
            languages = excluded.languages,
            favourite_movies = excluded.favourite_movies,
            ott_platforms = excluded.ott_platforms,
            moods = excluded.moods,
            onboarding_completed = excluded.onboarding_completed,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            user["id"],
            json.dumps(genres),
            json.dumps(languages),
            json.dumps(favourite_movies),
            json.dumps(ott_platforms),
            json.dumps(moods),
            onboarding_completed
        )
    )
    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "message": "Preferences saved successfully.",
        "onboarding_completed": bool(onboarding_completed)
    })


# -------------------------------------------------------------

# =============================================================
# OTT-BASED HOMEPAGE & PROVIDER CATALOGUE ENDPOINTS
# =============================================================

CANONICAL_OTT_PLATFORMS = [
    {
        "id": "netflix",
        "name": "Netflix",
        "logo": "https://image.tmdb.org/t/p/w92/rK1KljqmbvO9HQa1PBFLILWah72.png",
        "base_url": "https://www.netflix.com/watch"
    },
    {
        "id": "amazon-prime-video",
        "name": "Amazon Prime Video",
        "logo": "https://image.tmdb.org/t/p/w92/emthp39XA2zhzgTvILudWi373Zl.jpg",
        "base_url": "https://www.primevideo.com"
    },
    {
        "id": "jiohotstar",
        "name": "JioHotstar",
        "logo": "https://image.tmdb.org/t/p/w92/7rwZrr571c6vWqH6iHkR8y8Q1vU.png",
        "base_url": "https://www.hotstar.com/in"
    },
    {
        "id": "zee5",
        "name": "ZEE5",
        "logo": "https://image.tmdb.org/t/p/w92/v0mnL0qYvGgVpDqWf0uV1zXg7w8.png",
        "base_url": "https://www.zee5.com/movies"
    },
    {
        "id": "amazon-mx-player",
        "name": "Amazon MX Player",
        "logo": "https://image.tmdb.org/t/p/w92/mxplayer_logo.png",
        "base_url": "https://www.mxplayer.in/movie"
    },
    {
        "id": "sonyliv",
        "name": "SonyLIV",
        "logo": "https://image.tmdb.org/t/p/w92/sonyliv_logo.png",
        "base_url": "https://www.sonyliv.com/movies"
    },
    {
        "id": "apple-tv-plus",
        "name": "Apple TV+",
        "logo": "https://image.tmdb.org/t/p/w92/2E03qPhJSLHAIO2xZ9fKr8xAwSS.jpg",
        "base_url": "https://tv.apple.com/in"
    },
    {
        "id": "aha",
        "name": "aha",
        "logo": "https://image.tmdb.org/t/p/w92/aha_logo.png",
        "base_url": "https://www.aha.video/movies"
    }
]

def is_generic_homepage(url):
    if not url:
        return True
    url_clean = str(url).strip().rstrip("/")
    generic_domains = [
        "https://www.netflix.com/watch",
        "https://www.netflix.com",
        "https://www.primevideo.com",
        "https://www.hotstar.com/in",
        "https://www.hotstar.com",
        "https://www.zee5.com/movies",
        "https://www.zee5.com",
        "https://www.mxplayer.in",
        "https://www.mxplayer.in/movie",
        "https://www.sonyliv.com/movies",
        "https://www.sonyliv.com",
        "https://tv.apple.com/in",
        "https://tv.apple.com",
        "https://www.aha.video/movies",
        "https://www.aha.video",
        "https://www.themoviedb.org"
    ]
    return url_clean in [g.rstrip("/") for g in generic_domains]


def resolve_watch_url_for_provider(movie, target_provider=None):
    """
    Deterministically resolve verified title-specific Watch Now URL for India OTT platforms.
    Never returns generic platform homepages or information pages as watch links.
    Returns (url, provider_name) or (None, None).
    """
    if not movie or not isinstance(movie, dict):
        return None, None

    # 0. Check verified streaming_availability table for India region
    t_cand = movie.get("tmdb_id") or movie.get("tmdbId")
    if t_cand:
        try:
            t_int = int(t_cand)
            service = get_streaming_service()
            cached_db_provs = service.get_cached_providers(t_int, region="IN")
            if cached_db_provs:
                if target_provider:
                    for cp in cached_db_provs:
                        s_url = cp.get("web_url")
                        s_name = cp.get("provider_name", "")
                        if s_url and match_ott_provider(s_name, target_provider) and not is_generic_homepage(s_url):
                            return s_url, s_name
                else:
                    for cp in cached_db_provs:
                        s_url = cp.get("web_url")
                        s_name = cp.get("provider_name", "")
                        if s_url and not is_generic_homepage(s_url):
                            return s_url, s_name
        except Exception:
            pass

    # 1. Check watchmode_sources for verified title-specific web_url
    wm_sources = movie.get("watchmode_sources", [])
    if isinstance(wm_sources, list) and wm_sources:
        if target_provider:
            for src in wm_sources:
                s_name = src.get("name", "")
                s_url = src.get("web_url")
                if s_url and match_ott_provider(s_name, target_provider) and not is_generic_homepage(s_url):
                    return s_url, s_name
        else:
            priority_order = [
                "netflix", "amazon prime video", "jiohotstar",
                "sonyliv", "zee5", "apple tv+", "amazon mx player", "aha"
            ]
            for prio in priority_order:
                for src in wm_sources:
                    s_name = src.get("name", "")
                    s_url = src.get("web_url")
                    if s_url and match_ott_provider(s_name, prio) and not is_generic_homepage(s_url):
                        return s_url, s_name

    # 2. Check streaming_providers if explicit web_url or url is supplied
    providers = movie.get("streaming_providers", [])
    if isinstance(providers, list) and providers:
        if target_provider:
            for p in providers:
                if isinstance(p, dict):
                    p_name = p.get("name", "")
                    p_url = p.get("web_url") or p.get("url")
                    if p_url and match_ott_provider(p_name, target_provider) and not is_generic_homepage(p_url):
                        return p_url, p_name
        else:
            priority_order = [
                "netflix", "amazon prime video", "jiohotstar",
                "sonyliv", "zee5", "apple tv+", "amazon mx player", "aha"
            ]
            for prio in priority_order:
                for p in providers:
                    if isinstance(p, dict):
                        p_name = p.get("name", "")
                        p_url = p.get("web_url") or p.get("url")
                        if p_url and match_ott_provider(p_name, prio) and not is_generic_homepage(p_url):
                            return p_url, p_name

    # 3. Direct watch_now_url if already attached and valid
    direct_url = movie.get("watch_now_url")
    if direct_url and not is_generic_homepage(direct_url):
        return direct_url, movie.get("provider")

    return None, None


@app.route("/trending-banner", methods=["GET"])
def get_trending_banner():
    """Retrieve top featured trending or popular movie for India OTT banner with fallback."""
    trending_movie = None
    label = "POPULAR ACROSS OTT IN INDIA"

    # 1. Preferred: TMDB trending movie intersected with verified Indian streaming availability
    if TMDB_API_TOKEN:
        try:
            url = f"{TMDB_BASE_URL}/trending/movie/week?language=en-US"
            data = safe_tmdb_get(url)
            if data and "results" in data:
                for cand in data.get("results", []):
                    if cand.get("media_type") and cand.get("media_type") != "movie":
                        continue
                    t_id = cand.get("id")
                    if not t_id:
                        continue
                    meta = get_tmdb_metadata(t_id) or {}
                    provs = meta.get("streaming_providers", [])
                    if provs:
                        label = "TRENDING ACROSS OTT IN INDIA"
                        watch_url, prov_name = resolve_watch_url_for_provider(meta)
                        backdrop_path = cand.get("backdrop_path") or cand.get("poster_path")
                        backdrop_url = f"https://image.tmdb.org/t/p/original{backdrop_path}" if backdrop_path else meta.get("poster")
                        rd = cand.get("release_date") or meta.get("release_date", "")
                        trending_movie = {
                            "movie_id": f"tmdb:{t_id}",
                            "tmdb_id": t_id,
                            "title": cand.get("title") or meta.get("title", "Movie"),
                            "release_year": rd[:4] if len(rd) >= 4 else "2024",
                            "tmdb_rating": round(float(cand.get("vote_average", 8.0)), 1),
                            "overview": cand.get("overview") or meta.get("overview", "Trending across major streaming platforms in India."),
                            "poster": meta.get("poster"),
                            "backdrop": backdrop_url,
                            "provider": prov_name or (provs[0].get("name") if isinstance(provs[0], dict) else str(provs[0])),
                            "watch_now_url": watch_url,
                            "label": label
                        }
                        break
        except Exception as e:
            print("TRENDING TMDB ERROR:", e)

    # 2. Transparent fallback: popular India-streamed movie from catalogue cache
    if not trending_movie:
        candidates = []
        for mid, m in POSTER_CACHE.items():
            if m.get("poster") and "placeholder" not in m.get("poster"):
                provs = m.get("streaming_providers", [])
                if provs:
                    r_val = m.get("tmdb_rating")
                    try:
                        r = float(r_val)
                    except (ValueError, TypeError):
                        r = 0.0
                    rd = m.get("release_date") or ""
                    candidates.append((mid, m, r, rd))

        if candidates:
            candidates.sort(key=lambda x: (-x[2], x[3]), reverse=False)
            for best_mid, best_m, best_r, best_rd in candidates:
                canonical_t = resolve_canonical_movie_title(best_mid, best_m, best_m.get("tmdb_id"))
                if not canonical_t or canonical_t.strip().lower() == "movie":
                    continue

                watch_url, prov_name = resolve_watch_url_for_provider(best_m)
                backdrop_url = best_m.get("poster", "").replace("/w500/", "/original/") if best_m.get("poster") else None
                provs = best_m.get("streaming_providers", [])
                primary_prov = prov_name or (provs[0].get("name") if isinstance(provs[0], dict) else str(provs[0])) if provs else "Streaming Platform"
                rel_year = best_rd[:4] if len(best_rd) >= 4 and best_rd[:4].isdigit() else ""

                trending_movie = {
                    "movie_id": str(best_mid),
                    "tmdb_id": best_m.get("tmdb_id"),
                    "title": canonical_t,
                    "release_year": rel_year,
                    "tmdb_rating": best_r if best_r > 0 else (best_m.get("tmdb_rating") or "N/A"),
                    "overview": best_m.get("overview") or "A featured cinematic title popular across major streaming platforms in India.",
                    "poster": best_m.get("poster"),
                    "backdrop": backdrop_url or best_m.get("poster"),
                    "provider": primary_prov,
                    "watch_now_url": watch_url,
                    "label": "POPULAR ACROSS OTT IN INDIA"
                }
                break

    return jsonify({
        "success": True,
        "movie": trending_movie
    })


@app.route("/provider-shelves", methods=["GET"])
def get_provider_shelves():
    """Returns horizontal movie shelves for all 8 Indian OTT platforms with personalization."""
    user = get_current_user()
    user_prefs = None
    user_dislikes = set()
    user_likes = set()

    if user:
        conn = get_db()
        row = conn.execute(
            "SELECT genres, languages, favourite_movies, ott_platforms, moods FROM user_preferences WHERE user_id = ?",
            (user["id"],)
        ).fetchone()

        fb_rows = conn.execute(
            "SELECT movie_id, feedback FROM movie_feedback WHERE user_id = ?",
            (user["id"],)
        ).fetchall()
        conn.close()

        for fb in fb_rows:
            if fb["feedback"] == "dislike":
                user_dislikes.add(str(fb["movie_id"]))
            elif fb["feedback"] == "like":
                user_likes.add(str(fb["movie_id"]))

        if row:
            user_prefs = {
                "genres": parse_json(row["genres"], []),
                "languages": parse_json(row["languages"], []),
                "favourite_movies": parse_json(row["favourite_movies"], []),
                "moods": parse_json(row["moods"], [])
            }

    shelves = []

    for platform in CANONICAL_OTT_PLATFORMS:
        p_name = platform["name"]
        matched_movies = []

        for mid, m in POSTER_CACHE.items():
            # Exclude explicitly disliked movies
            if str(mid) in user_dislikes:
                continue

            provs = m.get("streaming_providers", [])
            for p in provs:
                p_curr = p.get("name") if isinstance(p, dict) else str(p)
                if match_ott_provider(p_curr, p_name):
                    title = resolve_canonical_movie_title(mid, m, m.get("tmdb_id"))
                    if not title or title.strip().lower() == "movie":
                        # Incomplete title record excluded from visible shelf
                        break

                    genres = ""
                    try:
                        if str(mid).isdigit():
                            m_row = engine.movies[engine.movies["movieId"] == int(mid)]
                            if not m_row.empty:
                                genres = m_row.iloc[0]["genres"]
                        elif m.get("genres"):
                            genres = m.get("genres")
                    except Exception:
                        pass

                    r_val = m.get("tmdb_rating")
                    try:
                        r = float(r_val)
                    except (ValueError, TypeError):
                        r = 0.0

                    rd = m.get("release_date") or ""
                    watch_url, _ = resolve_watch_url_for_provider(m, p_name)

                    # Compute personalization score
                    score = r
                    if user_prefs:
                        if user_prefs.get("genres"):
                            for g in user_prefs["genres"]:
                                if isinstance(g, str) and g.lower() in genres.lower():
                                    score += 1.5
                        if user_prefs.get("favourite_movies"):
                            for fav in user_prefs["favourite_movies"]:
                                fav_str = ""
                                if isinstance(fav, str):
                                    fav_str = fav
                                elif isinstance(fav, dict):
                                    fav_str = fav.get("title") or fav.get("name") or str(fav.get("movieId") or "")
                                else:
                                    fav_str = str(fav)
                                if fav_str and fav_str.lower() in title.lower():
                                    score += 3.0
                        if user_prefs.get("languages"):
                            movie_lang = str(m.get("original_language") or "").lower()
                            for l in user_prefs["languages"]:
                                if isinstance(l, str) and l.lower() in movie_lang:
                                    score += 1.0

                    if str(mid) in user_likes:
                        score += 2.0

                    matched_movies.append({
                        "movieId": int(mid) if str(mid).isdigit() else mid,
                        "movie_id": str(mid),
                        "tmdb_id": m.get("tmdb_id"),
                        "title": title,
                        "genres": genres,
                        "release_year": rd[:4] if len(rd) >= 4 else "N/A",
                        "tmdb_rating": r if r > 0 else "N/A",
                        "poster": m.get("poster"),
                        "poster_url": m.get("poster"),
                        "overview": m.get("overview", "Movie overview unavailable."),
                        "provider": p_name,
                        "watch_now_url": watch_url,
                        "score": score
                    })
                    break

        matched_movies.sort(key=lambda x: -x["score"])
        shelf_movies = matched_movies[:30]

        shelves.append({
            "provider_id": platform["id"],
            "name": p_name,
            "logo": platform["logo"],
            "count": len(matched_movies),
            "movies": shelf_movies
        })

    return jsonify({
        "success": True,
        "shelves": shelves
    })


@app.route("/provider/<provider_name>/movies", methods=["GET"])
def get_provider_movies_catalogue(provider_name):
    """Dedicated full-list provider catalogue with non-overlapping year ranges."""
    year_range = request.args.get("year_range", "all").strip().lower()
    page = int(request.args.get("page", 1))
    limit = int(request.args.get("limit", 24))

    matched_movies = []

    for mid, m in POSTER_CACHE.items():
        provs = m.get("streaming_providers", [])
        for p in provs:
            p_curr = p.get("name") if isinstance(p, dict) else str(p)
            if match_ott_provider(p_curr, provider_name):
                rd = m.get("release_date") or ""
                year = int(rd[:4]) if len(rd) >= 4 and rd[:4].isdigit() else None

                # Non-overlapping inclusive ranges:
                # 2022–2026, 2018–2021, 2014–2017, 2010–2013, 2005–2009, Before 2005
                year_match = True
                if year_range == "2022-2026":
                    year_match = year is not None and 2022 <= year <= 2026
                elif year_range == "2018-2021":
                    year_match = year is not None and 2018 <= year <= 2021
                elif year_range == "2014-2017":
                    year_match = year is not None and 2014 <= year <= 2017
                elif year_range == "2010-2013":
                    year_match = year is not None and 2010 <= year <= 2013
                elif year_range == "2005-2009":
                    year_match = year is not None and 2005 <= year <= 2009
                elif year_range == "before-2005":
                    year_match = year is not None and year < 2005

                if not year_match:
                    break

                title = resolve_canonical_movie_title(mid, m, m.get("tmdb_id"))
                if not title or title.strip().lower() == "movie":
                    break

                genres = ""
                try:
                    if str(mid).isdigit():
                        m_row = engine.movies[engine.movies["movieId"] == int(mid)]
                        if not m_row.empty:
                            genres = m_row.iloc[0]["genres"]
                    elif m.get("genres"):
                        genres = m.get("genres")
                except Exception:
                    pass

                r_val = m.get("tmdb_rating")
                try:
                    r = float(r_val)
                except (ValueError, TypeError):
                    r = 0.0

                watch_url, _ = resolve_watch_url_for_provider(m, provider_name)

                matched_movies.append({
                    "movieId": int(mid) if str(mid).isdigit() else mid,
                    "movie_id": str(mid),
                    "tmdb_id": m.get("tmdb_id"),
                    "title": title,
                    "genres": genres,
                    "release_year": rd[:4] if len(rd) >= 4 else "N/A",
                    "tmdb_rating": r if r > 0 else "N/A",
                    "poster": m.get("poster"),
                    "poster_url": m.get("poster"),
                    "overview": m.get("overview", "Movie overview unavailable."),
                    "provider": provider_name,
                    "watch_now_url": watch_url or "https://www.netflix.com/watch"
                })
                break

    matched_movies.sort(key=lambda x: (
        float(x["tmdb_rating"]) if isinstance(x["tmdb_rating"], (int, float)) else 0.0
    ), reverse=True)

    total_count = len(matched_movies)
    start_idx = (page - 1) * limit
    end_idx = start_idx + limit
    paginated = matched_movies[start_idx:end_idx]
    total_pages = max(1, (total_count + limit - 1) // limit)

    return jsonify({
        "success": True,
        "provider_name": provider_name,
        "year_range": year_range,
        "total_count": total_count,
        "page": page,
        "total_pages": total_pages,
        "movies": paginated
    })


@app.route("/watch-url/<movie_id>", methods=["GET"])
def get_single_watch_url(movie_id):
    """Returns single verified Watch Now URL for given movie and optional provider context."""
    provider = request.args.get("provider")
    movie_id_str = str(movie_id).strip()
    m = POSTER_CACHE.get(movie_id_str)
    if not m:
        try:
            m_data = engine.get_movie_by_id(movie_id_str)
            if m_data:
                enriched = enrich_recommendations([m_data])
                if enriched:
                    m = enriched[0]
        except Exception:
            pass

    if not m:
        return jsonify({
            "success": True,
            "watch_now_url": None,
            "provider_name": None,
            "available": False
        })

    watch_url, prov_name = resolve_watch_url_for_provider(m, provider)
    return jsonify({
        "success": True,
        "watch_now_url": watch_url,
        "provider_name": prov_name,
        "available": bool(watch_url)
    })


# -------------------------------------------------------------
# PARTY MODE ROUTES (SPECIFICATION PART 7 & PART 12)
# -------------------------------------------------------------

def generate_party_code():
    """Generate cryptographically secure, unguessable party invitation code."""
    chars = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    conn = get_db()
    for _ in range(100):
        token = "".join(secrets.choice(chars) for _ in range(6))
        code = f"PARTY-{token}"
        if not conn.execute("SELECT 1 FROM parties WHERE unique_code = ?", (code,)).fetchone():
            conn.close()
            return code
    conn.close()
    return f"PARTY-{secrets.token_hex(4).upper()}"


def get_party_membership(code):
    """
    Securely verify room membership and host authorization.
    Returns (party_row, participant_row, is_host).
    """
    code = str(code).strip().upper()
    conn = get_db()
    party = conn.execute("""
        SELECT id, party_name, unique_code, host_user_id, host_name, host_session_token,
               selected_movie_id, selected_movie_title, selected_movie_poster, selected_movie_year,
               status, created_at, started_at
        FROM parties WHERE unique_code = ?
    """, (code,)).fetchone()

    if not party:
        conn.close()
        return None, None, False

    user = get_current_user()
    token = session.get(f"party_token_{code}")
    host_token = session.get(f"party_host_token_{code}")

    participant = None
    if user:
        participant = conn.execute(
            "SELECT * FROM party_participants WHERE party_code = ? AND user_id = ?",
            (code, user["id"])
        ).fetchone()

    if not participant and token:
        participant = conn.execute(
            "SELECT * FROM party_participants WHERE party_code = ? AND session_token = ?",
            (code, token)
        ).fetchone()

    is_host = False
    if user and party["host_user_id"] and user["id"] == party["host_user_id"]:
        is_host = True
    elif host_token and party["host_session_token"] and host_token == party["host_session_token"]:
        is_host = True

    conn.close()
    return party, participant, is_host


@app.route("/party/create", methods=["POST"])
def party_create():
    """Create a real private party room with host and selected movie."""
    user = get_current_user()
    data = request.get_json(silent=True) or {}

    party_name = str(data.get("party_name") or data.get("name") or "").strip()
    host_name = str(data.get("host_name", "")).strip()

    if user:
        if not host_name:
            host_name = user["name"]
        host_id = user["id"]
    else:
        if not host_name:
            host_name = "Host"
        host_id = None

    if not party_name:
        return jsonify({
            "success": False,
            "error": "Party name is required."
        }), 400

    # Selected movie is mandatory. Never silently select a default!
    selected_movie_id = str(data.get("movie_id") or data.get("selected_movie_id") or "").strip()
    selected_movie_title = str(data.get("movie_title") or data.get("selected_movie_title") or "").strip()
    selected_movie_poster = str(data.get("movie_poster") or data.get("selected_movie_poster") or "").strip()
    selected_movie_year = str(data.get("movie_year") or data.get("selected_movie_year") or "").strip()

    if not selected_movie_id or not selected_movie_title:
        return jsonify({
            "success": False,
            "error": "A valid movie selection is required to create a watch party."
        }), 400

    # If poster is missing, fetch from cache
    if not selected_movie_poster and selected_movie_id in POSTER_CACHE:
        selected_movie_poster = POSTER_CACHE[selected_movie_id].get("poster", "")

    code = generate_party_code()
    host_session_token = secrets.token_hex(16)
    conn = get_db()

    conn.execute(
        """
        INSERT INTO parties (
            party_name, unique_code, host_user_id, host_name, host_session_token,
            selected_movie_id, selected_movie_title, selected_movie_poster, selected_movie_year,
            status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'WAITING_FOR_PARTICIPANTS')
        """,
        (
            party_name, code, host_id, host_name, host_session_token,
            selected_movie_id, selected_movie_title, selected_movie_poster, selected_movie_year
        )
    )

    # Host is initially NOT_READY
    conn.execute(
        """
        INSERT INTO party_participants (party_code, user_id, display_name, ready_status, session_token)
        VALUES (?, ?, ?, 'NOT_READY', ?)
        """,
        (code, host_id, host_name, host_session_token)
    )

    # Backwards compatibility with legacy tables
    try:
        conn.execute(
            "INSERT INTO watch_parties (code, name, host_name, host_id) VALUES (?, ?, ?, ?)",
            (code, party_name, host_name, host_id)
        )
        conn.execute(
            "INSERT INTO party_members (party_code, member_name, genres) VALUES (?, ?, ?)",
            (code, host_name, json.dumps(data.get("genres", [])))
        )
    except Exception:
        pass

    try:
        party_service.get_or_create_playback_state(
            conn, code, host_user_id=host_id, selected_movie_id=selected_movie_id
        )
    except Exception:
        pass

    conn.commit()
    conn.close()

    # Save secure host session tokens
    session[f"party_token_{code}"] = host_session_token
    session[f"party_host_token_{code}"] = host_session_token
    session[f"party_name_{code}"] = host_name

    return jsonify({
        "success": True,
        "party_code": code,
        "party": {
            "code": code,
            "name": party_name,
            "host_name": host_name,
            "is_host": True,
            "status": "WAITING_FOR_PARTICIPANTS",
            "selected_movie": {
                "id": selected_movie_id,
                "title": selected_movie_title,
                "poster": selected_movie_poster,
                "year": selected_movie_year
            }
        },
        "members": [{"name": host_name, "ready_status": "NOT_READY", "genres": []}]
    })


@app.route("/party/join", methods=["POST"])
def party_join():
    """Join an open party room using display name and code."""
    data = request.get_json(silent=True) or {}
    code = str(data.get("party_code") or data.get("code") or "").strip().upper()
    user = get_current_user()
    display_name = str(data.get("display_name") or data.get("member_name") or "").strip()

    if not display_name:
        if user:
            display_name = user["name"]
        else:
            display_name = "Guest"

    if not code:
        return jsonify({
            "success": False,
            "error": "Party code is required."
        }), 400

    conn = get_db()
    party = conn.execute(
        "SELECT unique_code, party_name, status, host_name, host_user_id, host_session_token FROM parties WHERE unique_code = ?",
        (code,)
    ).fetchone()

    if not party:
        conn.close()
        return jsonify({
            "success": False,
            "error": "Invalid invitation code. Party room does not exist."
        }), 404

    if party["status"] in ("STARTED", "COMPLETED", "CANCELLED"):
        conn.close()
        return jsonify({
            "success": False,
            "error": "This watch party is already in progress or closed."
        }), 400

    user_id = user["id"] if user else None

    # Duplicate participant prevention
    existing_p = None
    if user_id:
        existing_p = conn.execute(
            "SELECT id, display_name, ready_status, session_token FROM party_participants WHERE party_code = ? AND user_id = ?",
            (code, user_id)
        ).fetchone()
    else:
        existing_token = session.get(f"party_token_{code}")
        if existing_token:
            existing_p = conn.execute(
                "SELECT id, display_name, ready_status, session_token FROM party_participants WHERE party_code = ? AND session_token = ?",
                (code, existing_token)
            ).fetchone()

    if existing_p:
        token = existing_p["session_token"] or secrets.token_hex(16)
        conn.execute(
            "UPDATE party_participants SET display_name = ?, session_token = ? WHERE id = ?",
            (display_name, token, existing_p["id"])
        )
    else:
        # Check name collision in room
        name_taken = conn.execute(
            "SELECT id FROM party_participants WHERE party_code = ? AND LOWER(display_name) = LOWER(?)",
            (code, display_name)
        ).fetchone()
        if name_taken:
            conn.close()
            return jsonify({
                "success": False,
                "error": "This display name is already taken in this party. Please choose another name."
            }), 400

        token = secrets.token_hex(16)
        conn.execute(
            """
            INSERT INTO party_participants (party_code, user_id, display_name, ready_status, session_token)
            VALUES (?, ?, ?, 'NOT_READY', ?)
            """,
            (code, user_id, display_name, token)
        )

    try:
        conn.execute(
            """
            INSERT INTO party_members (party_code, member_name, genres)
            VALUES (?, ?, ?)
            """,
            (code, display_name, json.dumps(data.get("genres", [])))
        )
    except Exception:
        pass

    conn.commit()

    participants_rows = conn.execute(
        "SELECT display_name, ready_status FROM party_participants WHERE party_code = ?",
        (code,)
    ).fetchall()

    conn.close()

    session[f"party_token_{code}"] = token
    session[f"party_name_{code}"] = display_name

    members_list = [{"name": r["display_name"], "ready_status": r["ready_status"], "genres": []} for r in participants_rows]

    return jsonify({
        "success": True,
        "party_code": code,
        "message": f"Successfully joined {party['party_name']}!",
        "members": members_list
    })


@app.route("/party/<code>", methods=["GET"])
def party_get(code):
    """Retrieve party room state, participants, readiness, and start gating status."""
    code = str(code).strip().upper()
    party, participant, is_host = get_party_membership(code)

    if not party:
        return jsonify({
            "success": False,
            "error": "Party not found."
        }), 404

    if not participant:
        return jsonify({
            "success": False,
            "error": "Access denied. You must join this party first."
        }), 403

    conn = get_db()
    participants_rows = conn.execute(
        "SELECT id, display_name, ready_status, user_id, session_token FROM party_participants WHERE party_code = ?",
        (code,)
    ).fetchall()

    playback_state = None
    playback_source = None
    try:
        playback_state = party_service.get_or_create_playback_state(
            conn, code, host_user_id=party["host_user_id"], selected_movie_id=party["selected_movie_id"]
        )
        if playback_state.get("media_source_id"):
            s_row = conn.execute("""
                SELECT id, tmdb_id, provider, external_id, title, canonical_url,
                       embed_url, source_type, license_info
                FROM playback_sources
                WHERE id = ? AND is_verified = 1
            """, (playback_state["media_source_id"],)).fetchone()
            if s_row:
                playback_source = dict(s_row)
    except Exception as e:
        logger.warning(f"Error fetching party playback state: {e}")

    conn.close()

    participants = []
    all_ready = True
    for r in participants_rows:
        is_p_host = False
        if party["host_user_id"] and r["user_id"] == party["host_user_id"]:
            is_p_host = True
        elif party["host_session_token"] and dict(r).get("session_token") == party["host_session_token"]:
            is_p_host = True

        is_me = (r["id"] == participant["id"])
        status_str = r["ready_status"]
        if status_str != "READY":
            all_ready = False
        participants.append({
            "display_name": r["display_name"],
            "ready_status": status_str,
            "is_host": is_p_host,
            "is_me": is_me
        })

    participant_count = len(participants)
    can_start = (
        is_host
        and participant_count >= 2
        and all_ready
        and party["status"] != "STARTED"
    )

    # Resolve watch URL
    watch_url = None
    m_cache = POSTER_CACHE.get(party["selected_movie_id"])
    if m_cache:
        w_url, _ = resolve_watch_url_for_provider(m_cache)
        if w_url:
            watch_url = w_url

    return jsonify({
        "success": True,
        "party": {
            "code": party["unique_code"],
            "name": party["party_name"],
            "host_name": party["host_name"],
            "is_host": is_host,
            "status": party["status"],
            "selected_movie": {
                "id": party["selected_movie_id"],
                "title": party["selected_movie_title"],
                "poster": party["selected_movie_poster"] or (m_cache.get("poster") if m_cache else None),
                "year": party["selected_movie_year"] or "2023",
                "watch_now_url": watch_url
            },
            "created_at": party["created_at"],
            "started_at": party["started_at"]
        },
        "playback_state": playback_state,
        "playback_source": playback_source,
        "participants": participants,
        "members": [{"name": p["display_name"], "genres": [], "ready_status": p["ready_status"]} for p in participants],
        "participant_count": participant_count,
        "all_ready": all_ready,
        "can_start": can_start,
        "watch_now_url": watch_url if party["status"] == "STARTED" else None
    })


@app.route("/party/<code>/ready", methods=["POST"])
def party_toggle_ready(code):
    """Mark participant as READY or NOT_READY."""
    code = str(code).strip().upper()
    party, participant, is_host = get_party_membership(code)

    if not party:
        return jsonify({
            "success": False,
            "error": "Party not found."
        }), 404

    if not participant:
        return jsonify({
            "success": False,
            "error": "Access denied. You must join this party first."
        }), 403

    data = request.get_json(silent=True) or {}
    new_status = "READY" if participant["ready_status"] != "READY" else "NOT_READY"
    if "status" in data:
        new_status = "READY" if str(data["status"]).upper() == "READY" else "NOT_READY"

    conn = get_db()
    conn.execute(
        "UPDATE party_participants SET ready_status = ? WHERE id = ?",
        (new_status, participant["id"])
    )
    conn.commit()

    participants_rows = conn.execute(
        "SELECT display_name, ready_status FROM party_participants WHERE party_code = ?",
        (code,)
    ).fetchall()
    conn.close()

    return jsonify({
        "success": True,
        "display_name": participant["display_name"],
        "ready_status": new_status,
        "participants": [{"display_name": r["display_name"], "ready_status": r["ready_status"]} for r in participants_rows]
    })


@app.route("/party/<code>/start", methods=["POST"])
def party_start_movie(code):
    """Server-gated Start Movie action: only verified host can start when >= 2 viewers and 100% ready."""
    code = str(code).strip().upper()
    party, participant, is_host = get_party_membership(code)

    if not party:
        return jsonify({
            "success": False,
            "error": "Party room not found."
        }), 404

    if not is_host:
        return jsonify({
            "success": False,
            "error": "Only the host can start the movie."
        }), 403

    if party["status"] == "STARTED":
        return jsonify({
            "success": True,
            "status": "STARTED",
            "message": "Movie is already in progress."
        })

    conn = get_db()
    participants = conn.execute(
        "SELECT id, display_name, ready_status, user_id, session_token FROM party_participants WHERE party_code = ?",
        (code,)
    ).fetchall()

    if len(participants) < 2:
        conn.close()
        return jsonify({
            "success": False,
            "error": "Cannot start: At least two participants (including host) must join the room."
        }), 400

    unready = [p["display_name"] for p in participants if p["ready_status"] != "READY"]
    if unready:
        conn.close()
        return jsonify({
            "success": False,
            "error": f"Cannot start: Waiting for all viewers to mark ready. Not ready: {', '.join(unready)}."
        }), 400

    # Ensure host is ready
    host_ready = False
    for p in participants:
        is_p_host = False
        if party["host_user_id"] and p["user_id"] == party["host_user_id"]:
            is_p_host = True
        elif party["host_session_token"] and dict(p).get("session_token") == party["host_session_token"]:
            is_p_host = True
        if is_p_host and p["ready_status"] == "READY":
            host_ready = True
            break

    if not host_ready:
        conn.close()
        return jsonify({
            "success": False,
            "error": "Cannot start: Host must also mark Ready."
        }), 400

    conn.execute(
        "UPDATE parties SET status = 'STARTED', started_at = CURRENT_TIMESTAMP WHERE unique_code = ?",
        (code,)
    )
    conn.commit()
    conn.close()

    try:
        party_service.event_manager.broadcast(code, "party_started", {"status": "STARTED"})
    except Exception:
        pass

    watch_url = None
    m_cache = POSTER_CACHE.get(party["selected_movie_id"])
    if m_cache:
        w_url, _ = resolve_watch_url_for_provider(m_cache)
        if w_url:
            watch_url = w_url

    return jsonify({
        "success": True,
        "status": "STARTED",
        "message": "Party watch party has started! Redirecting to movie streaming provider.",
        "watch_now_url": watch_url
    })


# =====================================================================
# STAGE 5: PARTY MODE SHARED PLAYBACK & REAL-TIME INTERACTION ROUTES
# =====================================================================

@app.route("/party/<code>/playback", methods=["GET"])
def party_playback_get(code):
    """Retrieve authoritative playback state, expected position, and source."""
    code = str(code).strip().upper()
    party, participant, is_host = get_party_membership(code)
    if not party:
        return jsonify({"success": False, "error": "Party not found."}), 404
    if not participant:
        return jsonify({"success": False, "error": "Access denied. You must join this party first."}), 403

    conn = get_db()
    state = party_service.get_or_create_playback_state(
        conn, code, host_user_id=party["host_user_id"], selected_movie_id=party["selected_movie_id"]
    )
    source = None
    if state.get("media_source_id"):
        s_row = conn.execute("""
            SELECT id, tmdb_id, provider, external_id, title, canonical_url,
                   embed_url, source_type, license_info
            FROM playback_sources
            WHERE id = ? AND is_verified = 1
        """, (state["media_source_id"],)).fetchone()
        if s_row:
            source = dict(s_row)
    conn.close()

    return jsonify({
        "success": True,
        "is_host": is_host,
        "playback_state": state,
        "playback_source": source,
        "server_time": time.time()
    })


@app.route("/party/<code>/playback", methods=["POST"])
def party_playback_post(code):
    """Host-only authoritative playback controls (PLAY, PAUSE, SEEK, ENDED, RATE, SET_SOURCE)."""
    code = str(code).strip().upper()
    party, participant, is_host = get_party_membership(code)
    if not party:
        return jsonify({"success": False, "error": "Party not found."}), 404
    if not participant:
        return jsonify({"success": False, "error": "Access denied. You must join this party first."}), 403
    if not is_host:
        return jsonify({"success": False, "error": "Unauthorized: Only the host can control playback."}), 403

    data = request.get_json(silent=True) or {}
    command = data.get("command")
    if not command:
        return jsonify({"success": False, "error": "command is required."}), 400

    params = data.get("params") or {}
    client_version = data.get("state_version")
    if client_version is not None:
        try:
            client_version = int(client_version)
        except (ValueError, TypeError):
            client_version = None

    actor_name = participant["display_name"]
    actor_id = dict(participant).get("user_id")

    conn = get_db()
    party_service.get_or_create_playback_state(
        conn, code, host_user_id=party["host_user_id"], selected_movie_id=party["selected_movie_id"]
    )
    ok, res, status_code = party_service.apply_playback_command(
        conn, code, command, actor_name, actor_user_id=actor_id,
        is_host=is_host, params=params, client_state_version=client_version
    )
    conn.close()

    if not ok:
        return jsonify({"success": False, "error": res}), status_code

    return jsonify({"success": True, "playback_state": res, "server_time": time.time()})


@app.route("/party/<code>/playback-source", methods=["GET"])
def party_playback_source_get(code):
    """Retrieve verified playable source for the room's movie."""
    code = str(code).strip().upper()
    party, participant, is_host = get_party_membership(code)
    if not party:
        return jsonify({"success": False, "error": "Party not found."}), 404
    if not participant:
        return jsonify({"success": False, "error": "Access denied. You must join this party first."}), 403

    conn = get_db()
    source = party_service.get_playable_source_for_movie(conn, party["selected_movie_id"])
    conn.close()

    if source:
        return jsonify({
            "success": True,
            "has_source": True,
            "source": source
        })
    return jsonify({
        "success": True,
        "has_source": False,
        "message": "No verified embeddable source available for this title."
    })


@app.route("/party/<code>/chat", methods=["GET"])
def party_chat_get(code):
    """Retrieve recent chat history for the party room."""
    code = str(code).strip().upper()
    party, participant, is_host = get_party_membership(code)
    if not party:
        return jsonify({"success": False, "error": "Party not found."}), 404
    if not participant:
        return jsonify({"success": False, "error": "Access denied. You must join this party first."}), 403

    limit = request.args.get("limit", 50, type=int)
    since_id = request.args.get("since_id", 0, type=int)

    conn = get_db()
    messages = party_service.get_room_chat_history(conn, code, limit=limit, since_id=since_id)
    conn.close()

    return jsonify({"success": True, "messages": messages})


@app.route("/party/<code>/chat", methods=["POST"])
def party_chat_post(code):
    """Send a chat message to the room."""
    code = str(code).strip().upper()
    party, participant, is_host = get_party_membership(code)
    if not party:
        return jsonify({"success": False, "error": "Party not found."}), 404
    if not participant:
        return jsonify({"success": False, "error": "Access denied. You must join this party first."}), 403

    data = request.get_json(silent=True) or {}
    raw_message = data.get("message", "")

    sender_name = participant["display_name"]
    sender_id = dict(participant).get("user_id")

    conn = get_db()
    ok, res, status_code = party_service.post_room_chat_message(
        conn, code, sender_name, sender_id, raw_message
    )
    conn.close()

    if not ok:
        return jsonify({"success": False, "error": res}), status_code

    return jsonify({"success": True, "message": res}), 201


@app.route("/party/<code>/react", methods=["POST"])
def party_react_post(code):
    """Send an ephemeral emoji reaction to the room."""
    code = str(code).strip().upper()
    party, participant, is_host = get_party_membership(code)
    if not party:
        return jsonify({"success": False, "error": "Party not found."}), 404
    if not participant:
        return jsonify({"success": False, "error": "Access denied. You must join this party first."}), 403

    data = request.get_json(silent=True) or {}
    emoji = data.get("emoji", "")

    sender_name = participant["display_name"]
    sender_id = dict(participant).get("user_id")

    ok, res, status_code = party_service.post_room_reaction(
        code, sender_name, sender_id, emoji
    )

    if not ok:
        return jsonify({"success": False, "error": res}), status_code

    return jsonify({"success": True, "reaction": res})


@app.route("/party/<code>/sync", methods=["GET"])
def party_sync_get(code):
    """Delta sync endpoint for state, messages, and reactions."""
    code = str(code).strip().upper()
    party, participant, is_host = get_party_membership(code)
    if not party:
        return jsonify({"success": False, "error": "Party not found."}), 404
    if not participant:
        return jsonify({"success": False, "error": "Access denied. You must join this party first."}), 403

    since_version = request.args.get("since_version", 0, type=int)
    since_msg_id = request.args.get("since_msg_id", 0, type=int)
    since_reaction_ts = request.args.get("since_reaction_ts", 0.0, type=float)

    conn = get_db()
    delta = party_service.get_delta_sync(
        conn, code, since_version=since_version,
        since_msg_id=since_msg_id, since_reaction_ts=since_reaction_ts
    )
    conn.close()

    delta["is_host"] = is_host
    return jsonify({"success": True, **delta})


@app.route("/party/<code>/events", methods=["GET"])
def party_events_stream(code):
    """Server-Sent Events (SSE) stream for real-time room push."""
    code = str(code).strip().upper()
    party, participant, is_host = get_party_membership(code)
    if not party or not participant:
        return Response("Unauthorized", status=403, mimetype="text/plain")

    def event_stream():
        q = party_service.event_manager.subscribe(code)
        try:
            yield f"event: connected\ndata: {json.dumps({'status': 'connected', 'room_code': code})}\n\n"
            while True:
                try:
                    event = q.get(timeout=15.0)
                    yield f"event: {event['type']}\ndata: {json.dumps(event['data'])}\n\n"
                except queue.Empty:
                    yield ": ping\n\n"
        finally:
            party_service.event_manager.unsubscribe(code, q)

    return Response(
        stream_with_context(event_stream()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive"
        }
    )


@app.route("/party/<code>/preferences", methods=["POST"])
def party_update_preferences(code):
    code = str(code).strip().upper()
    data = request.get_json(silent=True) or {}
    member_name = str(data.get("member_name", "")).strip()
    genres = data.get("genres", [])
    if not member_name:
        return jsonify({"success": False, "error": "Member name is required."}), 400
    conn = get_db()
    conn.execute(
        "UPDATE party_members SET genres = ? WHERE party_code = ? AND member_name = ?",
        (json.dumps(genres), code, member_name)
    )
    conn.commit()
    conn.close()
    return jsonify({"success": True, "genres": genres})


@app.route("/party/<code>/recommend", methods=["POST", "GET"])
def party_recommend(code):
    code = str(code).strip().upper()
    conn = get_db()
    rows = conn.execute("SELECT member_name, genres FROM party_members WHERE party_code = ?", (code,)).fetchall()
    conn.close()
    genres_pool = []
    for r in rows:
        genres_pool.extend(parse_json(r["genres"], []))
    if not genres_pool:
        genres_pool = ["Action", "Adventure", "Sci-Fi"]
    recommendations = engine.recommend(selected_genres=genres_pool[:5], top_n=20, mode="balanced")
    enriched = enrich_recommendations(recommendations)
    return jsonify({"success": True, "party_code": code, "count": len(enriched), "recommendations": enriched})


@app.route("/feedback", methods=["POST"])
def feedback():
    user = get_current_user()
    if not user:
        return jsonify({
            "success": False,
            "error": "Please login first."
        }), 401

    data = request.get_json(silent=True) or {}
    movie_id = str(data.get("movie_id", "")).strip()
    movie_title = str(data.get("movie_title", "")).strip()
    poster = str(data.get("poster", "")).strip()
    tmdb_rating = data.get("tmdb_rating", None)
    overview = str(data.get("overview", "")).strip()
    feedback_value = str(data.get("feedback", "")).strip().lower()

    if not movie_id:
        return jsonify({
            "success": False,
            "error": "Movie ID is required."
        }), 400

    if feedback_value not in ["like", "dislike"]:
        return jsonify({
            "success": False,
            "error": "Feedback must be like or dislike."
        }), 400

    conn = get_db()
    conn.execute(
        """
        INSERT INTO movie_feedback
        (user_id, movie_id, movie_title, poster, tmdb_rating, overview, feedback)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, movie_id)
        DO UPDATE SET
            movie_title = excluded.movie_title,
            feedback = excluded.feedback,
            poster = excluded.poster,
            tmdb_rating = excluded.tmdb_rating,
            overview = excluded.overview,
            created_at = CURRENT_TIMESTAMP
        """,
        (
            user["id"],
            movie_id,
            movie_title,
            poster,
            str(tmdb_rating) if tmdb_rating is not None else "",
            overview,
            feedback_value
        )
    )
    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "movie_id": movie_id,
        "feedback": feedback_value
    })


@app.route("/feedback", methods=["GET"])
def get_feedback():
    user = get_current_user()
    if not user:
        return jsonify({
            "logged_in": False,
            "feedback": []
        })

    conn = get_db()
    rows = conn.execute(
        """
        SELECT
            movie_id,
            movie_title,
            poster,
            tmdb_rating,
            overview,
            feedback,
            created_at
        FROM movie_feedback
        WHERE user_id = ?
        ORDER BY created_at DESC
        """,
        (user["id"],)
    ).fetchall()
    conn.close()

    return jsonify({
        "logged_in": True,
        "feedback": [dict(row) for row in rows]
    })


@app.route("/recommend", methods=["GET", "POST"])
def recommend():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        selected_genres = data.get("genres", [])
        try:
            top_n = int(data.get("top_n", 20))
        except (TypeError, ValueError):
            top_n = 20

        mode = data.get("mode", "familiar")
        discover_genre = data.get("discover_genre")
        ott_provider = data.get("ott_provider") or data.get("provider")
        vibe = data.get("vibe")

    else:
        genres_param = request.args.get("genres", "")
        selected_genres = [
            g.strip()
            for g in genres_param.split(",")
            if g.strip()
        ]
        try:
            top_n = int(request.args.get("top_n", 20))
        except (TypeError, ValueError):
            top_n = 20

        mode = request.args.get("mode", "familiar")
        discover_genre = request.args.get("discover_genre")
        ott_provider = request.args.get("ott_provider") or request.args.get("provider")
        vibe = request.args.get("vibe")

    top_n = max(1, min(top_n, 100))

    allowed_modes = ["individual", "familiar", "discover", "group"]
    if mode not in allowed_modes:
        mode = "familiar"

    if vibe:
        mode = "discover"
        recommendations, matched_genres = engine.recommend_by_vibe(vibe, top_n=top_n)
        if not selected_genres:
            selected_genres = matched_genres

    else:
        if not selected_genres and discover_genre:
            selected_genres = [discover_genre]

        if not selected_genres:
            user = get_current_user()
            if user:
                conn = get_db()
                pref_row = conn.execute(
                    "SELECT genres FROM user_preferences WHERE user_id = ?",
                    (user["id"],)
                ).fetchone()
                conn.close()
                if pref_row and pref_row["genres"]:
                    try:
                        saved_genres = json.loads(pref_row["genres"])
                        if isinstance(saved_genres, list) and saved_genres:
                            selected_genres = saved_genres
                    except Exception:
                        pass

        if not selected_genres:
            return jsonify({
                "error": "Please provide at least one genre via 'genres'."
            }), 400

        try:
            recommendations = engine.recommend(
                selected_genres,
                top_n=top_n,
                mode=mode,
                discover_genre=discover_genre
            )

            # Personalize ONLY Familiar recommendations
            if mode == "familiar":
                user = get_current_user()
                if user:
                    recommendations = personalize_familiar_recommendations(
                        recommendations,
                        user["id"]
                    )

        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            print("RECOMMENDATION ERROR:", e)
            return jsonify({"error": "Unable to generate recommendations."}), 500

    try:
        recommendations = enrich_recommendations(recommendations)
    except Exception as e:
        print("TMDB ENRICHMENT ERROR:", e)
        recommendations = [dict(movie) for movie in recommendations]

    # Optional backend OTT provider filter
    if ott_provider and ott_provider.strip().lower() not in ("all", "all platforms"):
        recommendations = filter_movies_by_ott(recommendations, ott_provider)

    return jsonify({
        "success": True,
        "selected_genres": selected_genres,
        "mode": mode,
        "ott_provider": ott_provider or "all",
        "count": len(recommendations),
        "recommendations": recommendations
    })


@app.route("/vibe-search", methods=["GET", "POST"])
def vibe_search():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        vibe = data.get("vibe") or data.get("q") or ""
        try:
            top_n = int(data.get("top_n", 20))
        except (TypeError, ValueError):
            top_n = 20
        ott_provider = data.get("ott_provider") or data.get("provider")
    else:
        vibe = request.args.get("vibe") or request.args.get("q") or ""
        try:
            top_n = int(request.args.get("top_n", 20))
        except (TypeError, ValueError):
            top_n = 20
        ott_provider = request.args.get("ott_provider") or request.args.get("provider")

    top_n = max(1, min(top_n, 100))

    try:
        recommendations, matched_genres = engine.recommend_by_vibe(vibe, top_n=top_n)
        recommendations = enrich_recommendations(recommendations)

        if ott_provider and ott_provider.strip().lower() not in ("all", "all platforms"):
            recommendations = filter_movies_by_ott(recommendations, ott_provider)

        return jsonify({
            "success": True,
            "vibe": vibe,
            "mode": "discover",
            "inferred_genres": matched_genres,
            "ott_provider": ott_provider or "all",
            "count": len(recommendations),
            "recommendations": recommendations
        })
    except Exception as e:
        print("VIBE SEARCH ERROR:", e)
        return jsonify({
            "success": False,
            "error": "Failed to process vibe search."
        }), 500


def search_tmdb_movies(query, limit=20):
    """Query TMDB live movie search ranked by query relevance with exact title priority."""
    if not TMDB_API_TOKEN or not query:
        return []
    cleaned_query = clean_title_for_tmdb(query) or query.strip()
    encoded_query = urllib.parse.quote(cleaned_query)
    url = f"{TMDB_BASE_URL}/search/movie?query={encoded_query}&include_adult=false&language=en-US"
    data = safe_tmdb_get(url)
    if not data or "results" not in data:
        return []

    q_lower = query.strip().lower()
    q_clean = clean_title_for_tmdb(query).lower()
    q_words = set(re.findall(r"\w+", q_lower))

    scored_movies = []
    for m in data.get("results", []):
        if m.get("media_type") and m.get("media_type") != "movie":
            continue
        tmdb_id = m.get("id")
        if not tmdb_id:
            continue
        title = (m.get("title") or m.get("original_title") or "").strip()
        if not title:
            continue

        t_lower = title.lower()
        t_clean = clean_title_for_tmdb(title).lower()

        # Strict relevance ranking:
        # Exact title matches get highest priority (1000)
        # Normalized exact matches follow (900)
        # Prefix matches (800)
        # Substring / phrase matches (700)
        # Full word coverage (500)
        score = 0.0
        if t_lower == q_lower:
            score = 1000.0
        elif t_clean == q_clean and q_clean:
            score = 900.0
        elif t_lower.startswith(q_lower):
            score = 800.0 - (len(t_lower) - len(q_lower)) * 0.5
        elif q_lower in t_lower:
            score = 700.0 - (len(t_lower) - len(q_lower)) * 0.5
        elif q_words and q_words.issubset(set(re.findall(r"\w+", t_lower))):
            score = 500.0
        else:
            overlap = len(q_words.intersection(set(re.findall(r"\w+", t_lower))))
            score = 100.0 * overlap

        # Modern / popular vote score bonus as tie-breaker for identical title matches
        pop = float(m.get("popularity", 0.0) or 0.0)
        votes = float(m.get("vote_count", 0) or 0)
        score += min(pop * 0.1, 50.0) + min(votes * 0.01, 20.0)

        poster_path = m.get("poster_path")
        poster = f"{TMDB_IMAGE_BASE_URL}{poster_path}" if poster_path else None
        rd = m.get("release_date") or ""
        year = rd[:4] if len(rd) >= 4 and rd[:4].isdigit() else ""
        vote_avg = m.get("vote_average", 0)

        cached_meta = POSTER_CACHE.get(f"tmdb:{tmdb_id}") or {}
        watch_url = None
        streaming_provs = cached_meta.get("streaming_providers", [])
        if cached_meta:
            watch_url, _ = resolve_watch_url_for_provider(cached_meta)

        # Upsert newly discovered movie into persistent SQLite catalogue
        try:
            db_conn = get_db()
            db_service = MovieSyncService(db_path=app.config.get("DATABASE_FILE") or DATABASE_FILE)
            db_service.upsert_movie(db_conn, m)
            db_conn.commit()
            db_conn.close()
        except Exception:
            pass

        scored_movies.append({
            "movieId": None,
            "movie_id": f"tmdb:{tmdb_id}",
            "tmdb_id": tmdb_id,
            "source": "tmdb",
            "title": title,
            "original_title": m.get("original_title") or title,
            "release_year": year,
            "release_date": rd,
            "genres": "Movie",
            "tmdb_rating": round(float(vote_avg), 1) if vote_avg else "N/A",
            "rating": round(float(vote_avg) / 2.0, 1) if vote_avg else None,
            "overview": m.get("overview") or cached_meta.get("overview", "Overview unavailable."),
            "poster": poster or cached_meta.get("poster"),
            "poster_url": poster or cached_meta.get("poster"),
            "tmdb_url": f"https://www.themoviedb.org/movie/{tmdb_id}",
            "streaming_providers": streaming_provs,
            "watchmode_sources": cached_meta.get("watchmode_sources", []),
            "watch_now_url": watch_url,
            "match_score": 1.0,
            "relevance_score": score,
            "explanation": f"TMDB Rating: {vote_avg}/10"
        })

    scored_movies.sort(key=lambda x: -x["relevance_score"])
    return scored_movies[:limit]


@app.route("/search", methods=["GET"])
def search_movies():
    query = request.args.get("q") or request.args.get("query") or ""
    try:
        limit = int(request.args.get("limit", 20))
    except (TypeError, ValueError):
        limit = 20

    limit = max(1, min(limit, 50))
    ott_provider = request.args.get("ott_provider") or request.args.get("provider")

    if not query.strip():
        return jsonify({
            "success": True,
            "query": query,
            "count": 0,
            "movies": [],
            "results": []
        })

    try:
        results = []
        seen_tmdb_ids = set()
        seen_titles = set()
        q_lower = query.strip().lower()
        q_clean = clean_title_for_tmdb(query).lower()
        q_words = set(re.findall(r"\w+", q_lower))

        # Layer 1: Search persistent SQLite movie catalogue
        conn = get_db()
        local_db_rows = conn.execute("""
            SELECT tmdb_id, movie_lens_id, title, original_title, overview, release_date,
                   original_language, genres_json, poster_path, backdrop_path, tmdb_rating,
                   vote_count, popularity, runtime
            FROM movies
            WHERE is_active = 1 AND (
                LOWER(title) LIKE ? OR
                LOWER(original_title) LIKE ?
            )
            LIMIT 60
        """, (f"%{q_lower}%", f"%{q_lower}%")).fetchall()
        conn.close()

        for row in local_db_rows:
            r_tid = row["tmdb_id"]
            title = row["title"]
            t_lower = title.strip().lower()
            t_clean = clean_title_for_tmdb(title).lower()

            score = 0.0
            if t_lower == q_lower:
                score = 1000.0
            elif t_clean == q_clean and q_clean:
                score = 900.0
            elif t_lower.startswith(q_lower):
                score = 800.0 - (len(t_lower) - len(q_lower)) * 0.5
            elif q_lower in t_lower:
                score = 700.0 - (len(t_lower) - len(q_lower)) * 0.5
            elif q_words and q_words.issubset(set(re.findall(r"\w+", t_lower))):
                score = 500.0
            else:
                overlap = len(q_words.intersection(set(re.findall(r"\w+", t_lower))))
                score = 100.0 * overlap

            pop = float(row["popularity"] or 0.0)
            votes = float(row["vote_count"] or 0)
            score += min(pop * 0.1, 50.0) + min(votes * 0.01, 20.0)

            rd = row["release_date"] or ""
            r_val = row["tmdb_rating"]
            mid = str(row["movie_lens_id"]) if row["movie_lens_id"] is not None else f"tmdb:{r_tid}"
            cached_meta = POSTER_CACHE.get(mid) or POSTER_CACHE.get(f"tmdb:{r_tid}") or {}
            watch_url, _ = resolve_watch_url_for_provider(cached_meta) if cached_meta else (None, None)

            genres_list = parse_json(row["genres_json"])
            genres_display = ", ".join(genres_list) if genres_list else "Movie"

            results.append({
                "movieId": row["movie_lens_id"],
                "movie_id": mid,
                "tmdb_id": r_tid,
                "source": "sqlite" if row["movie_lens_id"] is None else "movielens",
                "title": title,
                "original_title": row["original_title"] or title,
                "release_year": rd[:4] if len(rd) >= 4 and rd[:4].isdigit() else "",
                "release_date": rd,
                "genres": genres_display,
                "tmdb_rating": round(float(r_val), 1) if r_val is not None else "N/A",
                "rating": round(float(r_val) / 2.0, 1) if r_val is not None else None,
                "overview": row["overview"] or "Overview unavailable.",
                "poster": row["poster_path"],
                "poster_url": row["poster_path"],
                "tmdb_url": f"https://www.themoviedb.org/movie/{r_tid}",
                "streaming_providers": cached_meta.get("streaming_providers", []),
                "watchmode_sources": cached_meta.get("watchmode_sources", []),
                "watch_now_url": watch_url,
                "match_score": 1.0,
                "relevance_score": score,
                "explanation": f"TMDB Rating: {r_val}/10" if r_val is not None else "Catalogue match"
            })
            seen_tmdb_ids.add(r_tid)
            seen_titles.add(t_lower)

        # Layer 2: TMDB live movie search
        if TMDB_API_TOKEN:
            try:
                tmdb_results = search_tmdb_movies(query, limit=limit)
                for tr in tmdb_results:
                    t_id = tr.get("tmdb_id")
                    t_norm = tr.get("title", "").strip().lower()
                    if t_id and t_id in seen_tmdb_ids:
                        continue
                    if t_norm and t_norm in seen_titles:
                        continue
                    if t_id:
                        seen_tmdb_ids.add(t_id)
                    if t_norm:
                        seen_titles.add(t_norm)

                    # Persist safely in cache preserving canonical title and real TMDB ID
                    POSTER_CACHE[tr["movie_id"]] = {
                        "title": tr["title"],
                        "original_title": tr.get("original_title") or tr["title"],
                        "tmdb_id": tr["tmdb_id"],
                        "poster": tr["poster"],
                        "overview": tr["overview"],
                        "tmdb_rating": tr["tmdb_rating"],
                        "release_date": tr.get("release_date", ""),
                        "tmdb_url": tr.get("tmdb_url"),
                        "streaming_providers": tr.get("streaming_providers", []),
                        "watchmode_sources": tr.get("watchmode_sources", [])
                    }
                    results.append(tr)
            except Exception as e:
                print("TMDB SEARCH ERROR:", e)

        # Layer 3: Supplement with local MovieLens results if needed
        if len(results) < limit:
            remaining = limit - len(results)
            local_movies = engine.search_movies(query, limit=remaining * 2)
            enriched_local = enrich_recommendations(local_movies)
            for m in enriched_local:
                m_tid = m.get("tmdb_id")
                m_title = (m.get("title") or "").strip().lower()
                clean_m = clean_title_for_tmdb(m_title).lower()
                if m_tid and m_tid in seen_tmdb_ids:
                    continue
                if m_title and (m_title in seen_titles or clean_m in seen_titles):
                    continue
                if m_tid:
                    seen_tmdb_ids.add(m_tid)
                if m_title:
                    seen_titles.add(m_title)
                m["source"] = "movielens"
                results.append(m)
                if len(results) >= limit:
                    break

        # Sort all merged results by relevance score descending
        results.sort(key=lambda x: -x.get("relevance_score", 0.0))
        results = results[:limit]

        if ott_provider and ott_provider.strip().lower() not in ("all", "all platforms"):
            results = filter_movies_by_ott(results, ott_provider)

        return jsonify({
            "success": True,
            "query": query,
            "count": len(results),
            "movies": results,
            "results": results
        })
    except Exception as e:
        print("MOVIE SEARCH ERROR:", e)
        return jsonify({
            "success": False,
            "error": "Could not search movies."
        }), 500

        if ott_provider and ott_provider.strip().lower() not in ("all", "all platforms"):
            results = filter_movies_by_ott(results, ott_provider)

        return jsonify({
            "success": True,
            "query": query,
            "count": len(results),
            "movies": results,
            "results": results
        })
    except Exception as e:
        print("MOVIE SEARCH ERROR:", e)
        return jsonify({
            "success": False,
            "error": "Could not search movies."
        }), 500


@app.route("/movie-details/<movie_id>", methods=["GET"])
def movie_details(movie_id):
    try:
        movie_id_str = str(movie_id).strip()
        movie = None
        if movie_id_str.startswith("tmdb:"):
            tmdb_id = movie_id_str.split(":", 1)[1]
            meta = get_tmdb_metadata(tmdb_id) or POSTER_CACHE.get(movie_id_str) or {}
            if meta:
                watch_url, _ = resolve_watch_url_for_provider(meta)
                rd = meta.get("release_date") or ""
                title = resolve_canonical_movie_title(movie_id_str, meta, tmdb_id) or meta.get("title") or "Movie"
                movie = {
                    "movie_id": movie_id_str,
                    "tmdb_id": int(tmdb_id) if tmdb_id.isdigit() else tmdb_id,
                    "source": "tmdb",
                    "title": title,
                    "release_year": rd[:4] if len(rd) >= 4 and rd[:4].isdigit() else "N/A",
                    "genres": "Movie",
                    "tmdb_rating": meta.get("tmdb_rating", "N/A"),
                    "overview": meta.get("overview", "Overview unavailable."),
                    "poster": meta.get("poster"),
                    "poster_url": meta.get("poster"),
                    "tmdb_url": meta.get("tmdb_url") or f"https://www.themoviedb.org/movie/{tmdb_id}",
                    "streaming_providers": meta.get("streaming_providers", []),
                    "watch_now_url": watch_url
                }
        else:
            movie = engine.get_movie_by_id(movie_id_str)
            if movie:
                enriched = enrich_recommendations([movie])
                movie = enriched[0] if enriched else movie
            elif movie_id_str in POSTER_CACHE:
                cached = POSTER_CACHE[movie_id_str]
                watch_url, _ = resolve_watch_url_for_provider(cached)
                title = resolve_canonical_movie_title(movie_id_str, cached) or cached.get("title") or "Movie"
                rd = cached.get("release_date") or ""
                movie = {
                    **cached,
                    "movie_id": movie_id_str,
                    "title": title,
                    "release_year": rd[:4] if len(rd) >= 4 and rd[:4].isdigit() else (cached.get("release_year") or "N/A"),
                    "watch_now_url": watch_url
                }

        if not movie:
            # Fallback to persistent SQLite movies table
            conn = get_db()
            row = None
            if movie_id_str.startswith("tmdb:"):
                tid = movie_id_str.split(":", 1)[1]
                if tid.isdigit():
                    row = conn.execute("SELECT * FROM movies WHERE tmdb_id = ?", (int(tid),)).fetchone()
            elif movie_id_str.isdigit():
                row = conn.execute("SELECT * FROM movies WHERE movie_lens_id = ? OR tmdb_id = ?", (int(movie_id_str), int(movie_id_str))).fetchone()
            conn.close()

            if row:
                m_row = dict(row)
                rd = m_row.get("release_date") or ""
                t_id = m_row["tmdb_id"]
                watch_url, _ = resolve_watch_url_for_provider({"tmdb_id": t_id, "streaming_providers": []})
                genres_arr = parse_json(m_row.get("genres_json"))
                movie = {
                    "movie_id": f"tmdb:{t_id}" if m_row.get("movie_lens_id") is None else str(m_row["movie_lens_id"]),
                    "tmdb_id": t_id,
                    "source": "tmdb" if m_row.get("movie_lens_id") is None else "movielens",
                    "title": m_row["title"],
                    "original_title": m_row.get("original_title") or m_row["title"],
                    "release_year": rd[:4] if len(rd) >= 4 and rd[:4].isdigit() else "N/A",
                    "genres": ", ".join(genres_arr) if genres_arr else "Movie",
                    "tmdb_rating": round(float(m_row["tmdb_rating"]), 1) if m_row.get("tmdb_rating") is not None else "N/A",
                    "overview": m_row.get("overview") or "Overview unavailable.",
                    "poster": m_row.get("poster_path"),
                    "poster_url": m_row.get("poster_path"),
                    "tmdb_url": f"https://www.themoviedb.org/movie/{t_id}",
                    "streaming_providers": [],
                    "watch_now_url": watch_url
                }

        if not movie:
            return jsonify({
                "success": False,
                "error": "Movie not found."
            }), 404

        # Attach verified streaming availability and attribution
        t_id_detail = movie.get("tmdb_id")
        if t_id_detail:
            try:
                service = get_streaming_service()
                c_provs = service.get_cached_providers(int(t_id_detail), region="IN")
                if c_provs:
                    movie["streaming_providers"] = c_provs
                c_check = service.get_title_check(int(t_id_detail), region="IN")
                movie["streaming_status"] = c_check.get("overall_status") if c_check else "UNKNOWN"
            except Exception:
                pass

        movie["attribution"] = "Streaming data powered by Watchmode.com and JustWatch via TMDB."
        movie["success"] = True
        return jsonify(movie)

    except Exception as e:
        print("MOVIE DETAILS ERROR:", e)
        return jsonify({
            "success": False,
            "error": "Could not load movie details."
        }), 500


@app.route("/api/sync/status", methods=["GET"])
def api_sync_status():
    """Retrieve movie catalogue statistics and recent synchronisation logs."""
    try:
        conn = get_db()
        total_movies = conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0]
        tmdb_only = conn.execute("SELECT COUNT(*) FROM movies WHERE movie_lens_id IS NULL").fetchone()[0]
        with_posters = conn.execute("SELECT COUNT(*) FROM movies WHERE poster_path IS NOT NULL AND poster_path != ''").fetchone()[0]
        recent_syncs = conn.execute("""
            SELECT id, sync_type, started_at, completed_at, status,
                   records_discovered, records_inserted, records_updated, errors, checkpoint
            FROM sync_logs ORDER BY id DESC LIMIT 5
        """).fetchall()
        conn.close()

        db_path = app.config.get("DATABASE_FILE") or os.getenv("DATABASE_FILE") or DATABASE_FILE
        service = MovieSyncService(db_path=db_path)
        last_sync = service.get_last_successful_sync()

        return jsonify({
            "success": True,
            "catalogue": {
                "total_movies": total_movies,
                "tmdb_only_movies": tmdb_only,
                "movies_with_posters": with_posters
            },
            "last_successful_sync": last_sync,
            "recent_sync_logs": [dict(r) for r in recent_syncs]
        })
    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@app.route("/api/sync/trigger", methods=["POST"])
def api_sync_trigger():
    """Trigger manual movie synchronization (protected by session or secret key)."""
    user = get_current_user()
    auth_header = request.headers.get("X-Sync-Key")
    configured_key = app.secret_key

    # Only authenticated users or matching sync key can trigger
    if not user and (not auth_header or auth_header != configured_key):
        return jsonify({"success": False, "error": "Unauthorized."}), 403

    mode = request.args.get("mode", "quick")
    db_path = app.config.get("DATABASE_FILE") or os.getenv("DATABASE_FILE") or DATABASE_FILE
    service = MovieSyncService(db_path=db_path)
    res = service.sync(mode=mode)
    return jsonify({"success": True, "result": res})


@app.route("/streaming/<tmdb_id>", methods=["GET"])
def streaming_sources(tmdb_id):
    try:
        tmdb_id_int = int(tmdb_id)
    except (ValueError, TypeError):
        return jsonify({
            "success": False,
            "error": "Invalid TMDB movie ID.",
            "providers": []
        }), 400

    service = get_streaming_service()
    avail = service.get_streaming_availability(tmdb_id_int, region="IN")
    providers = avail.get("providers", [])

    return jsonify({
        "success": True,
        "tmdb_id": tmdb_id_int,
        "country": "IN",
        "overall_status": avail.get("overall_status", "UNKNOWN"),
        "providers": providers,
        "attribution": "Streaming data powered by Watchmode.com and JustWatch via TMDB."
    })


@app.route("/api/streaming/status/<movie_id>", methods=["GET"])
def api_streaming_status(movie_id):
    """
    Returns verified streaming availability status, active providers,
    source provenance, and attribution for a movie in India ('IN').
    Accepts 'tmdb:<id>', raw integer TMDB ID, or MovieLens ID.
    """
    tmdb_id = None
    m_str = str(movie_id).strip()
    if m_str.startswith("tmdb:"):
        try:
            tmdb_id = int(m_str.split(":", 1)[1])
        except (ValueError, TypeError):
            tmdb_id = None
    else:
        try:
            raw_int = int(m_str)
            # 1. Check MovieRecommender links mapping
            if engine and hasattr(engine, "movies_df") and not engine.movies_df.empty:
                matches = engine.movies_df[engine.movies_df["movieId"] == raw_int]
                if not matches.empty:
                    val = matches.iloc[0].get("tmdbId")
                    if val is not None and not pd.isna(val):
                        tmdb_id = int(val)

            # 2. Check SQLite movies table
            if tmdb_id is None:
                conn = get_db()
                row = conn.execute(
                    "SELECT tmdb_id FROM movies WHERE movie_lens_id = ? OR tmdb_id = ?",
                    (raw_int, raw_int)
                ).fetchone()
                conn.close()
                if row:
                    tmdb_id = int(row["tmdb_id"])
                else:
                    tmdb_id = raw_int
        except (ValueError, TypeError):
            tmdb_id = None

    if tmdb_id is None:
        return jsonify({
            "success": False,
            "error": "Could not resolve a canonical TMDB ID for the requested movie."
        }), 400

    service = get_streaming_service()
    force_refresh = request.args.get("refresh", "").lower() in ("true", "1")
    res = service.get_streaming_availability(tmdb_id, region="IN", force_refresh=force_refresh)
    return jsonify(res)


@app.route("/watch-started", methods=["POST"])
def watch_started():
    user = get_current_user()
    if not user:
        return jsonify({
            "success": False,
            "error": "Please login first."
        }), 401

    data = request.get_json(silent=True) or {}
    movie_id = str(data.get("movie_id", "")).strip()
    movie_title = str(data.get("movie_title", "")).strip()

    if not movie_id:
        return jsonify({
            "success": False,
            "error": "Movie ID is required."
        }), 400

    conn = get_db()
    conn.execute(
        """
        INSERT INTO pending_watch
        (user_id, movie_id, movie_title, tmdb_id, poster, tmdb_rating, overview)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id)
        DO UPDATE SET
            movie_id = excluded.movie_id,
            movie_title = excluded.movie_title,
            tmdb_id = excluded.tmdb_id,
            poster = excluded.poster,
            tmdb_rating = excluded.tmdb_rating,
            overview = excluded.overview,
            started_at = CURRENT_TIMESTAMP
        """,
        (
            user["id"],
            movie_id,
            movie_title,
            str(data.get("tmdb_id", "")),
            str(data.get("poster", "")),
            str(data.get("tmdb_rating", "")),
            str(data.get("overview", ""))
        )
    )
    conn.commit()
    conn.close()

    return jsonify({
        "success": True
    })


@app.route("/pending-watch", methods=["GET"])
def get_pending_watch():
    user = get_current_user()
    if not user:
        return jsonify({
            "logged_in": False,
            "pending": None
        })

    conn = get_db()
    row = conn.execute(
        """
        SELECT
            movie_id,
            movie_title,
            tmdb_id,
            poster,
            tmdb_rating,
            overview,
            started_at
        FROM pending_watch
        WHERE user_id = ?
        """,
        (user["id"],)
    ).fetchone()
    conn.close()

    return jsonify({
        "logged_in": True,
        "pending": dict(row) if row else None
    })


@app.route("/pending-watch/dismiss", methods=["POST"])
def dismiss_pending_watch():
    user = get_current_user()
    if not user:
        return jsonify({
            "success": False,
            "error": "Please login first."
        }), 401

    conn = get_db()
    conn.execute(
        "DELETE FROM pending_watch WHERE user_id = ?",
        (user["id"],)
    )
    conn.commit()
    conn.close()

    return jsonify({
        "success": True
    })


@app.route("/watchlist", methods=["GET", "POST", "DELETE"])
def watchlist():
    user = get_current_user()
    if not user:
        return jsonify({
            "success": False,
            "error": "Please login first."
        }), 401

    conn = get_db()

    if request.method == "GET":
        rows = conn.execute(
            """
            SELECT
                movie_id,
                movie_title,
                tmdb_id,
                poster,
                tmdb_rating,
                overview,
                added_at
            FROM watchlist
            WHERE user_id = ?
            ORDER BY added_at DESC
            """,
            (user["id"],)
        ).fetchall()
        conn.close()

        return jsonify({
            "success": True,
            "watchlist": [dict(row) for row in rows]
        })

    data = request.get_json(silent=True) or {}
    movie_id = str(data.get("movie_id") or request.args.get("movie_id") or "").strip()

    if not movie_id:
        conn.close()
        return jsonify({
            "success": False,
            "error": "Movie ID is required."
        }), 400

    if request.method == "DELETE":
        conn.execute(
            "DELETE FROM watchlist WHERE user_id = ? AND movie_id = ?",
            (user["id"], movie_id)
        )
        conn.commit()
        conn.close()

        return jsonify({
            "success": True,
            "movie_id": movie_id
        })

    conn.execute(
        """
        INSERT INTO watchlist
        (user_id, movie_id, movie_title, tmdb_id, poster, tmdb_rating, overview)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, movie_id)
        DO UPDATE SET
            movie_title = excluded.movie_title,
            tmdb_id = excluded.tmdb_id,
            poster = excluded.poster,
            tmdb_rating = excluded.tmdb_rating,
            overview = excluded.overview
        """,
        (
            user["id"],
            movie_id,
            str(data.get("movie_title", "")),
            str(data.get("tmdb_id", "")),
            str(data.get("poster", "")),
            str(data.get("tmdb_rating", "")),
            str(data.get("overview", ""))
        )
    )

    conn.execute(
        "DELETE FROM pending_watch WHERE user_id = ? AND movie_id = ?",
        (user["id"], movie_id)
    )

    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "movie_id": movie_id
    })


if __name__ == "__main__":
    debug_mode = os.environ.get("FLASK_DEBUG", "True").lower() in ("1", "true", "yes")
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", 5000))
    app.run(
        debug=debug_mode,
        host=host,
        port=port
    )
