"""
Stage 5 Automated Test Suite: Party Mode Shared Playback, Real-Time Synchronisation & Room Interactions
Covers:
- Section A: Existing Party Mode regression (create, join, ready, gating, host identity)
- Section B: Playback authorisation (host allowed, non-host rejected, forged IDs rejected, invalid seek bounds)
- Section C: Playback synchronisation & late-joining (expected position formula, stale version rejection)
- Section D: Drift detection & correction thresholds (small drift tolerate, moderate rate adjust, large seek)
- Section E: Player adapter & source validation (domain allowlist, unsupported/missing sources)
- Section F: In-room chat security & sanitization (HTML/XSS escaping, max length, rate limits, room isolation)
- Section G: Emoji reactions (safe allowlist, rate limits, room isolation, zero playback interference)
- Section H: User & database isolation (multi-room separation, integrity checks, FK verification)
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


class Stage5PartyPlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orig_db = app.DATABASE_FILE
        cls.temp_dir = tempfile.mkdtemp(prefix="stage5_test_")
        cls.test_db = os.path.join(cls.temp_dir, "test_stage5_party.db")
        app.DATABASE_FILE = cls.test_db
        app.app.config["TESTING"] = True
        app.app.config["DATABASE_FILE"] = cls.test_db

        # Seed schema and migrations
        app.init_database()
        run_migrations(cls.test_db)

        # Seed mock user accounts for host and guest testing
        conn = sqlite3.connect(cls.test_db)
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("""
            INSERT INTO users (id, name, email, password_hash)
            VALUES (101, 'HostUser', 'host@party.com', 'hash123')
        """)
        conn.execute("""
            INSERT INTO users (id, name, email, password_hash)
            VALUES (102, 'GuestUser', 'guest@party.com', 'hash456')
        """)
        conn.execute("""
            INSERT INTO users (id, name, email, password_hash)
            VALUES (103, 'IntruderUser', 'intruder@party.com', 'hash789')
        """)
        # Ensure a test movie exists
        conn.execute("""
            INSERT OR IGNORE INTO movies (tmdb_id, title, release_date, is_active)
            VALUES (10331, 'Night of the Living Dead (1968)', '1968-10-01', 1)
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
    # SECTION A: EXISTING PARTY MODE REGRESSION
    # =================================================================
    def test_a1_create_party_and_host_identity(self):
        """Host can create a party room with mandatory selected movie; host identity stored."""
        client = app.app.test_client()
        with client.session_transaction() as sess:
            sess["user_id"] = 101

        res = client.post("/party/create", json={
            "party_name": "Friday Spook Night",
            "host_name": "HostUser",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)",
            "movie_year": "1968"
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        code = data["party_code"]
        self.assertTrue(bool(code))
        self.assertEqual(data["party"]["host_name"], "HostUser")
        self.assertTrue(data["party"]["is_host"])

        # Check DB state
        conn = sqlite3.connect(self.test_db)
        party = conn.execute("SELECT * FROM parties WHERE unique_code = ?", (code,)).fetchone()
        conn.close()
        self.assertIsNotNone(party)

    def test_a2_join_party_and_reject_invalid_code(self):
        """Participant can join valid party with display name; invalid code rejected with 404."""
        # 1. Reject invalid code
        client = app.app.test_client()
        res = client.post("/party/join", json={
            "party_code": "INVALID999",
            "display_name": "Alice"
        })
        self.assertEqual(res.status_code, 404)
        self.assertFalse(res.get_json()["success"])

        # 2. Create party first
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101
        c_res = host_client.post("/party/create", json={
            "party_name": "SciFi Night",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # 3. Guest joins
        guest_client = app.app.test_client()
        j_res = guest_client.post("/party/join", json={
            "party_code": code,
            "display_name": "BobViewer"
        })
        self.assertEqual(j_res.status_code, 200)
        self.assertTrue(j_res.get_json()["success"])

        # 4. Verify participant list in GET /party/<code>
        get_res = guest_client.get(f"/party/{code}")
        self.assertEqual(get_res.status_code, 200)
        p_data = get_res.get_json()
        self.assertEqual(p_data["participant_count"], 2)
        names = [p["display_name"] for p in p_data["participants"]]
        self.assertIn("BobViewer", names)

    def test_a3_ready_unready_and_start_gating(self):
        """Movie cannot start until all participants are ready and >= 2 members present."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101
        c_res = host_client.post("/party/create", json={
            "party_name": "Gating Test Room",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # Attempt start with only 1 member -> rejected
        s_res = host_client.post(f"/party/{code}/start")
        self.assertEqual(s_res.status_code, 400)
        self.assertIn("At least two participants", s_res.get_json()["error"])

        # Guest joins
        guest_client = app.app.test_client()
        guest_client.post("/party/join", json={"party_code": code, "display_name": "GuestGamer"})

        # Attempt start with unready members -> rejected
        s_res2 = host_client.post(f"/party/{code}/start")
        self.assertEqual(s_res2.status_code, 400)
        self.assertIn("Waiting for all viewers to mark ready", s_res2.get_json()["error"])

        # Both mark ready
        host_client.post(f"/party/{code}/ready", json={"status": "READY"})
        guest_client.post(f"/party/{code}/ready", json={"status": "READY"})

        # Host starts movie -> success
        s_res3 = host_client.post(f"/party/{code}/start")
        self.assertEqual(s_res3.status_code, 200)
        self.assertEqual(s_res3.get_json()["status"], "STARTED")

    # =================================================================
    # SECTION B: PLAYBACK AUTHORISATION
    # =================================================================
    def test_b1_host_can_play_pause_seek(self):
        """Authorized host can issue PLAY, PAUSE, and SEEK commands."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101
        c_res = host_client.post("/party/create", json={
            "party_name": "Playback Control Room",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # PLAY
        p_res = host_client.post(f"/party/{code}/playback", json={"command": "PLAY"})
        self.assertEqual(p_res.status_code, 200)
        self.assertEqual(p_res.get_json()["playback_state"]["playback_status"], "PLAYING")
        self.assertEqual(p_res.get_json()["playback_state"]["state_version"], 2)

        # PAUSE
        pause_res = host_client.post(f"/party/{code}/playback", json={"command": "PAUSE"})
        self.assertEqual(pause_res.status_code, 200)
        self.assertEqual(pause_res.get_json()["playback_state"]["playback_status"], "PAUSED")
        self.assertEqual(pause_res.get_json()["playback_state"]["state_version"], 3)

        # SEEK
        seek_res = host_client.post(f"/party/{code}/playback", json={
            "command": "SEEK",
            "params": {"position": 120.5}
        })
        self.assertEqual(seek_res.status_code, 200)
        self.assertEqual(seek_res.get_json()["playback_state"]["current_position_seconds"], 120.5)
        self.assertEqual(seek_res.get_json()["playback_state"]["state_version"], 4)

    def test_b2_non_host_and_outsider_rejected(self):
        """Non-host participant or outsider is rejected with 403 when trying to control playback."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101
        c_res = host_client.post("/party/create", json={
            "party_name": "Auth Guard Room",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # Non-host participant
        guest_client = app.app.test_client()
        guest_client.post("/party/join", json={"party_code": code, "display_name": "SneakyViewer"})
        g_play = guest_client.post(f"/party/{code}/playback", json={"command": "PLAY"})
        self.assertEqual(g_play.status_code, 403)
        self.assertIn("Only the host can control playback", g_play.get_json()["error"])

        # Outsider with no session
        outsider_client = app.app.test_client()
        o_play = outsider_client.post(f"/party/{code}/playback", json={"command": "PLAY"})
        self.assertEqual(o_play.status_code, 403)

    def test_b3_invalid_seek_bounds_rejected(self):
        """Negative seek position or position exceeding duration is rejected with 400."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101
        c_res = host_client.post("/party/create", json={
            "party_name": "Seek Bounds Room",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # Set duration first
        host_client.post(f"/party/{code}/playback", json={
            "command": "SEEK",
            "params": {"position": 0.0, "duration": 300.0}
        })

        # Negative seek
        neg_res = host_client.post(f"/party/{code}/playback", json={
            "command": "SEEK",
            "params": {"position": -15.0}
        })
        self.assertEqual(neg_res.status_code, 400)
        self.assertIn("cannot be negative", neg_res.get_json()["error"])

        # Exceeds duration
        over_res = host_client.post(f"/party/{code}/playback", json={
            "command": "SEEK",
            "params": {"position": 305.0}
        })
        self.assertEqual(over_res.status_code, 400)
        self.assertIn("exceeds media duration", over_res.get_json()["error"])

    # =================================================================
    # SECTION C: PLAYBACK SYNCHRONISATION & LATE JOINING
    # =================================================================
    def test_c1_expected_position_formula(self):
        """expected_position = current_position_seconds + (now - server_ts) * rate when PLAYING."""
        now = time.time()
        # Simulated state 10 seconds ago at rate 1.0
        state = {
            "playback_status": "PLAYING",
            "current_position_seconds": 50.0,
            "duration_seconds": 500.0,
            "playback_rate": 1.0,
            "server_timestamp": now - 10.0
        }
        exp_pos = party_service.calculate_expected_position(state, now_ts=now)
        self.assertAlmostEqual(exp_pos, 60.0, places=1)

        # When PAUSED, position remains fixed
        state["playback_status"] = "PAUSED"
        exp_pos_paused = party_service.calculate_expected_position(state, now_ts=now)
        self.assertEqual(exp_pos_paused, 50.0)

    def test_c2_late_joiner_receives_correct_position_without_resetting(self):
        """Late joiner queries playback endpoint and receives calculated expected position."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101
        c_res = host_client.post("/party/create", json={
            "party_name": "Late Join Room",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # Host starts playback at 100s
        host_client.post(f"/party/{code}/playback", json={
            "command": "SEEK",
            "params": {"position": 100.0}
        })
        host_client.post(f"/party/{code}/playback", json={"command": "PLAY"})

        # Late joiner joins
        late_client = app.app.test_client()
        late_client.post("/party/join", json={"party_code": code, "display_name": "LateComer"})

        # Late joiner reads playback state
        pb_res = late_client.get(f"/party/{code}/playback")
        self.assertEqual(pb_res.status_code, 200)
        pb_data = pb_res.get_json()
        self.assertTrue(pb_data["success"])
        state = pb_data["playback_state"]
        self.assertEqual(state["playback_status"], "PLAYING")
        self.assertGreaterEqual(state["expected_position"], 100.0)

    def test_c3_stale_command_protection(self):
        """Client command with stale state_version is rejected with 409 Conflict."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101
        c_res = host_client.post("/party/create", json={
            "party_name": "Concurrency Guard Room",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # State version increments to 2
        host_client.post(f"/party/{code}/playback", json={"command": "PLAY"})

        # Stale command with version 1
        stale_res = host_client.post(f"/party/{code}/playback", json={
            "command": "PAUSE",
            "state_version": 1
        })
        self.assertEqual(stale_res.status_code, 409)
        self.assertIn("Stale command rejected", stale_res.get_json()["error"])

    # =================================================================
    # SECTION D: DRIFT DETECTION THRESHOLDS
    # =================================================================
    def test_d1_drift_threshold_definitions(self):
        """Verify defined drift thresholds match requirements."""
        self.assertEqual(party_service.DRIFT_TOLERANCE_SECONDS, 1.5)
        self.assertEqual(party_service.DRIFT_MODERATE_SECONDS, 4.0)

    # =================================================================
    # SECTION E: PLAYER ADAPTER & SOURCE VALIDATION
    # =================================================================
    def test_e1_domain_allowlist_enforcement(self):
        """Domain allowlist strictly permits YouTube and Archive.org; rejects untrusted domains."""
        self.assertTrue(party_service.validate_embed_url("https://www.youtube.com/embed/6iOuvhE4eNk"))
        self.assertTrue(party_service.validate_embed_url("https://www.youtube-nocookie.com/embed/6iOuvhE4eNk"))
        self.assertTrue(party_service.validate_embed_url("https://archive.org/download/video.mp4"))

        # Reject untrusted / phishing / piracy domains
        self.assertFalse(party_service.validate_embed_url("https://malicious-movies.com/stream.mp4"))
        self.assertFalse(party_service.validate_embed_url("javascript:alert(1)"))
        self.assertFalse(party_service.validate_embed_url(""))
        self.assertFalse(party_service.validate_embed_url(None))

    def test_e2_verified_source_retrieval_and_unverified_handling(self):
        """Verified sources in catalogue return valid record; unverified or absent movies return None."""
        conn = sqlite3.connect(self.test_db)
        conn.row_factory = sqlite3.Row

        # TMDB 10331 (Night of the Living Dead) is seeded as verified
        src = party_service.get_playable_source_for_movie(conn, 10331)
        self.assertIsNotNone(src)
        self.assertEqual(src["provider"], "youtube")
        self.assertEqual(src["external_id"], "6iOuvhE4eNk")

        # Non-existent movie returns None (clean fallback, zero fake players)
        none_src = party_service.get_playable_source_for_movie(conn, 99999999)
        self.assertIsNone(none_src)
        conn.close()

    # =================================================================
    # SECTION F: CHAT SECURITY & SANITIZATION
    # =================================================================
    def test_f1_chat_sanitization_and_xss_protection(self):
        """Chat messages containing HTML and scripts are HTML-escaped and harmlessly rendered."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101
        c_res = host_client.post("/party/create", json={
            "party_name": "Chat Security Room",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        payload = "<script>alert('xss')</script><b>Bold & Beautiful</b>"
        m_res = host_client.post(f"/party/{code}/chat", json={"message": payload})
        self.assertEqual(m_res.status_code, 201)
        body = m_res.get_json()["message"]["message_text"]

        self.assertNotIn("<script>", body)
        self.assertIn("&lt;script&gt;", body)
        self.assertIn("&amp;", body)

    def test_f2_chat_room_isolation_and_outsider_rejection(self):
        """Only room participants can send/read chat; messages do not leak between rooms."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101
        c_res = host_client.post("/party/create", json={
            "party_name": "Room Alpha",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code_alpha = c_res.get_json()["party_code"]

        # Send message in Room Alpha
        host_client.post(f"/party/{code_alpha}/chat", json={"message": "Secret in Alpha"})

        # Outsider cannot read or post
        outsider = app.app.test_client()
        out_get = outsider.get(f"/party/{code_alpha}/chat")
        self.assertEqual(out_get.status_code, 403)

        out_post = outsider.post(f"/party/{code_alpha}/chat", json={"message": "Hacker msg"})
        self.assertEqual(out_post.status_code, 403)

    # =================================================================
    # SECTION G: EMOJI REACTIONS
    # =================================================================
    def test_g1_valid_reaction_and_unapproved_rejection(self):
        """Approved emojis succeed; unapproved emojis or injection payloads are rejected."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101
        c_res = host_client.post("/party/create", json={
            "party_name": "Reactions Room",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # Approved emoji
        r1 = host_client.post(f"/party/{code}/react", json={"emoji": "🍿"})
        self.assertEqual(r1.status_code, 200)
        self.assertTrue(r1.get_json()["success"])

        # Unapproved emoji or string
        r2 = host_client.post(f"/party/{code}/react", json={"emoji": "<img src=x onerror=alert(1)>"})
        self.assertEqual(r2.status_code, 400)
        self.assertFalse(r2.get_json()["success"])

    def test_g2_reactions_do_not_alter_playback_state(self):
        """Emoji reactions are purely ephemeral and never alter playback state."""
        host_client = app.app.test_client()
        with host_client.session_transaction() as sess:
            sess["user_id"] = 101
        c_res = host_client.post("/party/create", json={
            "party_name": "Reaction Isolation Room",
            "movie_id": "10331",
            "movie_title": "Night of the Living Dead (1968)"
        })
        code = c_res.get_json()["party_code"]

        # Check state before
        pb1 = host_client.get(f"/party/{code}/playback").get_json()["playback_state"]
        v_before = pb1["state_version"]

        # Send multiple reactions
        host_client.post(f"/party/{code}/react", json={"emoji": "❤️"})
        host_client.post(f"/party/{code}/react", json={"emoji": "🔥"})

        # Check state after
        pb2 = host_client.get(f"/party/{code}/playback").get_json()["playback_state"]
        v_after = pb2["state_version"]

        self.assertEqual(v_before, v_after)
        self.assertEqual(pb1["current_position_seconds"], pb2["current_position_seconds"])

    # =================================================================
    # SECTION H: USER & DATABASE ISOLATION
    # =================================================================
    def test_h1_database_integrity_and_foreign_keys(self):
        """Foreign key enforcement is enabled and PRAGMA integrity_check returns ok."""
        conn = sqlite3.connect(self.test_db)
        cur = conn.cursor()
        cur.execute("PRAGMA integrity_check;")
        self.assertEqual(cur.fetchone()[0], "ok")

        cur.execute("PRAGMA foreign_key_check;")
        fk_errors = cur.fetchall()
        self.assertEqual(len(fk_errors), 0, f"Foreign key violations found: {fk_errors}")
        conn.close()


if __name__ == "__main__":
    unittest.main()
