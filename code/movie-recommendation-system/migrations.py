"""
Database migrations for Preference-Driven Movie Recommendation System.
Safe, incremental, idempotent migrations that preserve all existing user data.
"""

import os
import sys
import json
import sqlite3
import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")


def get_default_db_path():
    env_db = os.getenv("DATABASE_FILE")
    if env_db:
        return env_db
    if os.getenv("VERCEL") or (os.path.exists("/tmp") and os.name != "nt"):
        return "/tmp/movie_users.db"
    return os.path.join(DATA_DIR, "movie_users.db")


def run_migrations(db_path=None):
    """
    Apply incremental, non-destructive migrations to SQLite database.
    Ensures 'movies' and 'sync_logs' tables exist with proper indexes
    and seeds initial catalogue from links.csv, movies.csv, and poster_cache.json
    without touching any user accounts, preferences, or party records.
    """
    if db_path is None:
        db_path = get_default_db_path()

    db_dir = os.path.dirname(db_path)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    try:
        # Enable WAL mode for better concurrency and foreign keys
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
        except Exception:
            pass

        # ---------------------------------------------------------
        # 1. CREATE MOVIES TABLE
        # ---------------------------------------------------------
        conn.execute("""
            CREATE TABLE IF NOT EXISTS movies (
                tmdb_id INTEGER PRIMARY KEY,
                movie_lens_id INTEGER,
                title TEXT NOT NULL,
                original_title TEXT,
                overview TEXT,
                release_date TEXT,
                original_language TEXT,
                genres_json TEXT,
                poster_path TEXT,
                backdrop_path TEXT,
                tmdb_rating REAL,
                vote_count INTEGER,
                popularity REAL,
                runtime INTEGER,
                metadata_updated_at TIMESTAMP,
                first_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                is_active INTEGER DEFAULT 1
            )
        """)

        # Indexes for fast lookup and search
        conn.execute("CREATE INDEX IF NOT EXISTS idx_movies_title ON movies(title)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_movies_release_date ON movies(release_date)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_movies_popularity ON movies(popularity)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_movies_movielens_id ON movies(movie_lens_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_movies_is_active ON movies(is_active)")

        # ---------------------------------------------------------
        # 2. CREATE SYNC_LOGS TABLE
        # ---------------------------------------------------------
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sync_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sync_type TEXT NOT NULL,
                started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                completed_at TIMESTAMP,
                status TEXT NOT NULL,
                records_discovered INTEGER DEFAULT 0,
                records_inserted INTEGER DEFAULT 0,
                records_updated INTEGER DEFAULT 0,
                errors TEXT,
                checkpoint TEXT
            )
        """)

        conn.execute("CREATE INDEX IF NOT EXISTS idx_sync_logs_started_at ON sync_logs(started_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sync_logs_status ON sync_logs(status)")

        # ---------------------------------------------------------
        # 3. SEED INITIAL MOVIES FROM DATASET & CACHE IF TABLE IS EMPTY
        # ---------------------------------------------------------
        cur = conn.cursor()
        count = cur.execute("SELECT COUNT(*) FROM movies").fetchone()[0]

        if count == 0:
            links_csv = os.path.join(DATA_DIR, "links.csv")
            movies_csv = os.path.join(DATA_DIR, "movies.csv")
            cache_json = os.path.join(DATA_DIR, "poster_cache.json")

            if os.path.exists(links_csv) and os.path.exists(movies_csv):
                cache = {}
                if os.path.exists(cache_json):
                    try:
                        with open(cache_json, "r", encoding="utf-8") as f:
                            cache = json.load(f)
                    except Exception as e:
                        print(f"[MIGRATION WARNING] Could not read poster_cache.json: {e}")

                try:
                    links_df = pd.read_csv(links_csv)
                    movies_df = pd.read_csv(movies_csv)
                    merged = movies_df.merge(links_df, on="movieId", how="inner")
                    merged = merged.dropna(subset=["tmdbId"])

                    records_to_insert = []
                    seen_tmdb = set()

                    for _, row in merged.iterrows():
                        try:
                            t_id = int(row["tmdbId"])
                            m_id = int(row["movieId"])
                        except (ValueError, TypeError):
                            continue

                        if t_id in seen_tmdb:
                            continue
                        seen_tmdb.add(t_id)

                        title = str(row["title"]).strip()
                        raw_genres = str(row["genres"]).strip()
                        genre_list = [
                            g.strip()
                            for g in raw_genres.split("|")
                            if g.strip() and g != "(no genres listed)"
                        ]

                        c_entry = cache.get(str(m_id)) or cache.get(f"tmdb:{t_id}") or {}

                        poster = c_entry.get("poster")
                        overview = c_entry.get("overview")
                        tmdb_rating = c_entry.get("tmdb_rating")
                        if tmdb_rating is not None:
                            try:
                                tmdb_rating = float(tmdb_rating)
                            except (ValueError, TypeError):
                                tmdb_rating = None

                        release_date = c_entry.get("release_date") or ""
                        runtime = c_entry.get("runtime")
                        if runtime is not None:
                            try:
                                runtime = int(runtime)
                            except (ValueError, TypeError):
                                runtime = None

                        c_title = c_entry.get("title")
                        if c_title and c_title.strip():
                            title = c_title.strip()
                        orig_title = c_entry.get("original_title") or title

                        records_to_insert.append((
                            t_id,
                            m_id,
                            title,
                            orig_title,
                            overview,
                            release_date,
                            "en",
                            json.dumps(genre_list),
                            poster,
                            None,
                            tmdb_rating,
                            0,
                            0.0,
                            runtime
                        ))

                    # Seed TMDB-only items from cache
                    for k, c_entry in cache.items():
                        if k.startswith("tmdb:") and isinstance(c_entry, dict):
                            try:
                                t_id = int(c_entry.get("tmdb_id") or k.split(":")[1])
                            except (ValueError, TypeError):
                                continue

                            if t_id in seen_tmdb:
                                continue
                            seen_tmdb.add(t_id)

                            title = c_entry.get("title") or c_entry.get("original_title") or "Unknown Title"
                            orig_title = c_entry.get("original_title") or title
                            overview = c_entry.get("overview")
                            poster = c_entry.get("poster")
                            tmdb_rating = c_entry.get("tmdb_rating")
                            if tmdb_rating is not None:
                                try:
                                    tmdb_rating = float(tmdb_rating)
                                except (ValueError, TypeError):
                                    tmdb_rating = None
                            release_date = c_entry.get("release_date") or ""
                            runtime = c_entry.get("runtime")
                            if runtime is not None:
                                try:
                                    runtime = int(runtime)
                                except (ValueError, TypeError):
                                    runtime = None

                            records_to_insert.append((
                                t_id,
                                None,
                                title,
                                orig_title,
                                overview,
                                release_date,
                                c_entry.get("original_language", "en"),
                                json.dumps(c_entry.get("genres", []) if isinstance(c_entry.get("genres"), list) else []),
                                poster,
                                None,
                                tmdb_rating,
                                0,
                                0.0,
                                runtime
                            ))

                    conn.executemany("""
                        INSERT OR IGNORE INTO movies (
                            tmdb_id, movie_lens_id, title, original_title, overview,
                            release_date, original_language, genres_json, poster_path,
                            backdrop_path, tmdb_rating, vote_count, popularity, runtime,
                            metadata_updated_at, first_seen_at, last_seen_at, is_active
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 1)
                    """, records_to_insert)

                    # Initial sync log entry
                    conn.execute("""
                        INSERT INTO sync_logs (
                            sync_type, completed_at, status, records_discovered,
                            records_inserted, records_updated, errors, checkpoint
                        ) VALUES (
                            'INITIAL_SEED', CURRENT_TIMESTAMP, 'SUCCESS', ?,
                            ?, 0, NULL, 'Seeded from local MovieLens links and poster cache'
                        )
                    """, (len(records_to_insert), len(records_to_insert)))

                    conn.commit()
                except Exception as e:
                    print(f"[MIGRATION ERROR] Could not seed movies table: {e}")

        # ---------------------------------------------------------
        # 3. STAGE 4: STREAMING AVAILABILITY TABLES
        # ---------------------------------------------------------
        migrate_stage4_streaming(db_path)

        # ---------------------------------------------------------
        # 4. STAGE 5: SHARED PLAYBACK & ROOM INTERACTION TABLES
        # ---------------------------------------------------------
        migrate_stage5_party_playback(db_path)

        conn.commit()
        return True
    finally:
        conn.close()


def migrate_stage4_streaming(db_path=None):
    """
    Stage 4 Migration: Create streaming_title_checks and streaming_availability tables.
    Supports source-specific check results, partial failures, independent retry/expiry tracking,
    and clean representation of unavailable movies without dummy provider rows.
    """
    if db_path is None:
        db_path = get_default_db_path()

    db_dir = os.path.dirname(db_path)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    conn = sqlite3.connect(db_path)
    try:
        # 1. Title-level check and freshness tracking table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS streaming_title_checks (
                tmdb_id INTEGER NOT NULL,
                region TEXT NOT NULL DEFAULT 'IN',
                overall_status TEXT NOT NULL,
                tmdb_status TEXT,
                tmdb_checked_at TIMESTAMP,
                tmdb_expires_at TIMESTAMP,
                tmdb_failure_count INTEGER DEFAULT 0,
                watchmode_status TEXT,
                watchmode_checked_at TIMESTAMP,
                watchmode_expires_at TIMESTAMP,
                watchmode_failure_count INTEGER DEFAULT 0,
                watchmode_credits_used INTEGER DEFAULT 0,
                disagreement INTEGER DEFAULT 0,
                last_checked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP NOT NULL,
                PRIMARY KEY(tmdb_id, region)
            )
        """)

        conn.execute("CREATE INDEX IF NOT EXISTS idx_title_checks_status_expires ON streaming_title_checks(overall_status, expires_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_title_checks_tmdb_expires ON streaming_title_checks(tmdb_expires_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_title_checks_wm_expires ON streaming_title_checks(watchmode_expires_at)")

        # 2. Verified streaming availability table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS streaming_availability (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tmdb_id INTEGER NOT NULL,
                region TEXT NOT NULL DEFAULT 'IN',
                canonical_provider_id TEXT NOT NULL,
                tmdb_provider_id INTEGER,
                watchmode_source_id INTEGER,
                provider_name TEXT NOT NULL,
                provider_logo TEXT,
                availability_type TEXT NOT NULL,
                web_url TEXT,
                price REAL,
                currency TEXT DEFAULT 'INR',
                quality TEXT,
                source TEXT NOT NULL,
                last_verified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(tmdb_id, region, canonical_provider_id, availability_type)
            )
        """)

        conn.execute("CREATE INDEX IF NOT EXISTS idx_streaming_tmdb_region ON streaming_availability(tmdb_id, region)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_streaming_provider_tier ON streaming_availability(canonical_provider_id, availability_type)")

        conn.commit()
        return True
    finally:
        conn.close()


def migrate_stage5_party_playback(db_path=None):
    """
    Stage 5 Migration: Create playback_sources, party_playback_state, and party_messages tables.
    Supports server-authoritative shared playback, real-time synchronisation,
    in-room chat, and ephemeral emoji reactions while preserving all existing party records.
    """
    if db_path is None:
        db_path = get_default_db_path()

    db_dir = os.path.dirname(db_path)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    conn = sqlite3.connect(db_path)
    try:
        # 1. Playback sources catalogue
        conn.execute("""
            CREATE TABLE IF NOT EXISTS playback_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tmdb_id INTEGER,
                provider TEXT NOT NULL,
                external_id TEXT NOT NULL,
                title TEXT NOT NULL,
                canonical_url TEXT NOT NULL,
                embed_url TEXT NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'trailer',
                license_info TEXT NOT NULL DEFAULT 'Permitted Embed',
                is_verified INTEGER DEFAULT 1,
                is_active INTEGER DEFAULT 1,
                last_verified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(provider, external_id)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_playback_sources_tmdb ON playback_sources(tmdb_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_playback_sources_provider ON playback_sources(provider)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_playback_sources_active ON playback_sources(is_active)")

        # 2. Server-authoritative playback state per room
        conn.execute("""
            CREATE TABLE IF NOT EXISTS party_playback_state (
                room_code TEXT PRIMARY KEY,
                playback_status TEXT NOT NULL DEFAULT 'PAUSED',
                current_position_seconds REAL NOT NULL DEFAULT 0.0,
                duration_seconds REAL NOT NULL DEFAULT 0.0,
                playback_rate REAL NOT NULL DEFAULT 1.0,
                media_source_id INTEGER,
                host_user_id INTEGER,
                state_version INTEGER NOT NULL DEFAULT 1,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                server_timestamp REAL,
                last_command TEXT DEFAULT 'INIT',
                last_command_by TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_party_playback_status ON party_playback_state(playback_status)")

        # 3. Persistent in-room chat messages
        conn.execute("""
            CREATE TABLE IF NOT EXISTS party_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                party_code TEXT NOT NULL,
                sender_name TEXT NOT NULL,
                sender_user_id INTEGER,
                message_text TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_party_messages_code_time ON party_messages(party_code, created_at)")

        # 4. Verified seed sources for testing and real playback
        verified_seeds = [
            (
                10331, "youtube", "6iOuvhE4eNk", "Night of the Living Dead (1968)",
                "https://www.youtube.com/watch?v=6iOuvhE4eNk",
                "https://www.youtube-nocookie.com/embed/6iOuvhE4eNk",
                "public_domain_film", "Public Domain - Full Feature Film", 1, 1
            ),
            (
                10331, "public_domain", "night_of_the_living_dead_512kb", "Night of the Living Dead (1968) - Archive.org",
                "https://archive.org/details/night_of_the_living_dead",
                "https://archive.org/download/night_of_the_living_dead/night_of_the_living_dead_512kb.mp4",
                "public_domain_film", "Public Domain - Direct HTML5 Stream", 1, 1
            ),
            (
                4808, "youtube", "tyFv5X_A30w", "Charade (1963)",
                "https://www.youtube.com/watch?v=tyFv5X_A30w",
                "https://www.youtube-nocookie.com/embed/tyFv5X_A30w",
                "public_domain_film", "Public Domain - Full Feature Film", 1, 1
            ),
            (
                27205, "youtube", "YoHD9XEInc0", "Inception (2010) - Official Trailer",
                "https://www.youtube.com/watch?v=YoHD9XEInc0",
                "https://www.youtube-nocookie.com/embed/YoHD9XEInc0",
                "trailer", "Official Studio Trailer Embed", 1, 1
            ),
            (
                155, "youtube", "EXeTwQWrcwY", "The Dark Knight (2008) - Official Trailer",
                "https://www.youtube.com/watch?v=EXeTwQWrcwY",
                "https://www.youtube-nocookie.com/embed/EXeTwQWrcwY",
                "trailer", "Official Studio Trailer Embed", 1, 1
            ),
            (
                862, "youtube", "v-PjgYDrg70", "Toy Story (1995) - Official Trailer",
                "https://www.youtube.com/watch?v=v-PjgYDrg70",
                "https://www.youtube-nocookie.com/embed/v-PjgYDrg70",
                "trailer", "Official Studio Trailer Embed", 1, 1
            )
        ]

        for s in verified_seeds:
            conn.execute("""
                INSERT OR IGNORE INTO playback_sources (
                    tmdb_id, provider, external_id, title, canonical_url,
                    embed_url, source_type, license_info, is_verified, is_active
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, s)

        conn.commit()
        return True
    finally:
        conn.close()


if __name__ == "__main__":
    db_file = sys.argv[1] if len(sys.argv) > 1 else None
    print(f"Running safe migrations on database: {db_file or get_default_db_path()}")
    run_migrations(db_file)
    print("Migration completed successfully.")
