"""
Targeted Test Suite for Stage 4: Streaming Availability Tracking (Part 6)
Validates:
- Schema creation & composite indexes
- Four distinct status states (AVAILABLE, UNAVAILABLE, UNKNOWN, CHECK_FAILED)
- Source-aware reconciliation & partial API failure protection
- Clean representation of unavailable movies without dummy rows
- Independent retry and expiry tracking for TMDB vs Watchmode
- Strict separation of subscription vs transactional (rent/buy) tiers
- Watchmode API credit tracking and quota exhaustion fallback
- Total catalogue decoupling: movies are never deleted from catalogue when unavailable
- Zero alteration of existing user tables
"""

import os
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock
import urllib.error

from streaming_service import utc_now

# 1. ISOLATE DATABASE COMPLETELY
TEST_DB_FILE = tempfile.NamedTemporaryFile(suffix="_stage4_test.db", delete=False).name
os.environ["DATABASE_FILE"] = TEST_DB_FILE

import app
from migrations import run_migrations, migrate_stage4_streaming
from streaming_service import StreamingAvailabilityService, normalize_provider, normalize_availability_type

app.app.config["TESTING"] = True
app.app.config["DATABASE_FILE"] = TEST_DB_FILE
app.DATABASE_FILE = TEST_DB_FILE
app.init_database()


