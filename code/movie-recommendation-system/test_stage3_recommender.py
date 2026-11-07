"""
Targeted Test Suite for Stage 3: Recommendation Engine Improvements
Validates dual candidate pools, rating separation, legacy behavior preservation,
and cold-start handling for TMDB candidates.
"""

import os
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

# Isolate database completely
TEST_DB_FILE = tempfile.NamedTemporaryFile(suffix="_stage3_test.db", delete=False).name
os.environ["DATABASE_FILE"] = TEST_DB_FILE

import app
from migrations import run_migrations
from recommender import MovieRecommender

app.app.config["TESTING"] = True
app.app.config["DATABASE_FILE"] = TEST_DB_FILE
app.DATABASE_FILE = TEST_DB_FILE
app.init_database()


class TestStage3Recommender(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.db_path = TEST_DB_FILE
        app.DATABASE_FILE = cls.db_path
        app.app.config["DATABASE_FILE"] = cls.db_path
        os.environ["DATABASE_FILE"] = cls.db_path
        cls.client = app.app.test_client()
        cls.engine = app.engine
        cls.engine.load_tmdb_candidates(cls.db_path)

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
    # 1. LEGACY BEHAVIOR & FALLBACK
    # =========================================================

    def test_01_legacy_fallback_isolation(self):
        """When include_tmdb_candidates=False, only MovieLens candidates are returned."""
        recs = self.engine.recommend(
            selected_genres=["Action", "Adventure"],
            mode="familiar",
            top_n=10,
            include_tmdb_candidates=False
        )
        self.assertGreater(len(recs), 0)
        for r in recs:
            self.assertIsNotNone(r["movieId"])
            self.assertEqual(r.get("source"), "movielens")
            self.assertIsNotNone(r["rating"])

    # =========================================================
    # 2. TMDB CANDIDATE PARTICIPATION & RATING SEPARATION
    # =========================================================

    def test_02_tmdb_candidates_enter_pool(self):
        """Verify TMDB candidates absent from MovieLens enter the recommendation candidate pool."""
        # Insert a high-rating TMDB candidate in test database
        conn = sqlite3.connect(self.db_path)
        conn.execute("""
            INSERT INTO movies (
                tmdb_id, movie_lens_id, title, original_title, overview, release_date,
                original_language, genres_json, poster_path, backdrop_path, tmdb_rating,
                vote_count, popularity, runtime, is_active
            ) VALUES (
                999888, NULL, 'Galactic Odyssey 2026', 'Galactic Odyssey 2026',
                'Deep space travel', '2026-12-01', 'en', '["Sci-Fi", "Adventure"]',
                'https://example.com/poster.jpg', NULL, 9.2, 500, 80.0, 135, 1
            )
            ON CONFLICT(tmdb_id) DO UPDATE SET tmdb_rating = 9.2
        """)
        conn.commit()
        conn.close()

        # Reload dynamic candidates
        self.engine.load_tmdb_candidates(self.db_path)

        recs = self.engine.recommend(
            selected_genres=["Sci-Fi", "Adventure"],
            mode="discover",
            top_n=10,
            include_tmdb_candidates=True
        )

        found_tmdb = [r for r in recs if r.get("tmdb_id") == 999888]
        self.assertEqual(len(found_tmdb), 1, "Newly inserted TMDB candidate must enter recommendations")

        r = found_tmdb[0]
        # Crucial safeguard: rating must be None (no fake MovieLens rating!)
        self.assertIsNone(r["rating"])
        self.assertIsNone(r["movieId"])
        self.assertEqual(r["tmdb_rating"], 9.2)
        self.assertEqual(r["source"], "tmdb")
        self.assertIn("TMDB rating: 9.2/10", r["explanation"])

    def test_03_no_fake_rating_for_unrated_candidates(self):
        """Candidates with missing ratings must have rating=None and not default to 3.0."""
        conn = sqlite3.connect(self.db_path)
        conn.execute("""
            INSERT INTO movies (
                tmdb_id, movie_lens_id, title, original_title, overview, release_date,
                original_language, genres_json, poster_path, backdrop_path, tmdb_rating,
                vote_count, popularity, runtime, is_active
            ) VALUES (
                999777, NULL, 'Unrated Indie Film', 'Unrated Indie Film',
                'An indie story', '2026-11-01', 'en', '["Drama"]',
                NULL, NULL, NULL, 0, 10.0, 90, 1
            )
            ON CONFLICT(tmdb_id) DO UPDATE SET tmdb_rating = NULL
        """)
        conn.commit()
        conn.close()

        self.engine.load_tmdb_candidates(self.db_path)
        movie = self.engine.get_movie_by_id("tmdb:999777")
        self.assertIsNotNone(movie)
        self.assertIsNone(movie["rating"])
        self.assertIsNone(movie["tmdb_rating"])
        self.assertIn("unrated", movie["explanation"].lower())

    # =========================================================
    # 3. CANONICAL DEDUPLICATION & INCOMPLETE METADATA
    # =========================================================

    def test_04_deduplication_prefers_movielens(self):
        """When a movie exists in both MovieLens and TMDB tables, MovieLens record is preserved."""
        # Toy Story has tmdbId = 862 and movieId = 1
        recs = self.engine.recommend(
            selected_genres=["Animation", "Children", "Comedy"],
            mode="familiar",
            top_n=20,
            include_tmdb_candidates=True
        )

        toy_story_recs = [r for r in recs if r.get("tmdb_id") == 862]
        self.assertLessEqual(len(toy_story_recs), 1, "Duplicate TMDB ID must be deduplicated")
        if toy_story_recs:
            self.assertEqual(toy_story_recs[0]["movieId"], 1)
            self.assertEqual(toy_story_recs[0]["source"], "movielens")

    def test_05_incomplete_metadata_excluded(self):
        """Movies with empty genres or invalid genres cannot corrupt genre matrix."""
        conn = sqlite3.connect(self.db_path)
        conn.execute("""
            INSERT INTO movies (
                tmdb_id, movie_lens_id, title, original_title, genres_json, is_active
            ) VALUES (999666, NULL, 'Bad Metadata Movie', 'Bad Metadata Movie', '[]', 1)
            ON CONFLICT(tmdb_id) DO NOTHING
        """)
        conn.commit()
        conn.close()

        self.engine.load_tmdb_candidates(self.db_path)
        # Should not be in candidates df
        if not self.engine.tmdb_candidates_df.empty:
            found = self.engine.tmdb_candidates_df[self.engine.tmdb_candidates_df["tmdb_id"] == 999666]
            self.assertTrue(found.empty)

    # =========================================================
    # 4. MODES & FILTERS PRESERVATION
    # =========================================================

    def test_06_discover_mode_genre_gating(self):
        """Discover mode with discover_genre strictly gates candidates."""
        recs = self.engine.recommend(
            selected_genres=["Action"],
            mode="discover",
            discover_genre="Animation",
            top_n=10,
            include_tmdb_candidates=True
        )
        for r in recs:
            self.assertIn("Animation", r["genres"])

    def test_07_vibe_mode_recommendations(self):
        """recommend_by_vibe works seamlessly with TMDB candidates."""
        recs, matched = self.engine.recommend_by_vibe("feel good", top_n=10)
        self.assertGreater(len(recs), 0)
        self.assertIn("Comedy", matched)


if __name__ == "__main__":
    unittest.main()
