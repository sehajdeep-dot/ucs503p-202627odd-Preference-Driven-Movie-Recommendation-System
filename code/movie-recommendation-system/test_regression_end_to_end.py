"""
Comprehensive End-to-End Regression Test Suite
Testing sections A through G using an isolated temporary SQLite database.
"""

import os
import tempfile
import unittest
import json
import uuid

# Isolate database completely
TEST_DB_FILE = tempfile.NamedTemporaryFile(suffix="_regression.db", delete=False).name
os.environ["DATABASE_FILE"] = TEST_DB_FILE

import app
app.app.config["TESTING"] = True
app.app.config["DATABASE_FILE"] = TEST_DB_FILE
app.DATABASE_FILE = TEST_DB_FILE
app.init_database()


class RegressionTestSuite(unittest.TestCase):

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(TEST_DB_FILE):
            try:
                os.remove(TEST_DB_FILE)
            except Exception:
                pass

    # =========================================================
    # SECTION A: AUTHENTICATION
    # =========================================================
    def test_section_a_authentication(self):
        c = app.app.test_client()

        # Check unauthenticated
        r_me = c.get("/me")
        self.assertFalse(r_me.get_json()["logged_in"])

        # Signup new user
        email = f"user_{uuid.uuid4().hex[:6]}@test.com"
        r_signup = c.post("/signup", json={
            "name": "Jahnavi",
            "email": email,
            "password": "securepassword123"
        })
        self.assertEqual(r_signup.status_code, 200)
        signup_data = r_signup.get_json()
        self.assertTrue(signup_data["success"])
        self.assertEqual(signup_data["user"]["name"], "Jahnavi")
        self.assertFalse(signup_data["user"]["onboarding_completed"])

        # Duplicate email rejected
        r_dup = c.post("/signup", json={
            "name": "Jahnavi Duplicate",
            "email": email,
            "password": "securepassword123"
        })
        self.assertEqual(r_dup.status_code, 409)

        # Session persistence (like page refresh)
        r_me2 = c.get("/me")
        self.assertTrue(r_me2.get_json()["logged_in"])
        self.assertEqual(r_me2.get_json()["user"]["email"], email)

        # Logout
        r_logout = c.post("/logout")
        self.assertEqual(r_logout.status_code, 200)
        r_me3 = c.get("/me")
        self.assertFalse(r_me3.get_json()["logged_in"])

        # Bad password login
        r_bad = c.post("/login", json={"email": email, "password": "wrongpassword"})
        self.assertEqual(r_bad.status_code, 401)

        # Valid login
        r_login = c.post("/login", json={"email": email, "password": "securepassword123"})
        self.assertEqual(r_login.status_code, 200)
        self.assertTrue(r_login.get_json()["success"])
        self.assertEqual(r_login.get_json()["user"]["name"], "Jahnavi")

    # =========================================================
    # SECTION B: HOMEPAGE & SHELVES
    # =========================================================
    def test_section_b_homepage(self):
        c = app.app.test_client()

        # 1. Trending banner
        r_banner = c.get("/trending-banner")
        self.assertEqual(r_banner.status_code, 200)
        b_data = r_banner.get_json()
        self.assertTrue(b_data["success"])
        self.assertIsNotNone(b_data["movie"])
        self.assertIn(b_data["movie"]["label"], ["TRENDING ACROSS OTT IN INDIA", "POPULAR ACROSS OTT IN INDIA"])

        # 2. Provider shelves
        r_shelves = c.get("/provider-shelves")
        self.assertEqual(r_shelves.status_code, 200)
        s_data = r_shelves.get_json()
        self.assertTrue(s_data["success"])
        self.assertEqual(len(s_data["shelves"]), 8)

        expected_providers = [
            "Netflix", "Amazon Prime Video", "JioHotstar", "ZEE5",
            "Amazon MX Player", "SonyLIV", "Apple TV+", "aha"
        ]
        shelf_names = [s["name"] for s in s_data["shelves"]]
        for ep in expected_providers:
            self.assertIn(ep, shelf_names)

        # 3. Up to 30 movies per shelf
        for s in s_data["shelves"]:
            self.assertLessEqual(len(s["movies"]), 30)

        # 4. Favourites saved as dictionary/objects do not cause HTTP 500
        email = f"obj_user_{uuid.uuid4().hex[:6]}@test.com"
        c.post("/signup", json={"name": "Object User", "email": email, "password": "password123"})
        c.post("/preferences", json={
            "genres": ["Comedy", "Action"],
            "favourite_movies": [
                {"movieId": 1, "title": "Toy Story", "poster": "http://img.com/p.jpg"},
                {"id": "85401", "name": "Mario"}
            ],
            "moods": ["feel-good"],
            "onboarding_completed": True
        })
        r_shelves_obj = c.get("/provider-shelves")
        self.assertEqual(r_shelves_obj.status_code, 200)
        self.assertTrue(r_shelves_obj.get_json()["success"])

    # =========================================================
    # SECTION C: PARTY MOVIE SEARCH
    # =========================================================
    def test_section_c_party_search(self):
        c = app.app.test_client()

        # MovieLens titles
        for title in ["Toy Story", "Inception", "The Dark Knight"]:
            res = c.get(f"/search?query={title}")
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertTrue(data["success"])
            self.assertIn("movies", data)
            self.assertIn("results", data)
            # Response contract check
            self.assertIsInstance(data["movies"], list)

        # Empty search
        r_empty = c.get("/search?query=")
        self.assertEqual(r_empty.status_code, 200)
        self.assertEqual(r_empty.get_json()["movies"], [])

        # Non-matching title
        r_none = c.get("/search?query=NonExistentMovieXYZ999123")
        self.assertEqual(r_none.status_code, 200)
        self.assertEqual(r_none.get_json()["movies"], [])

    # =========================================================
    # SECTION D: PARTY CREATION
    # =========================================================
    def test_section_d_party_creation(self):
        c = app.app.test_client()

        # 1. Missing party name -> 400
        r1 = c.post("/party/create", json={"movie_id": "1", "movie_title": "Toy Story"})
        self.assertEqual(r1.status_code, 400)

        # 2. Missing movie -> 400 (Bug 9)
        r2 = c.post("/party/create", json={"party_name": "My Party"})
        self.assertEqual(r2.status_code, 400)
        self.assertIn("movie", r2.get_json()["error"].lower())

        # 3. Valid MovieLens movie
        r3 = c.post("/party/create", json={
            "party_name": "Friday Watch Party",
            "host_name": "Sehaj",
            "movie_id": "1",
            "movie_title": "Toy Story",
            "movie_year": "1995"
        })
        self.assertEqual(r3.status_code, 200)
        d3 = r3.get_json()
        self.assertTrue(d3["success"])
        code = d3["party_code"]
        self.assertTrue(code.startswith("PARTY-"))
        self.assertEqual(d3["party"]["selected_movie"]["title"], "Toy Story")

        # 4. Valid TMDB-only namespaced movie
        r4 = c.post("/party/create", json={
            "party_name": "TMDB Movie Party",
            "host_name": "Host",
            "movie_id": "tmdb:85401",
            "movie_title": "The Super Mario Bros. Movie",
            "movie_year": "2023"
        })
        self.assertEqual(r4.status_code, 200)
        self.assertTrue(r4.get_json()["success"])

    # =========================================================
    # SECTION E: PARTY JOINING, READINESS & HOST START GATING
    # =========================================================
    def test_section_e_party_flow_and_security(self):
        c_host = app.app.test_client()
        r_create = c_host.post("/party/create", json={
            "party_name": "Security Test Party",
            "host_name": "HostUser",
            "movie_id": "1",
            "movie_title": "Toy Story"
        })
        code = r_create.get_json()["party_code"]

        # 1. Unauthorized guest cannot fetch private room state (Bug 15)
        c_guest1 = app.app.test_client()
        r_unauth = c_guest1.get(f"/party/{code}")
        self.assertEqual(r_unauth.status_code, 403)

        # 2. Join party with invalid code -> 404
        r_bad_code = c_guest1.post("/party/join", json={"party_code": "PARTY-NONEXISTENT", "display_name": "Guest1"})
        self.assertEqual(r_bad_code.status_code, 404)

        # 3. Join valid party
        r_join1 = c_guest1.post("/party/join", json={"party_code": code, "display_name": "Viewer1"})
        self.assertEqual(r_join1.status_code, 200)

        # Now joined guest can view room
        r_view = c_guest1.get(f"/party/{code}")
        self.assertEqual(r_view.status_code, 200)
        self.assertEqual(len(r_view.get_json()["participants"]), 2)

        # 4. Same guest rejoining does not duplicate
        r_rejoin = c_guest1.post("/party/join", json={"party_code": code, "display_name": "Viewer1 Renamed"})
        self.assertEqual(r_rejoin.status_code, 200)
        r_view2 = c_guest1.get(f"/party/{code}")
        self.assertEqual(len(r_view2.get_json()["participants"]), 2)

        # 5. Non-host cannot start movie (Bug 17)
        r_start_guest = c_guest1.post(f"/party/{code}/start")
        self.assertEqual(r_start_guest.status_code, 403)

        # 6. Gating: not all ready -> start fails
        r_start_early = c_host.post(f"/party/{code}/start")
        self.assertEqual(r_start_early.status_code, 400)

        # 7. Both mark ready
        c_host.post(f"/party/{code}/ready", json={"status": "READY"})
        c_guest1.post(f"/party/{code}/ready", json={"status": "READY"})

        # Room can now start
        r_room_state = c_host.get(f"/party/{code}")
        self.assertTrue(r_room_state.get_json()["can_start"])

        # Host starts movie
        r_start = c_host.post(f"/party/{code}/start")
        self.assertEqual(r_start.status_code, 200)
        self.assertEqual(r_start.get_json()["status"], "STARTED")

        # After STARTED, new participants cannot join (Bug 19)
        c_late = app.app.test_client()
        r_late = c_late.post("/party/join", json={"party_code": code, "display_name": "LateViewer"})
        self.assertEqual(r_late.status_code, 400)

    # =========================================================
    # SECTION F: PROFILE ISOLATION (JAHNAVI & SEHAJ)
    # =========================================================
    def test_section_f_profile_isolation(self):
        c_jahnavi = app.app.test_client()
        j_email = f"jahnavi_{uuid.uuid4().hex[:6]}@thapar.edu"
        c_jahnavi.post("/signup", json={"name": "Jahnavi", "email": j_email, "password": "password123"})
        c_jahnavi.post("/feedback", json={"movie_id": "1", "movie_title": "Toy Story", "feedback": "like"})
        c_jahnavi.post("/watchlist", json={"movie_id": "10", "movie_title": "GoldenEye"})
        c_jahnavi.post("/preferences", json={"genres": ["Animation", "Romance"], "onboarding_completed": True})

        c_sehaj = app.app.test_client()
        s_email = f"sehaj_{uuid.uuid4().hex[:6]}@example.com"
        c_sehaj.post("/signup", json={"name": "Sehaj", "email": s_email, "password": "password123"})

        # Sehaj profile inspection
        me_s = c_sehaj.get("/me").get_json()["user"]
        self.assertEqual(me_s["name"], "Sehaj")
        self.assertEqual(me_s["email"], s_email)

        # Sehaj has 0 feedback and 0 watchlist from Jahnavi
        self.assertEqual(len(c_sehaj.get("/feedback").get_json()["feedback"]), 0)
        self.assertEqual(len(c_sehaj.get("/watchlist").get_json()["watchlist"]), 0)
        self.assertEqual(c_sehaj.get("/preferences").get_json()["preferences"]["genres"], [])

        # Jahnavi's data is intact and isolated
        fb_j = c_jahnavi.get("/feedback").get_json()["feedback"]
        self.assertEqual(len(fb_j), 1)
        self.assertEqual(fb_j[0]["movie_id"], "1")
        wl_j = c_jahnavi.get("/watchlist").get_json()["watchlist"]
        self.assertEqual(len(wl_j), 1)
        self.assertEqual(wl_j[0]["movie_id"], "10")

    # =========================================================
    # SECTION G: WATCH NOW RESOLUTION
    # =========================================================
    def test_section_g_watch_now(self):
        c = app.app.test_client()
        res = c.get("/watch-url/1")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        self.assertIn("watch_now_url", data)
        self.assertIn("available", data)

        # Never returns generic homepage while claiming it is movie-specific
        if data["watch_now_url"]:
            self.assertNotIn(data["watch_now_url"], [
                "https://www.netflix.com/watch",
                "https://www.hotstar.com/in",
                "https://www.primevideo.com"
            ])


if __name__ == "__main__":
    unittest.main()
