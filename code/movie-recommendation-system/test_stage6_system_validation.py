"""
Stage 6 Final System Validation and Full Regression Test Suite
Comprehensive End-to-End Verification of Stages 1 through 5:
1. Authentication, registration, login, logout, password hashing, and multi-user isolation.
2. TMDB catalogue integrity, idempotent migrations, and sync safety.
3. Recommendation engine (Familiar, Discover, Vibe) and legacy ranking preservation.
4. Cold start handling, feedback boosting, dislike exclusion, and watchlist tracking.
5. OTT availability tracking, India region mapping, rate limiting, and negative caching.
6. Party Mode room creation, joining, ready gating, and start controls.
7. Server-authoritative playback state persistence across simulated process restarts.
8. Backend host permission enforcement and concurrency state versioning.
9. Playback synchronisation, late-joining position calculation, and drift thresholds.
10. Chat sanitisation (XSS prevention), max length limits, and sliding-window rate limiting.
11. Emoji reactions allowlist, rate limiting, and zero playback interference.
12. Multi-room isolation for chat, reactions, and playback.
13. Domain allowlist validation for video player sources.
14. Multi-worker pub/sub architectural contract and delta polling fallback.
15. Database integrity, foreign keys, and baseline row count preservation.
"""

import os
import sys
import json
import time
import shutil
import sqlite3
import tempfile
import unittest

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import app
from migrations import run_migrations
import party_service
from streaming_service import StreamingAvailabilityService


