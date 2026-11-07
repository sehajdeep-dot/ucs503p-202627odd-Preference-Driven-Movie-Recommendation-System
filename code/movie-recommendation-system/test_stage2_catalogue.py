"""
Targeted Test Suite for Stage 2: Dynamic Movie Catalogue and Automatic Synchronisation
All tests execute against an isolated temporary SQLite database to protect real user data.
"""

import os
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch, MagicMock

# 1. ISOLATE DATABASE COMPLETELY
TEST_DB_FILE = tempfile.NamedTemporaryFile(suffix="_stage2_test.db", delete=False).name
os.environ["DATABASE_FILE"] = TEST_DB_FILE

import app
from migrations import run_migrations
from movie_sync import MovieSyncService, TMDBClient, start_daily_scheduler

app.app.config["TESTING"] = True
app.app.config["DATABASE_FILE"] = TEST_DB_FILE
app.DATABASE_FILE = TEST_DB_FILE
app.init_database()


class TestStage2Catalogue(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.db_path = TEST_DB_FILE
        app.DATABASE_FILE = cls.db_path
        app.app.config["DATABASE_FILE"] = cls.db_path
        os.environ["DATABASE_FILE"] = cls.db_path
        cls.client = app.app.test_client()

    def setUp(self):
        app.DATABASE_FILE = self.db_path
        app.app.config["DATABASE_FILE"] = self.db_path
        os.environ["DATABASE_FILE"] = self.db_path

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(TEST_DB_FILE):
            try:
                os.remove(TEST_DB_FILE)
            except Exception:
                pass

    # =========================================================
    # 1. SCHEMA & MIGRATION TESTS
    # =========================================================

    def test_01_movies_table_and_indexes_exist(self):
        """Verify movies and sync_logs tables exist with all required columns and indexes."""
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()

        # Check movies columns
        cols = [c[1] for c in cur.execute('PRAGMA table_info("movies");').fetchall()]
        required_cols = [
            "tmdb_id", "movie_lens_id", "title", "original_title", "overview",
            "release_date", "original_language", "genres_json", "poster_path",
            "backdrop_path", "tmdb_rating", "vote_count", "popularity", "runtime",
            "metadata_updated_at", "first_seen_at", "last_seen_at", "is_active"
        ]
        for col in required_cols:
            self.assertIn(col, cols, f"Missing required column '{col}' in movies table")

        # Check sync_logs columns
        sync_cols = [c[1] for c in cur.execute('PRAGMA table_info("sync_logs");').fetchall()]
        required_sync_cols = [
            "id", "sync_type", "started_at", "completed_at", "status",
            "records_discovered", "records_inserted", "records_updated", "errors", "checkpoint"
        ]
        for col in required_sync_cols:
            self.assertIn(col, sync_cols, f"Missing required column '{col}' in sync_logs table")

        # Check indexes on movies
        idx_rows = cur.execute('PRAGMA index_list("movies");').fetchall()
        idx_names = [i[1] for i in idx_rows]
        self.assertIn("idx_movies_title", idx_names)
        self.assertIn("idx_movies_release_date", idx_names)
        self.assertIn("idx_movies_popularity", idx_names)
        self.assertIn("idx_movies_movielens_id", idx_names)

        conn.close()

    def test_02_migration_is_idempotent(self):
        """Verify run_migrations can be executed repeatedly without errors or data duplication."""
        conn = sqlite3.connect(self.db_path)
        before_count = conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0]
        conn.close()

        # Run migration again
        run_migrations(self.db_path)

        conn = sqlite3.connect(self.db_path)
        after_count = conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0]
        conn.close()

        self.assertEqual(before_count, after_count, "Repeated migration must not duplicate movie rows")

    # =========================================================
    # 2. TMDB UPSERT AND IDENTITY TESTS
    # =========================================================

    def test_03_upsert_movie_insert_and_update(self):
        """Verify inserting a new TMDB movie and updating it via UPSERT preserves integrity."""
        service = MovieSyncService(db_path=self.db_path)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row

        sample_movie = {
            "id": 888888,
            "title": "Interstellar Odyssey",
            "original_title": "Interstellar Odyssey",
            "overview": "A daring space adventure across galaxies.",
            "release_date": "2026-10-15",
            "original_language": "en",
            "genre_ids": [878, 12],
            "poster_path": "/space_poster.jpg",
            "backdrop_path": "/space_backdrop.jpg",
            "vote_average": 8.7,
            "vote_count": 540,
            "popularity": 95.5
        }

        # 1. Initial insert
        res1 = service.upsert_movie(conn, sample_movie)
        conn.commit()
        self.assertEqual(res1, "inserted")

        row = conn.execute("SELECT * FROM movies WHERE tmdb_id = 888888").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["title"], "Interstellar Odyssey")
        self.assertIsNone(row["movie_lens_id"])  # TMDB-only movie
        self.assertEqual(row["tmdb_rating"], 8.7)
        self.assertEqual(row["vote_count"], 540)
        self.assertIn("Sci-Fi", json.loads(row["genres_json"]))

        # 2. Update with higher vote count and updated rating
        sample_movie["vote_average"] = 8.9
        sample_movie["vote_count"] = 620
        sample_movie["title"] = "Interstellar Odyssey: Director's Cut"

        res2 = service.upsert_movie(conn, sample_movie)
        conn.commit()
        self.assertEqual(res2, "updated")

        row_updated = conn.execute("SELECT * FROM movies WHERE tmdb_id = 888888").fetchone()
        self.assertEqual(row_updated["title"], "Interstellar Odyssey: Director's Cut")
        self.assertEqual(row_updated["tmdb_rating"], 8.9)
        self.assertEqual(row_updated["vote_count"], 620)
        self.assertIsNone(row_updated["movie_lens_id"])  # Still None

        conn.close()

    def test_04_tmdb_only_movie_details(self):
        """Verify TMDB-only movie is retrievable via /movie-details/tmdb:<id>."""
        res = self.client.get("/movie-details/tmdb:888888")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("tmdb_id"), 888888)
        self.assertIn("Interstellar Odyssey", data.get("title"))

    # =========================================================
    # 3. LIVE SEARCH WITH PERSISTENT CATALOGUE FALLBACK
    # =========================================================

    def test_05_search_finds_local_catalogue_movies(self):
        """Verify /search queries the local SQLite catalogue and returns exact match with high score."""
        res = self.client.get("/search?q=Interstellar+Odyssey")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data.get("success"))
        self.assertGreaterEqual(data.get("count"), 1)
        found = any(m.get("tmdb_id") == 888888 for m in data.get("movies", []))
        self.assertTrue(found, "Newly added TMDB movie must be found in /search")

    def test_06_search_ranking_exact_over_substring(self):
        """Exact title matches must rank higher than loose substring matches."""
        conn = sqlite3.connect(self.db_path)
        service = MovieSyncService(db_path=self.db_path)

        # Insert exact and substring
        service.upsert_movie(conn, {
            "id": 999111,
            "title": "Quantum",
            "overview": "Physics doc",
            "release_date": "2025-01-01",
            "genre_ids": [99]
        })
        service.upsert_movie(conn, {
            "id": 999222,
            "title": "The Quantum Realm of Superheroes",
            "overview": "Sci fi movie",
            "release_date": "2025-02-01",
            "genre_ids": [878]
        })
        conn.commit()
        conn.close()

        res = self.client.get("/search?q=Quantum")
        self.assertEqual(res.status_code, 200)
        movies = res.get_json().get("movies", [])
        self.assertGreaterEqual(len(movies), 2)
        first = movies[0]
        self.assertEqual(first["tmdb_id"], 999111, "Exact title match 'Quantum' must rank first")

    # =========================================================
    # 4. SYNC SERVICE, LOGGING & SCHEDULER
    # =========================================================

    def test_07_sync_logs_recording(self):
        """Verify sync run creates log row with status, counts, and timestamps."""
        service = MovieSyncService(db_path=self.db_path)

        # Mock client to return controlled sample page
        mock_client = MagicMock()
        mock_client.api_token = "mock_token"
        mock_client.get.return_value = {
            "page": 1,
            "results": [
                {
                    "id": 777001,
                    "title": "Sync Test Movie 1",
                    "overview": "Overview 1",
                    "release_date": "2026-05-01",
                    "genre_ids": [28]
                },
                {
                    "id": 777002,
                    "title": "Sync Test Movie 2",
                    "overview": "Overview 2",
                    "release_date": "2026-05-02",
                    "genre_ids": [35]
                }
            ]
        }
        service.client = mock_client

        res = service.sync(mode="quick", max_pages=1, enrich_details_limit=0)
        self.assertEqual(res["status"], "SUCCESS")
        self.assertGreaterEqual(res["records_discovered"], 2)

        # Check sync_logs table
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        log = conn.execute("SELECT * FROM sync_logs WHERE id = ?", (res["sync_log_id"],)).fetchone()
        self.assertIsNotNone(log)
        self.assertEqual(log["status"], "SUCCESS")
        self.assertGreaterEqual(log["records_inserted"], 2)
        self.assertIsNotNone(log["completed_at"])
        conn.close()

    def test_08_api_sync_status_endpoint(self):
        """Verify /api/sync/status endpoint reports catalogue stats and sync logs."""
        res = self.client.get("/api/sync/status")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data.get("success"))
        self.assertIn("catalogue", data)
        self.assertIn("total_movies", data["catalogue"])
        self.assertGreaterEqual(data["catalogue"]["total_movies"], 10)
        self.assertIn("last_successful_sync", data)


if __name__ == "__main__":
    unittest.main()
