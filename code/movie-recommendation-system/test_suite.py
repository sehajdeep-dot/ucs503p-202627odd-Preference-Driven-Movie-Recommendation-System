import unittest
import json
import uuid
import os
import tempfile
import sqlite3

# ISOLATED TEST DATABASE (Bug 30): Never write tests into real user database
TEST_DB_FILE = tempfile.NamedTemporaryFile(suffix="_test.db", delete=False).name
os.environ["DATABASE_FILE"] = TEST_DB_FILE

import app
from recommender import MovieRecommender

app.app.config["TESTING"] = True
app.app.config["DATABASE_FILE"] = TEST_DB_FILE
app.DATABASE_FILE = TEST_DB_FILE
app.init_database()


class TestPreferenceMovieRecommender(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.client = app.app.test_client()
        cls.engine = app.engine

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(TEST_DB_FILE):
            try:
                os.remove(TEST_DB_FILE)
            except Exception:
                pass

    # =========================================================
    # 1. APPLICATION & BASIC ROUTES
    # =========================================================

    def test_01_home_route(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Preference-Driven Movie Recommendation System", res.data)

    def test_02_genres_route(self):
        res = self.client.get("/genres")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIn("genres", data)
        self.assertIsInstance(data["genres"], list)
        self.assertGreaterEqual(len(data["genres"]), 10)
        self.assertIn("Action", data["genres"])
        self.assertIn("Comedy", data["genres"])

    # =========================================================
    # 2. AUTHENTICATION & SESSION ROUTES
    # =========================================================

    def test_03_auth_flow(self):
        # GET on signup/login redirects to index with query parameter
        r_signup_get = self.client.get("/signup")
        self.assertIn(r_signup_get.status_code, [302, 200])

        r_login_get = self.client.get("/login")
        self.assertIn(r_login_get.status_code, [302, 200])

        # Missing signup parameters
        r_bad_signup = self.client.post("/signup", json={})
        self.assertEqual(r_bad_signup.status_code, 400)

        # Short password
        r_short_pass = self.client.post("/signup", json={
            "name": "Alice",
            "email": "alice@test.com",
            "password": "123"
        })
        self.assertEqual(r_short_pass.status_code, 400)

        # Successful signup
        test_email = f"user_{uuid.uuid4().hex[:8]}@example.com"
        r_signup = self.client.post("/signup", json={
            "name": "Alice Tester",
            "email": test_email,
            "password": "strongpassword123"
        })
        self.assertEqual(r_signup.status_code, 200)
        self.assertTrue(r_signup.get_json()["success"])

        # Check /me while logged in
        r_me = self.client.get("/me")
        self.assertEqual(r_me.status_code, 200)
        self.assertTrue(r_me.get_json()["logged_in"])
        self.assertEqual(r_me.get_json()["user"]["email"], test_email)

        # Duplicate email
        r_dup = self.client.post("/signup", json={
            "name": "Alice Duplicate",
            "email": test_email,
            "password": "strongpassword123"
        })
        self.assertEqual(r_dup.status_code, 409)

        # Logout
        r_logout = self.client.post("/logout")
        self.assertEqual(r_logout.status_code, 200)

        r_me_after = self.client.get("/me")
        self.assertFalse(r_me_after.get_json()["logged_in"])

        # Invalid login
        r_bad_login = self.client.post("/login", json={
            "email": test_email,
            "password": "wrongpassword"
        })
        self.assertEqual(r_bad_login.status_code, 401)

        # Valid login
        r_good_login = self.client.post("/login", json={
            "email": test_email,
            "password": "strongpassword123"
        })
        self.assertEqual(r_good_login.status_code, 200)
        self.assertTrue(r_good_login.get_json()["success"])

    # =========================================================
    # 3. FEEDBACK, WATCH-STARTED, WATCHLIST
    # =========================================================

    def test_04_user_features(self):
        # Create dedicated logged-in client
        c = app.app.test_client()
        email = f"bob_{uuid.uuid4().hex[:8]}@example.com"
        c.post("/signup", json={"name": "Bob", "email": email, "password": "password123"})

        # Feedback POST
        r_fb = c.post("/feedback", json={
            "movie_id": "1",
            "movie_title": "Toy Story (1995)",
            "feedback": "like",
            "tmdb_rating": 8.2
        })
        self.assertEqual(r_fb.status_code, 200)
        self.assertTrue(r_fb.get_json()["success"])

        # Feedback GET
        r_fb_get = c.get("/feedback")
        self.assertEqual(r_fb_get.status_code, 200)
        self.assertEqual(len(r_fb_get.get_json()["feedback"]), 1)

        # Watch started
        r_ws = c.post("/watch-started", json={
            "movie_id": "1",
            "movie_title": "Toy Story (1995)",
            "tmdb_id": "862"
        })
        self.assertEqual(r_ws.status_code, 200)

        # Pending watch GET
        r_pw = c.get("/pending-watch")
        self.assertEqual(r_pw.status_code, 200)
        self.assertIsNotNone(r_pw.get_json()["pending"])

        # Pending watch dismiss
        r_pwd = c.post("/pending-watch/dismiss")
        self.assertEqual(r_pwd.status_code, 200)

        # Watchlist POST
        r_wl_add = c.post("/watchlist", json={
            "movie_id": "1",
            "movie_title": "Toy Story (1995)",
            "tmdb_id": "862"
        })
        self.assertEqual(r_wl_add.status_code, 200)

        # Watchlist GET
        r_wl_get = c.get("/watchlist")
        self.assertEqual(r_wl_get.status_code, 200)
        self.assertEqual(len(r_wl_get.get_json()["watchlist"]), 1)

        # Watchlist DELETE
        r_wl_del = c.delete("/watchlist", json={"movie_id": "1"})
        self.assertEqual(r_wl_del.status_code, 200)

        r_wl_get2 = c.get("/watchlist")
        self.assertEqual(len(r_wl_get2.get_json()["watchlist"]), 0)

    # =========================================================
    # 4. RECOMMENDATION MODES
    # =========================================================

    def test_05_recommendation_modes(self):
        # 1. Familiar Mode (GET)
        r_fam = self.client.get("/recommend?genres=Action,Adventure&mode=familiar&top_n=8")
        self.assertEqual(r_fam.status_code, 200)
        data_fam = r_fam.get_json()
        self.assertEqual(data_fam["mode"], "familiar")
        self.assertEqual(data_fam["count"], 8)
        self.assertEqual(len(data_fam["recommendations"]), 8)

        # Check structure of returned movie
        m0 = data_fam["recommendations"][0]
        self.assertIn("movieId", m0)
        self.assertIn("movie_id", m0)
        self.assertIn("title", m0)
        self.assertIn("genres", m0)
        self.assertIn("streaming_providers", m0)
        self.assertIsInstance(m0["streaming_providers"], list)

        # 2. Discover Mode (POST)
        r_disc = self.client.post("/recommend", json={
            "genres": ["Animation"],
            "mode": "discover",
            "discover_genre": "Animation",
            "top_n": 6
        })
        self.assertEqual(r_disc.status_code, 200)
        data_disc = r_disc.get_json()
        self.assertEqual(data_disc["mode"], "discover")
        self.assertEqual(data_disc["count"], 6)

        # 3. Group Mode (POST)
        r_grp = self.client.post("/recommend", json={
            "genres": ["Comedy", "Sci-Fi", "Action"],
            "mode": "group",
            "top_n": 6
        })
        self.assertEqual(r_grp.status_code, 200)
        data_grp = r_grp.get_json()
        self.assertEqual(data_grp["mode"], "group")
        self.assertEqual(data_grp["count"], 6)

        # 4. Missing genres
        r_bad = self.client.post("/recommend", json={"genres": []})
        self.assertEqual(r_bad.status_code, 400)

    # =========================================================
    # 5. VIBE SEARCH ENDPOINT
    # =========================================================

    def test_06_vibe_search(self):
        r_vibe = self.client.get("/vibe-search?vibe=mind-bending&top_n=5")
        self.assertEqual(r_vibe.status_code, 200)
        data = r_vibe.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["mode"], "discover")
        self.assertIn("inferred_genres", data)
        self.assertEqual(data["count"], 5)

        # POST vibe search
        r_vibe_post = self.client.post("/vibe-search", json={
            "vibe": "heartwarming feel good",
            "top_n": 5
        })
        self.assertEqual(r_vibe_post.status_code, 200)
        self.assertTrue(r_vibe_post.get_json()["success"])

    # =========================================================
    # 6. MOVIE SEARCH & DETAILS
    # =========================================================

    def test_07_movie_search_and_details(self):
        # Movie search
        r_search = self.client.get("/search?q=Toy+Story")
        self.assertEqual(r_search.status_code, 200)
        data = r_search.get_json()
        self.assertTrue(data["success"])
        self.assertGreater(data["count"], 0)

        # Empty search query
        r_empty_search = self.client.get("/search?q=")
        self.assertEqual(r_empty_search.status_code, 200)
        self.assertEqual(r_empty_search.get_json()["count"], 0)

        # Movie details existing
        r_det = self.client.get("/movie-details/1")
        self.assertEqual(r_det.status_code, 200)
        det_data = r_det.get_json()
        self.assertTrue(det_data["success"])
        self.assertEqual(det_data["title"], "Toy Story (1995)")
        self.assertIn("streaming_providers", det_data)

        # Movie details non-existent
        r_not_found = self.client.get("/movie-details/999999999")
        self.assertEqual(r_not_found.status_code, 404)

        # Streaming endpoint
        r_stream = self.client.get("/streaming/862")
        self.assertEqual(r_stream.status_code, 200)
        self.assertIn("providers", r_stream.get_json())

        r_bad_stream = self.client.get("/streaming/non-numeric")
        self.assertEqual(r_bad_stream.status_code, 400)

    # =========================================================
    # 7. OTT PROVIDER FILTERING & NORMALIZATION VERIFICATION
    # =========================================================

    def test_08_ott_provider_matching(self):
        # Test Netflix matching
        self.assertTrue(app.match_ott_provider("Netflix", "Netflix"))
        self.assertTrue(app.match_ott_provider("Netflix basic with Ads", "Netflix"))
        self.assertFalse(app.match_ott_provider("Amazon Prime", "Netflix"))

        # Test Amazon Prime Video matching
        self.assertTrue(app.match_ott_provider("Amazon Prime Video", "Amazon Prime Video"))
        self.assertTrue(app.match_ott_provider("Amazon Prime Video with Ads", "Amazon Prime Video"))
        self.assertTrue(app.match_ott_provider("Prime Video", "Amazon Prime Video"))
        # Exclude Sony Pictures Channel on Amazon
        self.assertFalse(app.match_ott_provider("Sony Pictures Amazon Channel", "Amazon Prime Video"))
        self.assertFalse(app.match_ott_provider("Lionsgate Play Amazon Channel", "Amazon Prime Video"))

        # Test JioHotstar matching
        self.assertTrue(app.match_ott_provider("JioHotstar", "JioHotstar"))
        self.assertTrue(app.match_ott_provider("Hotstar", "JioHotstar"))
        self.assertTrue(app.match_ott_provider("Disney+ Hotstar", "JioHotstar"))
        self.assertTrue(app.match_ott_provider("JioCinema", "JioHotstar"))
        self.assertFalse(app.match_ott_provider("Sony LIV", "JioHotstar"))

        # Test ZEE5 matching
        self.assertTrue(app.match_ott_provider("ZEE5", "ZEE5"))
        self.assertTrue(app.match_ott_provider("Zee5", "ZEE5"))
        self.assertTrue(app.match_ott_provider("Zee 5", "ZEE5"))
        self.assertFalse(app.match_ott_provider("Netflix", "ZEE5"))

        # Test Sony LIV matching
        self.assertTrue(app.match_ott_provider("Sony LIV", "Sony LIV"))
        self.assertTrue(app.match_ott_provider("Sony Liv", "Sony LIV"))
        self.assertTrue(app.match_ott_provider("SonyLiv", "Sony LIV"))
        # Exclude Sony Pictures Amazon Channel
        self.assertFalse(app.match_ott_provider("Sony Pictures Amazon Channel", "Sony LIV"))

        # Test Apple TV matching
        self.assertTrue(app.match_ott_provider("Apple TV", "Apple TV"))
        self.assertTrue(app.match_ott_provider("Apple TV Plus", "Apple TV"))
        self.assertTrue(app.match_ott_provider("Apple TV+", "Apple TV"))

    def test_09_ott_filtering_across_recommendation_modes(self):
        # Mock recommendation set with varied OTT providers
        sample_movies = [
            {
                "movieId": 1,
                "title": "Movie On Netflix",
                "streaming_providers": [{"name": "Netflix", "logo_path": "/net.png"}]
            },
            {
                "movieId": 2,
                "title": "Movie On Prime",
                "streaming_providers": [{"name": "Amazon Prime Video with Ads", "logo_path": "/prime.png"}]
            },
            {
                "movieId": 3,
                "title": "Movie On Hotstar",
                "streaming_providers": [{"name": "JioHotstar", "logo_path": "/hot.png"}]
            },
            {
                "movieId": 4,
                "title": "Movie On ZEE5",
                "streaming_providers": [{"name": "ZEE5", "logo_path": "/zee.png"}]
            },
            {
                "movieId": 5,
                "title": "Movie On Sony LIV",
                "streaming_providers": [{"name": "Sony Liv", "logo_path": "/sony.png"}]
            },
            {
                "movieId": 6,
                "title": "Movie On Apple TV",
                "streaming_providers": [{"name": "Apple TV+", "logo_path": "/apple.png"}]
            },
            {
                "movieId": 7,
                "title": "Multi-platform Movie",
                "streaming_providers": [
                    {"name": "Netflix", "logo_path": "/net.png"},
                    {"name": "Amazon Prime Video", "logo_path": "/prime.png"}
                ]
            },
            {
                "movieId": 8,
                "title": "Unstreamed Movie",
                "streaming_providers": []
            }
        ]

        # 1. All Platforms
        all_res = app.filter_movies_by_ott(sample_movies, "all")
        self.assertEqual(len(all_res), 8)

        # 2. Netflix (should find Movie 1 and Movie 7)
        net_res = app.filter_movies_by_ott(sample_movies, "Netflix")
        self.assertEqual(len(net_res), 2)
        self.assertEqual({m["movieId"] for m in net_res}, {1, 7})

        # 3. Amazon Prime Video (should find Movie 2 and Movie 7)
        prime_res = app.filter_movies_by_ott(sample_movies, "Amazon Prime Video")
        self.assertEqual(len(prime_res), 2)
        self.assertEqual({m["movieId"] for m in prime_res}, {2, 7})

        # 4. JioHotstar (should find Movie 3)
        hot_res = app.filter_movies_by_ott(sample_movies, "JioHotstar")
        self.assertEqual(len(hot_res), 1)
        self.assertEqual(hot_res[0]["movieId"], 3)

        # 5. ZEE5 (should find Movie 4)
        zee_res = app.filter_movies_by_ott(sample_movies, "ZEE5")
        self.assertEqual(len(zee_res), 1)
        self.assertEqual(zee_res[0]["movieId"], 4)

        # 6. Sony LIV (should find Movie 5)
        sony_res = app.filter_movies_by_ott(sample_movies, "Sony LIV")
        self.assertEqual(len(sony_res), 1)
        self.assertEqual(sony_res[0]["movieId"], 5)

        # 7. Apple TV (should find Movie 6)
        apple_res = app.filter_movies_by_ott(sample_movies, "Apple TV")
        self.assertEqual(len(apple_res), 1)
        self.assertEqual(apple_res[0]["movieId"], 6)

        # 8. Non-matching provider returns empty list
        empty_res = app.filter_movies_by_ott(sample_movies, "Hulu")
        self.assertEqual(len(empty_res), 0)

    # =========================================================
    # 8. PREFERENCES & ONBOARDING
    # =========================================================

    def test_10_user_preferences_and_onboarding(self):
        c = app.app.test_client()
        # Unauthenticated access to /preferences should return 401
        res = c.get("/preferences")
        self.assertEqual(res.status_code, 401)

        email = f"test_pref_{uuid.uuid4().hex[:8]}@example.com"
        r_signup = c.post("/signup", json={"name": "Pref User", "email": email, "password": "password123"})
        self.assertEqual(r_signup.status_code, 200)
        self.assertFalse(r_signup.get_json()["user"]["onboarding_completed"])

        # Check /preferences GET initially
        r_pref_get = c.get("/preferences")
        self.assertEqual(r_pref_get.status_code, 200)
        self.assertFalse(r_pref_get.get_json()["onboarding_completed"])
        self.assertEqual(r_pref_get.get_json()["preferences"]["genres"], [])

        # Save preferences
        pref_payload = {
            "genres": ["Action", "Sci-Fi", "Comedy"],
            "languages": ["Hindi", "English"],
            "favourite_movies": [{"movieId": 1, "title": "Toy Story"}],
            "ott_platforms": ["Netflix", "Amazon Prime Video"],
            "moods": ["Feel-good and light"],
            "onboarding_completed": True
        }
        r_pref_post = c.post("/preferences", json=pref_payload)
        self.assertEqual(r_pref_post.status_code, 200)
        self.assertTrue(r_pref_post.get_json()["onboarding_completed"])

        # Check /preferences GET afterwards
        r_pref_get2 = c.get("/preferences")
        self.assertEqual(r_pref_get2.status_code, 200)
        pref_data = r_pref_get2.get_json()["preferences"]
        self.assertEqual(pref_data["genres"], ["Action", "Sci-Fi", "Comedy"])
        self.assertEqual(pref_data["languages"], ["Hindi", "English"])
        self.assertTrue(r_pref_get2.get_json()["onboarding_completed"])

    # =========================================================
    # 9. WATCH PARTY MODE
    # =========================================================

    def test_11_party_mode(self):
        c = app.app.test_client()

        # Bug 31: Creating party without selected movie must fail with HTTP 400
        r_fail = c.post("/party/create", json={
            "party_name": "No Movie Party",
            "host_name": "Sehaj"
        })
        self.assertEqual(r_fail.status_code, 400)
        self.assertIn("movie", r_fail.get_json()["error"].lower())

        # 1. Create party with selected movie
        r_create = c.post("/party/create", json={
            "party_name": "Weekend Movie Bash",
            "host_name": "Sehaj",
            "movie_id": "1",
            "movie_title": "Toy Story",
            "movie_year": "1995"
        })
        self.assertEqual(r_create.status_code, 200)
        data = r_create.get_json()
        self.assertTrue(data["success"])
        party_code = data["party_code"]
        self.assertTrue(party_code.startswith("PARTY-"))
        self.assertEqual(data["party"]["selected_movie"]["title"], "Toy Story")

        # Bug 15: Non-member cannot access private room state
        c_unauth = app.app.test_client()
        r_unauth = c_unauth.get(f"/party/{party_code}")
        self.assertEqual(r_unauth.status_code, 403)

        # 2. Join party with code
        c2 = app.app.test_client()
        r_join = c2.post("/party/join", json={
            "party_code": party_code,
            "display_name": "Jahnavi"
        })
        self.assertEqual(r_join.status_code, 200)
        data_join = r_join.get_json()
        self.assertTrue(data_join["success"])
        self.assertEqual(len(data_join["members"]), 2)

        # 3. Get party details by joined participant
        r_get = c2.get(f"/party/{party_code}")
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(len(r_get.get_json()["participants"]), 2)

        # 4. Check readiness toggle (Bug 16)
        r_ready2 = c2.post(f"/party/{party_code}/ready", json={"status": "READY"})
        self.assertEqual(r_ready2.status_code, 200)
        self.assertEqual(r_ready2.get_json()["ready_status"], "READY")

    # =========================================================
    # 10. MULTI-USER ISOLATION (JAHNAVI & SEHAJ)
    # =========================================================

    def test_12_multi_user_isolation_jahnavi_and_sehaj(self):
        # Client 1: Jahnavi
        c1 = app.app.test_client()
        j_email = f"jahnavi_{uuid.uuid4().hex[:6]}@example.com"
        c1.post("/signup", json={"name": "Jahnavi", "email": j_email, "password": "password123"})
        c1.post("/feedback", json={"movie_id": "1", "movie_title": "Toy Story", "feedback": "like"})
        c1.post("/watchlist", json={"movie_id": "2", "movie_title": "Jumanji"})
        c1.post("/preferences", json={"genres": ["Romance", "Comedy"], "onboarding_completed": True})

        # Client 2: Sehaj
        c2 = app.app.test_client()
        s_email = f"sehaj_{uuid.uuid4().hex[:6]}@example.com"
        c2.post("/signup", json={"name": "Sehaj", "email": s_email, "password": "password123"})

        # Verify Sehaj's profile is isolated
        me_s = c2.get("/me").get_json()
        self.assertEqual(me_s["user"]["name"], "Sehaj")
        self.assertEqual(me_s["user"]["email"], s_email)

        # Verify Sehaj has NO feedback or watchlist from Jahnavi
        fb_s = c2.get("/feedback").get_json()
        self.assertEqual(len(fb_s["feedback"]), 0)

        wl_s = c2.get("/watchlist").get_json()
        self.assertEqual(len(wl_s["watchlist"]), 0)

        pref_s = c2.get("/preferences").get_json()
        self.assertEqual(pref_s["preferences"]["genres"], [])

        # Sehaj adds his own data
        c2.post("/feedback", json={"movie_id": "10", "movie_title": "GoldenEye", "feedback": "like"})
        c2.post("/watchlist", json={"movie_id": "11", "movie_title": "American President"})

        # Verify Jahnavi's data is still strictly hers
        fb_j = c1.get("/feedback").get_json()
        self.assertEqual(len(fb_j["feedback"]), 1)
        self.assertEqual(fb_j["feedback"][0]["movie_id"], "1")

        wl_j = c1.get("/watchlist").get_json()
        self.assertEqual(len(wl_j["watchlist"]), 1)
        self.assertEqual(wl_j["watchlist"][0]["movie_id"], "2")



    def test_13_trending_banner(self):
        c = app.app.test_client()
        res = c.get("/trending-banner")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        movie = data["movie"]
        self.assertIsNotNone(movie)
        self.assertIn("title", movie)
        self.assertIn("watch_now_url", movie)
        self.assertIn(movie["label"], ["TRENDING ACROSS OTT IN INDIA", "POPULAR ACROSS OTT IN INDIA"])

    def test_14_provider_shelves_and_catalogue(self):
        c = app.app.test_client()
        res_shelves = c.get("/provider-shelves")
        self.assertEqual(res_shelves.status_code, 200)
        data = res_shelves.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(len(data["shelves"]), 8)

        # Bug 5 test: Test provider shelves with favourite movies saved as JSON objects
        c_user = app.app.test_client()
        c_user.post("/signup", json={"name": "Object Pref User", "email": f"obj_pref_{uuid.uuid4().hex[:6]}@example.com", "password": "password123"})
        c_user.post("/preferences", json={
            "genres": ["Animation", "Comedy"],
            "favourite_movies": [
                {"movieId": 1, "title": "Toy Story", "poster": "https://example.com/poster.jpg"},
                {"id": 85401, "title": "Super Mario", "poster": ""}
            ],
            "onboarding_completed": True
        })
        res_user_shelves = c_user.get("/provider-shelves")
        self.assertEqual(res_user_shelves.status_code, 200)
        self.assertTrue(res_user_shelves.get_json()["success"])

        # Test catalogue and year filter
        res_cat = c.get("/provider/Netflix/movies?year_range=all&page=1&limit=10")
        self.assertEqual(res_cat.status_code, 200)
        cat_data = res_cat.get_json()
        self.assertTrue(cat_data["success"])
        self.assertGreaterEqual(cat_data["total_count"], 1)

    def test_15_party_start_gating(self):
        c1 = app.app.test_client()
        r_create = c1.post("/party/create", json={
            "party_name": "Gating Test Room",
            "host_name": "Sehaj",
            "movie_id": "1",
            "movie_title": "Toy Story"
        })
        self.assertEqual(r_create.status_code, 200)
        code = r_create.get_json()["party_code"]

        # 1 participant only -> start should fail
        r_start_fail1 = c1.post(f"/party/{code}/start")
        self.assertEqual(r_start_fail1.status_code, 400)

        # 2nd participant joins
        c2 = app.app.test_client()
        r_join = c2.post("/party/join", json={"party_code": code, "display_name": "Jahnavi"})
        self.assertEqual(r_join.status_code, 200)

        # Still not ready -> start should fail
        r_start_fail2 = c1.post(f"/party/{code}/start")
        self.assertEqual(r_start_fail2.status_code, 400)

        # Non-host cannot start (Bug 17)
        r_start_nonhost = c2.post(f"/party/{code}/start")
        self.assertEqual(r_start_nonhost.status_code, 403)

        # Both mark ready
        c1.post(f"/party/{code}/ready", json={"status": "READY"})
        c2.post(f"/party/{code}/ready", json={"status": "READY"})

        # Check room state
        r_get = c1.get(f"/party/{code}")
        self.assertTrue(r_get.get_json()["can_start"])

        # Start now succeeds
        r_start_ok = c1.post(f"/party/{code}/start")
        self.assertEqual(r_start_ok.status_code, 200)
        self.assertEqual(r_start_ok.get_json()["status"], "STARTED")

        # After STARTED, reject new joins (Bug 19)
        c3 = app.app.test_client()
        r_late = c3.post("/party/join", json={"party_code": code, "display_name": "LateGuest"})
        self.assertEqual(r_late.status_code, 400)

    def test_16_search_and_watch_url(self):
        c = app.app.test_client()
        # Search contract verification (Bug 7, 8)
        r_search = c.get("/search?q=Toy%20Story")
        self.assertEqual(r_search.status_code, 200)
        data = r_search.get_json()
        self.assertTrue(data["success"])
        self.assertIn("movies", data)
        self.assertIn("results", data)
        self.assertGreaterEqual(len(data["movies"]), 1)
        m = data["movies"][0]
        self.assertIn("title", m)
        self.assertIn("source", m)

        # Watch URL endpoint verification (Bug 23, 24)
        r_watch = c.get(f"/watch-url/{m.get('movie_id', 1)}")
        self.assertEqual(r_watch.status_code, 200)
        w_data = r_watch.get_json()
        self.assertTrue(w_data["success"])
        self.assertIn("available", w_data)

if __name__ == "__main__":
    unittest.main()