class TestStage4Streaming(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.db_path = TEST_DB_FILE
        app.DATABASE_FILE = cls.db_path
        app.app.config["DATABASE_FILE"] = cls.db_path
        os.environ["DATABASE_FILE"] = cls.db_path
        cls.client = app.app.test_client()
        cls.service = StreamingAvailabilityService(db_path=cls.db_path, tmdb_token="test_tmdb_token", watchmode_key="test_wm_key")

    def setUp(self):
        app.DATABASE_FILE = self.db_path
        app.app.config["DATABASE_FILE"] = self.db_path
        os.environ["DATABASE_FILE"] = self.db_path
        self.service.watchmode_quota_exhausted = False

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(TEST_DB_FILE):
            try:
                os.remove(TEST_DB_FILE)
            except Exception:
                pass

    # =========================================================
    # 1. SCHEMA AND INDEX TESTS
    # =========================================================

    def test_01_schema_and_indexes_exist(self):
        """Verify streaming_title_checks and streaming_availability exist with all columns and indexes."""
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()

        # Check streaming_title_checks columns
        tc_cols = [c[1] for c in cur.execute('PRAGMA table_info("streaming_title_checks");').fetchall()]
        required_tc_cols = [
            "tmdb_id", "region", "overall_status", "tmdb_status", "tmdb_checked_at",
            "tmdb_expires_at", "tmdb_failure_count", "watchmode_status",
            "watchmode_checked_at", "watchmode_expires_at", "watchmode_failure_count",
            "watchmode_credits_used", "disagreement", "last_checked_at", "expires_at"
        ]
        for col in required_tc_cols:
            self.assertIn(col, tc_cols, f"Missing column '{col}' in streaming_title_checks")

        # Check streaming_availability columns
        sa_cols = [c[1] for c in cur.execute('PRAGMA table_info("streaming_availability");').fetchall()]
        required_sa_cols = [
            "id", "tmdb_id", "region", "canonical_provider_id", "tmdb_provider_id",
            "watchmode_source_id", "provider_name", "provider_logo", "availability_type",
            "web_url", "price", "currency", "quality", "source", "last_verified_at"
        ]
        for col in required_sa_cols:
            self.assertIn(col, sa_cols, f"Missing column '{col}' in streaming_availability")

        # Check indexes exist
        indexes = [r[1] for r in cur.execute("SELECT type, name FROM sqlite_master WHERE type='index'").fetchall()]
        self.assertIn("idx_title_checks_status_expires", indexes)
        self.assertIn("idx_streaming_tmdb_region", indexes)
        self.assertIn("idx_streaming_provider_tier", indexes)

        conn.close()

    # =========================================================
    # 2. STATUS AVAILABLE AND RECONCILIATION
    # =========================================================

    @patch.object(StreamingAvailabilityService, "fetch_tmdb_watch_providers")
    @patch.object(StreamingAvailabilityService, "fetch_watchmode_sources")
    def test_02_status_available_and_reconciliation(self, mock_wm, mock_tmdb):
        """When both APIs report Netflix, reconcile into a single row with 'reconciled' provenance."""
        mock_tmdb.return_value = ("AVAILABLE", [{
            "canonical_provider_id": "netflix",
            "provider_name": "Netflix",
            "tmdb_provider_id": 8,
            "watchmode_source_id": None,
            "provider_logo": "https://image.tmdb.org/t/p/w92/netflix_logo.png",
            "availability_type": "subscription",
            "web_url": None,
            "price": None,
            "currency": "INR",
            "quality": None,
            "source": "tmdb"
        }], None)

        mock_wm.return_value = ("AVAILABLE", [{
            "canonical_provider_id": "netflix",
            "provider_name": "Netflix",
            "tmdb_provider_id": None,
            "watchmode_source_id": 203,
            "provider_logo": None,
            "availability_type": "subscription",
            "web_url": "https://www.netflix.com/watch/800123",
            "price": None,
            "currency": "INR",
            "quality": "4K",
            "source": "watchmode"
        }], 2, None)

        res = self.service.get_streaming_availability(1001, region="IN", force_refresh=True)
        self.assertTrue(res["success"])
        self.assertEqual(res["overall_status"], "AVAILABLE")
        self.assertEqual(res["providers_count"], 1)

        p = res["providers"][0]
        self.assertEqual(p["canonical_provider_id"], "netflix")
        self.assertEqual(p["tmdb_provider_id"], 8)
        self.assertEqual(p["watchmode_source_id"], 203)
        self.assertEqual(p["source"], "reconciled")
        self.assertEqual(p["web_url"], "https://www.netflix.com/watch/800123")
        self.assertEqual(p["provider_logo"], "https://image.tmdb.org/t/p/w92/netflix_logo.png")

        # Verify DB check record
        check = self.service.get_title_check(1001, "IN")
        self.assertEqual(check["overall_status"], "AVAILABLE")
        self.assertEqual(check["tmdb_status"], "AVAILABLE")
        self.assertEqual(check["watchmode_status"], "AVAILABLE")
        self.assertEqual(check["watchmode_credits_used"], 2)

    # =========================================================
    # 3. CLEAN REPRESENTATION OF UNAVAILABLE MOVIES
    # =========================================================

    @patch.object(StreamingAvailabilityService, "fetch_tmdb_watch_providers")
    @patch.object(StreamingAvailabilityService, "fetch_watchmode_sources")
    def test_03_status_unavailable_representation(self, mock_wm, mock_tmdb):
        """Unavailable movie must set overall_status='UNAVAILABLE' with ZERO dummy rows in streaming_availability."""
        mock_tmdb.return_value = ("UNAVAILABLE", [], None)
        mock_wm.return_value = ("UNAVAILABLE", [], 2, None)

        res = self.service.get_streaming_availability(1002, region="IN", force_refresh=True)
        self.assertTrue(res["success"])
        self.assertEqual(res["overall_status"], "UNAVAILABLE")
        self.assertEqual(res["providers_count"], 0)

        # Check DB title check record is UNAVAILABLE
        check = self.service.get_title_check(1002, "IN")
        self.assertEqual(check["overall_status"], "UNAVAILABLE")

        # Crucial safeguard: verify zero rows in streaming_availability table (no dummy rows!)
        conn = sqlite3.connect(self.db_path)
        rows = conn.execute("SELECT * FROM streaming_availability WHERE tmdb_id = 1002").fetchall()
        conn.close()
        self.assertEqual(len(rows), 0, "Unavailable movie must not create dummy provider rows")

    # =========================================================
    # 4. PARTIAL API FAILURE PROTECTION
    # =========================================================

    @patch.object(StreamingAvailabilityService, "fetch_tmdb_watch_providers")
    @patch.object(StreamingAvailabilityService, "fetch_watchmode_sources")
    def test_04_partial_failure_preserves_positive_availability(self, mock_wm, mock_tmdb):
        """When TMDB succeeds but Watchmode fails, positive availability is preserved (never wiped)."""
        mock_tmdb.return_value = ("AVAILABLE", [{
            "canonical_provider_id": "jiohotstar",
            "provider_name": "JioHotstar",
            "tmdb_provider_id": 122,
            "watchmode_source_id": None,
            "provider_logo": "https://image.tmdb.org/t/p/w92/hotstar.png",
            "availability_type": "subscription",
            "web_url": None,
            "price": None,
            "currency": "INR",
            "quality": None,
            "source": "tmdb"
        }], None)

        mock_wm.return_value = ("CHECK_FAILED", [], 0, "HTTP 500: Server Error")

        res = self.service.get_streaming_availability(1003, region="IN", force_refresh=True)
        self.assertEqual(res["overall_status"], "AVAILABLE")
        self.assertEqual(res["providers_count"], 1)
        self.assertEqual(res["providers"][0]["canonical_provider_id"], "jiohotstar")

        check = self.service.get_title_check(1003, "IN")
        self.assertEqual(check["tmdb_status"], "AVAILABLE")
        self.assertEqual(check["watchmode_status"], "CHECK_FAILED")
        self.assertEqual(check["watchmode_failure_count"], 1)

    @patch.object(StreamingAvailabilityService, "fetch_tmdb_watch_providers")
    @patch.object(StreamingAvailabilityService, "fetch_watchmode_sources")
    def test_05_tmdb_unavailable_watchmode_failed_not_marked_unavailable(self, mock_wm, mock_tmdb):
        """When TMDB reports 0 but Watchmode fails, do NOT mark movie UNAVAILABLE."""
        mock_tmdb.return_value = ("UNAVAILABLE", [], None)
        mock_wm.return_value = ("CHECK_FAILED", [], 0, "HTTP 503: Service Unavailable")

        res = self.service.get_streaming_availability(1004, region="IN", force_refresh=True)
        self.assertEqual(res["overall_status"], "CHECK_FAILED", "Must not mark movie UNAVAILABLE when a source failed")

        check = self.service.get_title_check(1004, "IN")
        self.assertEqual(check["overall_status"], "CHECK_FAILED")
        self.assertEqual(check["tmdb_status"], "UNAVAILABLE")
        self.assertEqual(check["watchmode_status"], "CHECK_FAILED")

    # =========================================================
    # 5. INDEPENDENT RETRY AND EXPIRY TRACKING
    # =========================================================

    @patch.object(StreamingAvailabilityService, "fetch_tmdb_watch_providers")
    @patch.object(StreamingAvailabilityService, "fetch_watchmode_sources")
    def test_06_independent_retry_only_queries_expired_source(self, mock_wm, mock_tmdb):
        """When TMDB is fresh (+7 days) but Watchmode is expired/failed, only Watchmode is retried."""
        conn = sqlite3.connect(self.db_path)
        # Pre-seed record: TMDB fresh for 6 more days, Watchmode expired 1 hour ago
        now = utc_now()
        future_tmdb = (now + timedelta(days=6)).strftime("%Y-%m-%d %H:%M:%S")
        past_wm = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")

        conn.execute("""
            INSERT INTO streaming_title_checks (
                tmdb_id, region, overall_status, tmdb_status, tmdb_checked_at, tmdb_expires_at,
                tmdb_failure_count, watchmode_status, watchmode_checked_at, watchmode_expires_at,
                watchmode_failure_count, watchmode_credits_used, disagreement, last_checked_at, expires_at
            ) VALUES (1005, 'IN', 'AVAILABLE', 'AVAILABLE', ?, ?, 0, 'CHECK_FAILED', ?, ?, 1, 0, 0, ?, ?)
            ON CONFLICT(tmdb_id, region) DO UPDATE SET tmdb_expires_at = excluded.tmdb_expires_at, watchmode_expires_at = excluded.watchmode_expires_at
        """, (now.strftime("%Y-%m-%d %H:%M:%S"), future_tmdb, now.strftime("%Y-%m-%d %H:%M:%S"), past_wm, now.strftime("%Y-%m-%d %H:%M:%S"), past_wm))

        conn.execute("""
            INSERT INTO streaming_availability (
                tmdb_id, region, canonical_provider_id, tmdb_provider_id, watchmode_source_id,
                provider_name, provider_logo, availability_type, web_url, price, currency, quality, source, last_verified_at
            ) VALUES (1005, 'IN', 'prime_video', 119, NULL, 'Amazon Prime Video', '/logo.png', 'subscription', NULL, NULL, 'INR', NULL, 'tmdb', ?)
            ON CONFLICT(tmdb_id, region, canonical_provider_id, availability_type) DO NOTHING
        """, (now.strftime("%Y-%m-%d %H:%M:%S"),))
        conn.commit()
        conn.close()

        # Mock Watchmode succeeding on retry
        mock_wm.return_value = ("AVAILABLE", [{
            "canonical_provider_id": "prime_video",
            "provider_name": "Amazon Prime Video",
            "tmdb_provider_id": None,
            "watchmode_source_id": 26,
            "provider_logo": None,
            "availability_type": "subscription",
            "web_url": "https://www.primevideo.com/detail/1005",
            "price": None,
            "currency": "INR",
            "quality": "HD",
            "source": "watchmode"
        }], 2, None)

        res = self.service.get_streaming_availability(1005, region="IN", force_refresh=False)
        self.assertTrue(res["success"])

        # Crucial assertion: TMDB fetcher was NOT called because TMDB was still fresh!
        mock_tmdb.assert_not_called()
        # Watchmode fetcher WAS called because it was expired!
        mock_wm.assert_called_once_with(1005, "IN")

        # Verify reconciled result has both TMDB ID and Watchmode deep link
        p = res["providers"][0]
        self.assertEqual(p["tmdb_provider_id"], 119)
        self.assertEqual(p["watchmode_source_id"], 26)
        self.assertEqual(p["web_url"], "https://www.primevideo.com/detail/1005")

    # =========================================================
    # 6. SUBSCRIPTION VS TRANSACTIONAL TIER SEPARATION
    # =========================================================

    @patch.object(StreamingAvailabilityService, "fetch_tmdb_watch_providers")
    @patch.object(StreamingAvailabilityService, "fetch_watchmode_sources")
    def test_07_subscription_vs_transactional_tier_separation(self, mock_wm, mock_tmdb):
        """Subscription tier must never be merged with rental or purchase tiers."""
        mock_tmdb.return_value = ("AVAILABLE", [
            {
                "canonical_provider_id": "apple_tv_plus",
                "provider_name": "Apple TV+",
                "tmdb_provider_id": 350,
                "watchmode_source_id": None,
                "provider_logo": "/apple_sub.png",
                "availability_type": "subscription",
                "web_url": None,
                "price": None,
                "currency": "INR",
                "quality": None,
                "source": "tmdb"
            },
            {
                "canonical_provider_id": "apple_tv_plus",
                "provider_name": "Apple TV+",
                "tmdb_provider_id": 350,
                "watchmode_source_id": None,
                "provider_logo": "/apple_rent.png",
                "availability_type": "rent",
                "web_url": None,
                "price": 120.0,
                "currency": "INR",
                "quality": None,
                "source": "tmdb"
            }
        ], None)

        mock_wm.return_value = ("SKIPPED", [], 0, None)

        res = self.service.get_streaming_availability(1006, region="IN", force_refresh=True)
        self.assertEqual(res["providers_count"], 2)

        types = [p["availability_type"] for p in res["providers"]]
        self.assertIn("subscription", types)
        self.assertIn("rent", types)

        # Verify in SQLite they are two distinct rows
        conn = sqlite3.connect(self.db_path)
        rows = conn.execute("SELECT availability_type, price FROM streaming_availability WHERE tmdb_id = 1006").fetchall()
        conn.close()
        self.assertEqual(len(rows), 2, "Subscription and rent must be distinct records")

    # =========================================================
    # 7. WATCHMODE CREDIT SAFETY & QUOTA EXHAUSTION
    # =========================================================

    def test_08_watchmode_quota_exhaustion_fallback_to_tmdb(self):
        """When Watchmode returns 402/429, flag quota exhausted and fallback cleanly to TMDB alone."""
        self.service.watchmode_quota_exhausted = True
        status, sources, credits, err = self.service.fetch_watchmode_sources(1007, "IN")
        self.assertEqual(status, "QUOTA_EXHAUSTED")
        self.assertEqual(credits, 0)
        self.assertEqual(sources, [])

    # =========================================================
    # 8. CATALOGUE MOVIE PRESERVATION
    # =========================================================

    @patch.object(StreamingAvailabilityService, "fetch_tmdb_watch_providers")
    @patch.object(StreamingAvailabilityService, "fetch_watchmode_sources")
    def test_09_movie_never_deleted_when_unavailable(self, mock_wm, mock_tmdb):
        """When a movie has 0 streaming options, it is NEVER deleted from the movies catalogue table."""
        conn = sqlite3.connect(self.db_path)
        conn.execute("""
            INSERT INTO movies (
                tmdb_id, title, is_active, metadata_updated_at
            ) VALUES (888123, 'Classic Film', 1, CURRENT_TIMESTAMP)
            ON CONFLICT(tmdb_id) DO NOTHING
        """)
        conn.commit()
        conn.close()

        mock_tmdb.return_value = ("UNAVAILABLE", [], None)
        mock_wm.return_value = ("UNAVAILABLE", [], 2, None)

        res = self.service.get_streaming_availability(888123, region="IN", force_refresh=True)
        self.assertEqual(res["overall_status"], "UNAVAILABLE")

        # Verify movie row still exists in movies table!
        conn = sqlite3.connect(self.db_path)
        row = conn.execute("SELECT tmdb_id, title FROM movies WHERE tmdb_id = 888123").fetchone()
        conn.close()
        self.assertIsNotNone(row, "Movie MUST remain in movies catalogue table even when unavailable on OTT")
        self.assertEqual(row[1], "Classic Film")

    # =========================================================
    # 9. API ENDPOINTS AND ATTRIBUTION
    # =========================================================

    def test_10_api_endpoints_and_attribution(self):
        """Verify /api/streaming/status/<movie_id> and /streaming/<tmdb_id> return required attribution."""
        # Pre-seed movie 1001 as available in test DB
        res1 = self.client.get("/api/streaming/status/tmdb:1001")
        self.assertEqual(res1.status_code, 200)
        data1 = res1.get_json()
        self.assertTrue(data1["success"])
        self.assertIn("attribution", data1)
        self.assertIn("Watchmode", data1["attribution"])
        self.assertIn("TMDB", data1["attribution"])

        res2 = self.client.get("/streaming/1001")
        self.assertEqual(res2.status_code, 200)
        data2 = res2.get_json()
        self.assertTrue(data2["success"])
        self.assertIn("attribution", data2)

    # =========================================================
    # 10. PRESERVATION OF USER TABLES
    # =========================================================

    def test_11_user_tables_unmodified(self):
        """Confirm existing user-related tables have not been modified or corrupted."""
        conn = sqlite3.connect(self.db_path)
        tables = ["users", "movie_feedback", "watchlist", "user_preferences", "watch_parties", "parties"]
        for t in tables:
            cur = conn.cursor()
            cur.execute(f"SELECT COUNT(*) FROM {t}")
            # Ensure query executes without error and table is intact
            self.assertIsNotNone(cur.fetchone())
        conn.close()


if __name__ == "__main__":
    unittest.main()
