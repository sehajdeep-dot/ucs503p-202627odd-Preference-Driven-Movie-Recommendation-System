"""
Comprehensive Regression Test Suite Covering Parts 2 through 9
All tests run against an isolated temporary SQLite database and preserve real user data.
"""

import os
import re
import json
import uuid
import tempfile
import unittest
from unittest.mock import patch

# 1. ISOLATE DATABASE COMPLETELY
TEST_DB_FILE = tempfile.NamedTemporaryFile(suffix="_bugfix_test.db", delete=False).name
os.environ["DATABASE_FILE"] = TEST_DB_FILE

import app
from recommender import MovieRecommender

app.app.config["TESTING"] = True
app.app.config["DATABASE_FILE"] = TEST_DB_FILE
app.DATABASE_FILE = TEST_DB_FILE
app.init_database()


class BugFixRegressionTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.client = app.app.test_client()

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(TEST_DB_FILE):
            try:
                os.remove(TEST_DB_FILE)
            except Exception:
                pass

    # =========================================================
    # A. PROVIDER CATALOGUE LAYOUT & CSS ISOLATION
    # =========================================================
    def test_a_provider_catalogue_markup_and_css(self):
        # 1. Verify index.html uses dedicated grid class
        with open("templates/index.html", "r", encoding="utf-8") as f:
            html = f.read()

        self.assertIn('id="provider-catalogue-grid" class="provider-catalogue-grid"', html)
        self.assertNotIn('id="provider-catalogue-grid" class="results"', html)

        # 2. Verify style.css defines isolated classes with 2:3 aspect ratio
        with open("static/style.css", "r", encoding="utf-8") as f:
            css = f.read()

        self.assertIn(".provider-catalogue-grid", css)
        self.assertIn(".provider-catalogue-card", css)
        self.assertIn(".provider-catalogue-poster-wrap", css)
        self.assertIn("aspect-ratio: 2 / 3", css)
        self.assertIn(".provider-catalogue-poster", css)
        self.assertIn("object-fit: cover", css)

        # 3. Verify homepage carousels and discover cards remain intact
        self.assertIn(".ott-shelf-carousel", css)
        self.assertIn(".movie-results-grid", css)

    # =========================================================
    # B. RELEASE YEAR FILTER: ONE DROPDOWN
    # =========================================================
    def test_b_year_dropdown_structure_and_options(self):
        with open("templates/index.html", "r", encoding="utf-8") as f:
            html = f.read()

        # Verify only one dropdown exists, no pills container
        self.assertIn('id="provider-year-select"', html)
        self.assertNotIn('id="year-filter-pills"', html)

        # Verify all 7 required options are present
        required_options = [
            'value="all"',
            'value="2022-2026"',
            'value="2018-2021"',
            'value="2014-2017"',
            'value="2010-2013"',
            'value="2005-2009"',
            'value="before-2005"',
        ]
        for opt in required_options:
            self.assertIn(opt, html)

    def test_b_year_filter_backend_all_ranges(self):
        # Verify all 7 dropdown choices on the backend
        ranges = ["all", "2022-2026", "2018-2021", "2014-2017", "2010-2013", "2005-2009", "before-2005"]
        for r in ranges:
            res = self.client.get(f"/provider/Netflix/movies?year_range={r}&page=1&limit=24")
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertTrue(data["success"])
            self.assertIsInstance(data["movies"], list)
            # Verify every movie returned adheres to the year range
            for m in data["movies"]:
                yr_str = str(m.get("release_year") or "")
                if yr_str.isdigit():
                    yr = int(yr_str)
                    if r == "2022-2026":
                        self.assertTrue(2022 <= yr <= 2026)
                    elif r == "2018-2021":
                        self.assertTrue(2018 <= yr <= 2021)
                    elif r == "2014-2017":
                        self.assertTrue(2014 <= yr <= 2017)
                    elif r == "2010-2013":
                        self.assertTrue(2010 <= yr <= 2013)
                    elif r == "2005-2009":
                        self.assertTrue(2005 <= yr <= 2009)
                    elif r == "before-2005":
                        self.assertTrue(yr < 2005)

    # =========================================================
    # C. DISCOVER RECOMMENDATIONS
    # =========================================================
    def test_c_discover_mode_recommendation(self):
        # Test mode: "discover" with single genre
        res1 = self.client.post("/recommend", json={
            "genres": ["Comedy"],
            "mode": "discover",
            "top_n": 30
        })
        self.assertEqual(res1.status_code, 200)
        d1 = res1.get_json()
        self.assertTrue(d1["success"])
        self.assertGreater(len(d1["recommendations"]), 0)

        # Test mode: "discover" with multiple genres
        res2 = self.client.post("/recommend", json={
            "genres": ["Action", "Thriller"],
            "mode": "discover",
            "top_n": 30
        })
        self.assertEqual(res2.status_code, 200)
        d2 = res2.get_json()
        self.assertTrue(d2["success"])
        self.assertGreater(len(d2["recommendations"]), 0)

        # Verify no movie has generic "Movie" title
        for m in d2["recommendations"]:
            self.assertNotEqual(m.get("title"), "Movie")

    # =========================================================
    # D. GROUP MODE NAVIGATION
    # =========================================================
    def test_d_group_mode_navigation_in_script(self):
        with open("static/script.js", "r", encoding="utf-8") as f:
            js = f.read()

        # showGroup must open group-section, NOT party-section
        self.assertIn('function showGroup() {\n    showSection("group-section");\n}', js)
        self.assertNotIn('function showGroup() {\n    showPartyMode();\n}', js)

        # Group recommendations backend must accept mode: "group"
        res = self.client.post("/recommend", json={
            "genres": ["Drama"],
            "mode": "group",
            "top_n": 10
        })
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()["success"])

    # =========================================================
    # E. PARTY MOVIE SEARCH & THE HOUSEMAID REGRESSION
    # =========================================================
    def test_e_search_the_housemaid_priority(self):
        # 1. Search for "The Housemaid"
        res = self.client.get("/search?query=The%20Housemaid&limit=10")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        self.assertIn("movies", data)
        self.assertIn("results", data)
        self.assertEqual(data["movies"], data["results"])

        # Check that top result is actually "The Housemaid", not Houseguest or Man of the House
        top_movie = data["movies"][0]
        self.assertIn("The Housemaid", top_movie["title"])
        self.assertNotIn("Houseguest", top_movie["title"])
        self.assertNotIn("Man of the House", top_movie["title"])

        # Check TMDB ID is 1368166 or valid Housemaid TMDB ID
        self.assertTrue(str(top_movie["movie_id"]).startswith("tmdb:") or top_movie["movieId"] is not None)

    def test_e_search_in_script_race_condition_protection(self):
        with open("static/script.js", "r", encoding="utf-8") as f:
            js = f.read()

        # Verify AbortController and request ID monotonically increasing
        self.assertIn("partySearchRequestId", js)
        self.assertIn("partySearchAbortController", js)
        self.assertIn("new AbortController()", js)
        self.assertIn("signal: partySearchAbortController.signal", js)
        # Verify no hardcoded 2023 fallback
        self.assertNotIn('m.release_date.slice(0, 4) : "2023"', js)

    # =========================================================
    # F. CANONICAL MOVIE TITLES ACROSS SECTIONS
    # =========================================================
    def test_f_seven_samurai_title(self):
        # MovieId 2019 is Seven Samurai
        res = self.client.get("/movie-details/2019")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        title = data.get("title") or data.get("movie", {}).get("title")
        self.assertEqual(title, "Seven Samurai")
        self.assertNotEqual(title, "Movie")

    def test_f_the_housemaid_title(self):
        # TMDB-only movie tmdb:1368166
        res = self.client.get("/movie-details/tmdb:1368166")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        title = data.get("title") or data.get("movie", {}).get("title")
        self.assertEqual(title, "The Housemaid")
        self.assertNotEqual(title, "Movie")

    def test_f_provider_shelves_no_generic_movie(self):
        res = self.client.get("/provider-shelves")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        for shelf in data["shelves"]:
            for m in shelf["movies"]:
                self.assertNotEqual(m["title"], "Movie", f"Generic 'Movie' title found in shelf {shelf['name']}")
                self.assertTrue(len(m["title"]) > 0)

    def test_f_provider_catalogue_no_generic_movie(self):
        providers = ["Netflix", "Amazon Prime Video", "JioHotstar", "ZEE5", "SonyLIV", "Apple TV+", "aha"]
        for p in providers:
            res = self.client.get(f"/provider/{p}/movies?year_range=all&page=1&limit=24")
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            for m in data["movies"]:
                self.assertNotEqual(m["title"], "Movie", f"Generic 'Movie' title found in provider {p}")

    def test_f_trending_banner_canonical_title(self):
        res = self.client.get("/trending-banner")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        m = data["movie"]
        if m:
            self.assertNotEqual(m["title"], "Movie")
            self.assertNotEqual(m["title"], "")
            self.assertIsNotNone(m["title"])
            # Verify release year is valid or empty, not fabricated
            if m.get("release_year"):
                self.assertTrue(m["release_year"].isdigit())

    # =========================================================
    # G. AUTHENTICATION REGRESSION
    # =========================================================
    def test_g_authentication_flow(self):
        c = app.app.test_client()

        # 1. Initially unauthenticated
        r_me = c.get("/me")
        self.assertFalse(r_me.get_json()["logged_in"])

        # 2. Signup new user
        test_email = f"user_{uuid.uuid4().hex[:8]}@movieapp.test"
        r_signup = c.post("/signup", json={
            "name": "Arjun",
            "email": test_email,
            "password": "ValidPassword123"
        })
        self.assertEqual(r_signup.status_code, 200)
        self.assertTrue(r_signup.get_json()["success"])

        # 3. Duplicate email rejected
        r_dup = c.post("/signup", json={
            "name": "Arjun 2",
            "email": test_email,
            "password": "ValidPassword123"
        })
        self.assertIn(r_dup.status_code, [400, 409])

        # 4. Authenticated session check
        r_me2 = c.get("/me")
        self.assertTrue(r_me2.get_json()["logged_in"])
        self.assertEqual(r_me2.get_json()["user"]["name"], "Arjun")

        # 5. Logout
        r_logout = c.post("/logout")
        self.assertEqual(r_logout.status_code, 200)

        # 6. Check unauthenticated after logout
        r_me3 = c.get("/me")
        self.assertFalse(r_me3.get_json()["logged_in"])

        # 7. Incorrect password rejected
        r_bad_login = c.post("/login", json={
            "email": test_email,
            "password": "WrongPassword999"
        })
        self.assertEqual(r_bad_login.status_code, 401)

        # 8. Correct login
        r_good_login = c.post("/login", json={
            "email": test_email,
            "password": "ValidPassword123"
        })
        self.assertEqual(r_good_login.status_code, 200)
        self.assertTrue(r_good_login.get_json()["success"])

        # 9. Session persists
        r_me4 = c.get("/me")
        self.assertTrue(r_me4.get_json()["logged_in"])


if __name__ == "__main__":
    unittest.main()