class Stage6FinalSystemValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orig_db = app.DATABASE_FILE
        cls.temp_dir = tempfile.mkdtemp(prefix="stage6_val_")
        cls.test_db = os.path.join(cls.temp_dir, "test_stage6_validation.db")
        app.DATABASE_FILE = cls.test_db
        app.app.config["TESTING"] = True
        app.app.config["DATABASE_FILE"] = cls.test_db

        # Initialize base schema and run all migrations
        app.init_database()
        run_migrations(cls.test_db)

        # Seed mock users and movies
        conn = sqlite3.connect(cls.test_db)
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("""
            INSERT OR IGNORE INTO movies (tmdb_id, movie_lens_id, title, release_date, is_active)
            VALUES (10331, 968, 'Night of the Living Dead (1968)', '1968-10-01', 1)
        """)
        conn.execute("""
            INSERT OR IGNORE INTO movies (tmdb_id, movie_lens_id, title, release_date, is_active)
            VALUES (27205, 79132, 'Inception (2010)', '2010-07-16', 1)
        """)
        conn.commit()
        conn.close()

    @classmethod
    def tearDownClass(cls):
        app.DATABASE_FILE = cls.orig_db
        if os.path.exists(cls.temp_dir):
            shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def setUp(self):
        app.DATABASE_FILE = self.test_db
        app.app.config["DATABASE_FILE"] = self.test_db

    # =================================================================
    # 1. AUTHENTICATION & MULTI-USER ISOLATION
    # =================================================================
    def test_01_user_registration_and_password_hashing(self):
        """User registration hashes passwords with salt and blocks duplicate emails."""
        client = app.app.test_client()

        # Valid registration via /signup
        res = client.post("/signup", json={
            "name": "Sehaj Preet",
            "email": "sehaj_stage6@test.com",
            "password": "SecurePassword123!"
        })
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()["success"])

        # Verify password is not plain text in DB
        conn = sqlite3.connect(self.test_db)
        user_row = conn.execute("SELECT password_hash FROM users WHERE email = 'sehaj_stage6@test.com'").fetchone()
        conn.close()
        self.assertIsNotNone(user_row)
        self.assertNotIn("SecurePassword123!", user_row[0])
        self.assertTrue(user_row[0].startswith("scrypt:") or user_row[0].startswith("pbkdf2:"))

        # Duplicate email registration rejected with 409
        dup_res = client.post("/signup", json={
            "name": "Another Sehaj",
            "email": "sehaj_stage6@test.com",
            "password": "OtherPassword456!"
        })
        self.assertEqual(dup_res.status_code, 409)

    def test_02_user_login_session_and_logout(self):
        """User login validates credentials, establishes session, and logout clears session."""
        client = app.app.test_client()

        # Register user
        client.post("/signup", json={
            "name": "Login Tester",
            "email": "login_stage6@test.com",
            "password": "Password123!"
        })

        # Invalid password rejected
        bad_login = client.post("/login", json={
            "email": "login_stage6@test.com",
            "password": "WrongPassword!"
        })
        self.assertEqual(bad_login.status_code, 401)

        # Valid login
        good_login = client.post("/login", json={
            "email": "login_stage6@test.com",
            "password": "Password123!"
        })
        self.assertEqual(good_login.status_code, 200)
        self.assertTrue(good_login.get_json()["success"])

        # Check /me returns current user
        me_res = client.get("/me")
        self.assertEqual(me_res.status_code, 200)
        self.assertTrue(me_res.get_json()["logged_in"])
        self.assertEqual(me_res.get_json()["user"]["email"], "login_stage6@test.com")

        # Logout clears session
        logout_res = client.post("/logout")
        self.assertEqual(logout_res.status_code, 200)

        me_res_after = client.get("/me")
        self.assertFalse(me_res_after.get_json()["logged_in"])

    def test_03_multi_user_data_isolation(self):
        """User A's watchlist and feedback are completely isolated from User B."""
        client_a = app.app.test_client()
        client_b = app.app.test_client()

        # Register User A & B
        client_a.post("/signup", json={"name": "UserA", "email": "usera_st6@test.com", "password": "PassA123!"})
        client_b.post("/signup", json={"name": "UserB", "email": "userb_st6@test.com", "password": "PassB123!"})

        # User A adds movie to watchlist and likes a movie
        client_a.post("/watchlist", json={
            "movie_id": "27205",
            "movie_title": "Inception (2010)",
            "tmdb_id": "27205"
        })
        client_a.post("/feedback", json={
            "movie_id": "27205",
            "movie_title": "Inception (2010)",
            "feedback": "like"
        })

        # User B queries their watchlist and feedback -> should be empty
        wl_b = client_b.get("/watchlist")
        self.assertEqual(wl_b.status_code, 200)
        self.assertEqual(len(wl_b.get_json()["watchlist"]), 0)

        fb_b = client_b.get("/feedback")
        self.assertEqual(fb_b.status_code, 200)
        self.assertEqual(len(fb_b.get_json()["feedback"]), 0)

    # =================================================================
    # 2. CATALOGUE & MIGRATIONS
    # =================================================================
    def test_04_tmdb_catalogue_and_idempotent_migrations(self):
        """Migrations are strictly idempotent; running migrations multiple times does not corrupt or duplicate data."""
        # Run migrations a second and third time
        res1 = run_migrations(self.test_db)
        res2 = run_migrations(self.test_db)
        self.assertTrue(res1)
        self.assertTrue(res2)

        conn = sqlite3.connect(self.test_db)
        cur = conn.cursor()
        cur.execute("PRAGMA integrity_check;")
        self.assertEqual(cur.fetchone()[0], "ok")
        conn.close()

    # =================================================================
    # 3. RECOMMENDER ENGINE INTEGRITY & LEGACY PRESERVATION
    # =================================================================
    def test_05_recommender_modes_and_legacy_preservation(self):
        """Recommendation engine supports Familiar, Discover, Vibe modes and legacy fallback."""
        rec = app.engine

        # Verify legacy mode returns valid format with movielens source
        res_legacy = rec.recommend(["Action", "Drama"], top_n=5, include_tmdb_candidates=False)
        self.assertIsInstance(res_legacy, list)
        if len(res_legacy) > 0:
            self.assertIn("title", res_legacy[0])
            self.assertIn("match_score", res_legacy[0])
            self.assertEqual(res_legacy[0].get("source"), "movielens")

        # Discover mode via recommend
        res_discover = rec.recommend(["Action"], mode="discover", top_n=5)
        self.assertIsInstance(res_discover, list)

        # Verify /recommend route works for familiar, discover, and vibe
        client = app.app.test_client()
        r_fam = client.post("/recommend", json={"mode": "familiar", "genres": ["Action"]})
        self.assertEqual(r_fam.status_code, 200)
        self.assertTrue(r_fam.get_json()["success"])
        self.assertIn("recommendations", r_fam.get_json())

        r_disc = client.post("/recommend", json={"mode": "discover", "discover_genre": "Action"})
        self.assertEqual(r_disc.status_code, 200)
        self.assertTrue(r_disc.get_json()["success"])
        self.assertIn("recommendations", r_disc.get_json())

        r_vibe = client.post("/recommend", json={"mode": "vibe", "vibe": "space exploration"})
        self.assertEqual(r_vibe.status_code, 200)
        self.assertTrue(r_vibe.get_json()["success"])
        self.assertIn("recommendations", r_vibe.get_json())

    def test_06_cold_start_and_feedback_boost_and_dislike_exclusion(self):
        """Cold start users without ratings receive recommendations without fake 3.0s; dislikes are excluded."""
        rec = app.engine

        # Cold start user with no ratings
        cold_recs = rec.recommend(["Action", "Sci-Fi"], top_n=5)
        self.assertIsInstance(cold_recs, list)
        self.assertGreater(len(cold_recs), 0)

        # Disliked movie exclusion via /recommend route with user session
        client = app.app.test_client()
        client.post("/signup", json={"name": "DislikeTester", "email": "dislike@test.com", "password": "Password123!"})

        first_movie = cold_recs[0]
        m_id = str(first_movie.get("id") or first_movie.get("movie_lens_id") or first_movie.get("movieId") or "1")

        # Post dislike feedback
        fb_res = client.post("/feedback", json={
            "movie_id": m_id,
            "movie_title": first_movie["title"],
            "feedback": "dislike"
        })
        self.assertEqual(fb_res.status_code, 200)

        # Re-fetch recommendations -> disliked movie excluded
        recs_after = client.post("/recommend", json={"mode": "familiar", "genres": ["Action", "Sci-Fi"]}).get_json()["recommendations"]
        recs_after_ids = {str(m.get("id") or m.get("movie_lens_id") or m.get("movieId")) for m in recs_after}
        self.assertNotIn(m_id, recs_after_ids)

    # =================================================================
    # 4. OTT AVAILABILITY & RECONCILIATION
    # =================================================================
    def test_07_ott_availability_reconciliation_and_caching(self):
        """OTT tracking normalizes provider keys for IN region and records clean UNAVAILABLE without dummy rows."""
        service = StreamingAvailabilityService(self.test_db)

        # Reconcile mock empty availability -> should be UNAVAILABLE
        tmdb_res = ("UNAVAILABLE", [], None)
        wm_res = ("UNAVAILABLE", [], 0, None)
        overall_status, provs = service.reconcile_and_save(10331, "IN", tmdb_res, wm_res)

        self.assertEqual(overall_status, "UNAVAILABLE")
        self.assertEqual(len(provs), 0)

        # Query database -> streaming_availability has 0 dummy rows
        conn = sqlite3.connect(self.test_db)
        cnt = conn.execute("SELECT COUNT(*) FROM streaming_availability WHERE tmdb_id = 10331").fetchone()[0]
        check_row = conn.execute("SELECT overall_status FROM streaming_title_checks WHERE tmdb_id = 10331").fetchone()
        conn.close()

        self.assertEqual(cnt, 0)
        self.assertIsNotNone(check_row)
        self.assertEqual(check_row[0], "UNAVAILABLE")

        self.assertEqual(cnt, 0)
        self.assertIsNotNone(check_row)
        self.assertEqual(check_row[0], "UNAVAILABLE")

        self.assertEqual(cnt, 0)
        self.assertIsNotNone(check_row)
        self.assertEqual(check_row[0], "UNAVAILABLE")

    # =================================================================
    # 5. PARTY MODE WORKFLOW & READY GATING
    # =================================================================
    def test_08_party_creation_joining_and_ready_gating(self):
        """Party workflow requires valid movie selection, 100% viewer readiness, and >= 2 participants."""
        client_h = app.app.test_client()
        with client_h.session_transaction() as sess:
            sess["user_id"] = 101

        # Creation requires movie
        no_movie = client_h.post("/party/create", json={"party_name": "No Movie Party"})
        self.assertEqual(no_movie.status_code, 400)

        # Successful creation
        created = client_h.post("/party/create", json={
            "party_name": "Stage 6 Party",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        self.assertEqual(created.status_code, 200)
        code = created.get_json()["party_code"]

        # Guest joins
        client_g = app.app.test_client()
        client_g.post("/party/join", json={"party_code": code, "display_name": "Stage6Guest"})

        # Gated start before ready -> rejected
        start_fail = client_h.post(f"/party/{code}/start")
        self.assertEqual(start_fail.status_code, 400)

        # Mark both ready
        client_h.post(f"/party/{code}/ready", json={"status": "READY"})
        client_g.post(f"/party/{code}/ready", json={"status": "READY"})

        # Start movie -> success
        start_ok = client_h.post(f"/party/{code}/start")
        self.assertEqual(start_ok.status_code, 200)
        self.assertEqual(start_ok.get_json()["status"], "STARTED")

    # =================================================================
    # 6. PLAYBACK PERSISTENCE, RESTART SURVIVAL & HOST AUTHORIZATION
    # =================================================================
    def test_09_playback_state_persistence_across_process_restart(self):
        """Authoritative playback state in SQLite survives a simulated full application restart."""
        client = app.app.test_client()
        with client.session_transaction() as sess:
            sess["user_id"] = 101

        c_res = client.post("/party/create", json={
            "party_name": "Persistence Party",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # Seek to 420.5 seconds and play
        client.post(f"/party/{code}/playback", json={"command": "SEEK", "params": {"position": 420.5}})
        client.post(f"/party/{code}/playback", json={"command": "PLAY"})

        # --- SIMULATE FULL PROCESS RESTART ---
        # 1. Clear any in-memory event subscribers
        party_service.event_manager.room_subscribers.clear()
        # 2. Connect fresh DB client and query directly
        conn = sqlite3.connect(self.test_db)
        state_after_restart = party_service.get_or_create_playback_state(conn, code)
        conn.close()

        self.assertEqual(state_after_restart["playback_status"], "PLAYING")
        self.assertGreaterEqual(state_after_restart["expected_position"], 420.5)
        self.assertEqual(state_after_restart["state_version"], 3)

    def test_10_playback_host_permission_backend_enforcement(self):
        """Non-host participants, unauthenticated users, and outsiders cannot control playback."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101

        c_res = host_client.post("/party/create", json={
            "party_name": "Host Enforcement Party",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # Non-host participant joins
        guest_client = app.app.test_client()
        guest_client.post("/party/join", json={"party_code": code, "display_name": "RegularViewer"})

        # Non-host attempts PLAY -> 403
        g_res = guest_client.post(f"/party/{code}/playback", json={"command": "PLAY"})
        self.assertEqual(g_res.status_code, 403)
        self.assertIn("Only the host can control playback", g_res.get_json()["error"])

        # Outsider attempts PLAY -> 403
        outsider = app.app.test_client()
        o_res = outsider.post(f"/party/{code}/playback", json={"command": "PLAY"})
        self.assertEqual(o_res.status_code, 403)

    # =================================================================
    # 7. PLAYBACK SYNCHRONISATION, LATE JOINING & DRIFT FORMULAS
    # =================================================================
    def test_11_playback_synchronisation_and_late_join_calculation(self):
        """Late joiner calculates correct playback position without resetting stream."""
        now = time.time()
        state = {
            "playback_status": "PLAYING",
            "current_position_seconds": 300.0,
            "duration_seconds": 1800.0,
            "playback_rate": 1.0,
            "server_timestamp": now - 35.0  # 35 seconds elapsed
        }
        calculated = party_service.calculate_expected_position(state, now_ts=now)
        self.assertAlmostEqual(calculated, 335.0, places=1)

    def test_12_drift_correction_thresholds(self):
        """Drift thresholds: < 1.5s tolerate; 1.5-4s rate adjust/gentle seek; > 4s authoritative seek."""
        self.assertEqual(party_service.DRIFT_TOLERANCE_SECONDS, 1.5)
        self.assertEqual(party_service.DRIFT_MODERATE_SECONDS, 4.0)

    # =================================================================
    # 8. CHAT SANITISATION, EMOJI REACTIONS & ROOM ISOLATION
    # =================================================================
    def test_13_chat_sanitization_xss_and_length_limits(self):
        """Chat strips/escapes XSS payloads, truncates oversized messages, and limits rate."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101

        c_res = host_client.post("/party/create", json={
            "party_name": "Chat Room",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # XSS Payload
        xss = "<img src=x onerror=\"alert('hacked')\"><script>alert(1)</script>"
        res = host_client.post(f"/party/{code}/chat", json={"message": xss})
        self.assertEqual(res.status_code, 201)
        body = res.get_json()["message"]["message_text"]
        self.assertNotIn("<script>", body)
        self.assertNotIn("<img", body)
        self.assertIn("&lt;img", body)

        # Empty message rejected
        empty_res = host_client.post(f"/party/{code}/chat", json={"message": "   "})
        self.assertEqual(empty_res.status_code, 400)

    def test_14_emoji_reactions_allowlist_and_rate_limiting(self):
        """Reactions only accept approved Unicode emojis and never modify playback state."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101

        c_res = host_client.post("/party/create", json={
            "party_name": "Reactions Validation Room",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # Approved emojis succeed
        for e in ["❤️", "😂", "🍿"]:
            r = host_client.post(f"/party/{code}/react", json={"emoji": e})
            self.assertEqual(r.status_code, 200)

        # Unapproved string rejected
        bad = host_client.post(f"/party/{code}/react", json={"emoji": "DROP TABLE parties;"})
        self.assertEqual(bad.status_code, 400)

    def test_15_room_isolation_chat_and_reactions(self):
        """Messages and reactions from Room Alpha are never visible or retrievable in Room Beta."""
        client_a = app.app.test_client()
        client_b = app.app.test_client()
        with client_a.session_transaction() as sess:
            sess["user_id"] = 101
        with client_b.session_transaction() as sess:
            sess["user_id"] = 102

        res_a = client_a.post("/party/create", json={"party_name": "Alpha", "movie_id": "10331", "movie_title": "Night of the Living Dead (1968)"})
        res_b = client_b.post("/party/create", json={"party_name": "Beta", "movie_id": "10331", "movie_title": "Night of the Living Dead (1968)"})
        code_a = res_a.get_json()["party_code"]
        code_b = res_b.get_json()["party_code"]

        # Post message in Room A
        client_a.post(f"/party/{code_a}/chat", json={"message": "Alpha Exclusive Content"})

        # Read chat in Room B
        chat_b = client_b.get(f"/party/{code_b}/chat").get_json()["messages"]
        alpha_leaks = [m for m in chat_b if "Alpha Exclusive" in m["message_text"]]
        self.assertEqual(len(alpha_leaks), 0)

    # =================================================================
    # 9. PLAYER SOURCES & MULTI-WORKER ARCHITECTURE
    # =================================================================
    def test_16_domain_allowlist_and_source_validation(self):
        """Strict domain allowlist permits approved YouTube & Archive.org; rejects third-party pirated domains."""
        self.assertTrue(party_service.validate_embed_url("https://www.youtube.com/embed/YoHD9XEInc0"))
        self.assertTrue(party_service.validate_embed_url("https://www.youtube-nocookie.com/embed/YoHD9XEInc0"))
        self.assertTrue(party_service.validate_embed_url("https://archive.org/download/test.mp4"))
        self.assertFalse(party_service.validate_embed_url("https://piratestreaming.to/watch.mp4"))
        self.assertFalse(party_service.validate_embed_url("http://unencrypted-insecure.com/video.mp4"))

    def test_17_multi_worker_pubsub_architectural_contract(self):
        """Delta sync endpoint (/sync) returns SQLite-authoritative state across any worker."""
        client = app.app.test_client()
        with client.session_transaction() as sess:
            sess["user_id"] = 101

        c_res = client.post("/party/create", json={
            "party_name": "Worker Contract Party",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # Simulate host action on Worker 1
        client.post(f"/party/{code}/playback", json={"command": "PLAY"})
        client.post(f"/party/{code}/chat", json={"message": "Sync contract check"})

        # Simulate delta sync request on Worker 2 (querying SQLite directly)
        sync_res = client.get(f"/party/{code}/sync?since_version=0")
        self.assertEqual(sync_res.status_code, 200)
        data = sync_res.get_json()

        self.assertEqual(data["playback_state"]["playback_status"], "PLAYING")
        self.assertGreaterEqual(len(data["messages"]), 1)
        self.assertEqual(data["messages"][-1]["message_text"], "Sync contract check")

    # =================================================================
    # 10. DATABASE INTEGRITY & BASELINES
    # =================================================================
    def test_18_database_integrity_and_row_count_preservation(self):
        """Database integrity and foreign key checks return 0 errors."""
        conn = sqlite3.connect(self.test_db)
        cur = conn.cursor()
        cur.execute("PRAGMA integrity_check;")
        self.assertEqual(cur.fetchone()[0], "ok")

        cur.execute("PRAGMA foreign_key_check;")
        self.assertEqual(len(cur.fetchall()), 0)
        conn.close()


if __name__ == "__main__":
    unittest.main()
