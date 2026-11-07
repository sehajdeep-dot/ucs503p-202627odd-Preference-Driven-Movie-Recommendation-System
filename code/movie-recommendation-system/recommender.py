import os
import json
import sqlite3
import re
import requests
import pandas as pd
import numpy as np
from sklearn.preprocessing import MultiLabelBinarizer
from sklearn.metrics.pairwise import cosine_similarity


class MovieRecommender:

    def __init__(
        self,
        movies_path,
        ratings_path,
        links_path,
        tmdb_api_key=None,
        db_path=None
    ):

        self.movies_path = movies_path
        self.ratings_path = ratings_path
        self.links_path = links_path
        self.tmdb_api_key = tmdb_api_key
        self.db_path = db_path
        self.enable_tmdb_candidates = True

        self.movies_df = None
        self.mlb = None
        self.genre_matrix = None
        self.tmdb_candidates_df = None
        self.tmdb_genre_matrix = None

        self._load_data()
        self._load_ratings()
        self._load_links()
        self._build_genre_vectors()
        self.load_tmdb_candidates()


    # ---------------------------------------------------------
    # LOAD MOVIE DATA
    # ---------------------------------------------------------

    def _load_data(self):

        self.movies_df = pd.read_csv(
            self.movies_path
        )

        self.movies_df = self.movies_df.dropna(
            subset=["title", "genres"]
        ).copy()

        # Remove movies where genres are not available
        self.movies_df = self.movies_df[
            self.movies_df["genres"] != "(no genres listed)"
        ].copy()

        # Convert pipe-separated genres into lists
        self.movies_df["genre_list"] = (
            self.movies_df["genres"].apply(
                lambda x: x.split("|")
            )
        )


    # ---------------------------------------------------------
    # LOAD RATINGS
    # ---------------------------------------------------------

    def _load_ratings(self):

        ratings_df = pd.read_csv(
            self.ratings_path
        )

        avg_ratings = (
            ratings_df
            .groupby("movieId")["rating"]
            .mean()
            .reset_index()
            .rename(
                columns={
                    "rating": "avg_rating"
                }
            )
        )

        self.movies_df = self.movies_df.merge(
            avg_ratings,
            on="movieId",
            how="left"
        )

        # If a movie has no rating, use neutral/default rating
        self.movies_df["avg_rating"] = (
            self.movies_df["avg_rating"]
            .fillna(3.0)
        )


    # ---------------------------------------------------------
    # LOAD MOVIELENS -> TMDB LINKS
    # ---------------------------------------------------------

    def _load_links(self):

        links_df = pd.read_csv(
            self.links_path
        )

        # Keep only the columns required by the recommender
        links_df = links_df[
            ["movieId", "tmdbId"]
        ].copy()

        self.movies_df = self.movies_df.merge(
            links_df,
            on="movieId",
            how="left"
        )


    # ---------------------------------------------------------
    # BUILD GENRE VECTORS
    # ---------------------------------------------------------

    def _build_genre_vectors(self):

        self.mlb = MultiLabelBinarizer()

        self.genre_matrix = (
            self.mlb.fit_transform(
                self.movies_df["genre_list"]
            )
        )


    # ---------------------------------------------------------
    # LOAD DYNAMIC TMDB CANDIDATES FROM SQLITE
    # ---------------------------------------------------------

    def load_tmdb_candidates(self, db_path=None):
        target_db = db_path or self.db_path or os.getenv("DATABASE_FILE")
        if not target_db:
            data_dir = os.path.dirname(self.movies_path)
            target_db = os.path.join(data_dir, "movie_users.db")

        if not os.path.exists(target_db):
            self.tmdb_candidates_df = pd.DataFrame()
            self.tmdb_genre_matrix = None
            return

        try:
            conn = sqlite3.connect(target_db, timeout=10.0)
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT tmdb_id, title, original_title, overview, release_date,
                       genres_json, poster_path, backdrop_path, tmdb_rating,
                       vote_count, popularity, runtime
                FROM movies
                WHERE movie_lens_id IS NULL AND is_active = 1
            """).fetchall()
            conn.close()

            records = []
            for r in rows:
                g_list = []
                if r["genres_json"]:
                    try:
                        g_list = json.loads(r["genres_json"])
                        if not isinstance(g_list, list):
                            g_list = []
                    except Exception:
                        g_list = []

                # Filter valid genres belonging to the fitted vocabulary
                valid_genres = [g for g in g_list if self.mlb is not None and g in self.mlb.classes_]
                if not valid_genres:
                    continue

                tmdb_rating = float(r["tmdb_rating"]) if r["tmdb_rating"] is not None else None
                # Consistent mathematical normalization: 0-10 scale maps to 0.0-1.0 (matching MovieLens 0-5 scale)
                rating_score = (tmdb_rating / 10.0) if tmdb_rating is not None else 0.5

                records.append({
                    "tmdbId": int(r["tmdb_id"]),
                    "tmdb_id": int(r["tmdb_id"]),
                    "movieId": None,
                    "title": r["title"],
                    "original_title": r["original_title"] or r["title"],
                    "overview": r["overview"],
                    "release_date": r["release_date"] or "",
                    "poster_path": r["poster_path"],
                    "backdrop_path": r["backdrop_path"],
                    "tmdb_rating": tmdb_rating,
                    "vote_count": int(r["vote_count"] or 0),
                    "popularity": float(r["popularity"] or 0.0),
                    "runtime": r["runtime"],
                    "genre_list": valid_genres,
                    "genres": "|".join(valid_genres),
                    "rating_score": rating_score
                })

            self.tmdb_candidates_df = pd.DataFrame(records)
            if not self.tmdb_candidates_df.empty and self.mlb is not None:
                self.tmdb_genre_matrix = self.mlb.transform(self.tmdb_candidates_df["genre_list"])
            else:
                self.tmdb_genre_matrix = None
        except Exception:
            self.tmdb_candidates_df = pd.DataFrame()
            self.tmdb_genre_matrix = None


    # ---------------------------------------------------------
    # GET AVAILABLE GENRES
    # ---------------------------------------------------------

    def get_available_genres(self):

        return list(
            self.mlb.classes_
        )


    # ---------------------------------------------------------
    # BUILD USER GENRE VECTOR
    # ---------------------------------------------------------

    def _build_user_vector(
        self,
        selected_genres
    ):

        return self.mlb.transform(
            [selected_genres]
        )


    # ---------------------------------------------------------
    # DEPTH SCORE
    #
    # How much of a movie's genres match the user's preferences.
    # ---------------------------------------------------------

    def _compute_depth_scores(
        self,
        selected_genres
    ):

        selected_set = set(
            selected_genres
        )

        def calculate_depth(
            movie_genres
        ):

            movie_set = set(
                movie_genres
            )

            if not movie_set:
                return 0.0

            matched = movie_set.intersection(
                selected_set
            )

            return len(matched) / len(
                movie_set
            )

        return self.movies_df[
            "genre_list"
        ].apply(
            calculate_depth
        )


    # ---------------------------------------------------------
    # BREADTH SCORE
    #
    # How much of the user's selected preference is represented
    # in the movie.
    # ---------------------------------------------------------

    def _compute_breadth_scores(
        self,
        selected_genres
    ):

        selected_set = set(
            selected_genres
        )

        if not selected_set:

            return pd.Series(
                0.0,
                index=self.movies_df.index
            )

        def calculate_breadth(
            movie_genres
        ):

            movie_set = set(
                movie_genres
            )

            matched = movie_set.intersection(
                selected_set
            )

            return len(matched) / len(
                selected_set
            )

        return self.movies_df[
            "genre_list"
        ].apply(
            calculate_breadth
        )


    # ---------------------------------------------------------
    # NORMALIZE RATING
    # ---------------------------------------------------------

    def _rating_score(self):

        return (
            self.movies_df["avg_rating"]
            / 5.0
        )


    # ---------------------------------------------------------
    # GET MOVIE BY ID
    # ---------------------------------------------------------

    def get_movie_by_id(self, movie_id):
        try:
            mid = int(movie_id)
        except (ValueError, TypeError):
            mid = None

        if mid is not None:
            matches = self.movies_df[self.movies_df["movieId"] == mid]
            if not matches.empty:
                movie = matches.iloc[0]
                tmdb_id = movie.get("tmdbId")
                if pd.isna(tmdb_id):
                    tmdb_id = None
                else:
                    try:
                        tmdb_id = int(tmdb_id)
                    except (ValueError, TypeError):
                        tmdb_id = None

                return {
                    "movieId": int(movie["movieId"]),
                    "movie_id": str(int(movie["movieId"])),
                    "title": movie["title"],
                    "genres": movie["genres"],
                    "match_score": 1.0,
                    "breadth_score": 1.0,
                    "depth_score": 1.0,
                    "rating": round(float(movie["avg_rating"]), 2),
                    "tmdbId": tmdb_id,
                    "tmdb_id": tmdb_id,
                    "source": "movielens",
                    "matched_genres": movie["genre_list"],
                    "extra_genres": [],
                    "explanation": f"MovieLens rating: {float(movie['avg_rating']):.1f}/5",
                    "poster": None,
                    "poster_url": None,
                    "overview": None,
                    "tmdb_rating": None,
                    "tmdb_url": None,
                    "streaming_providers": []
                }

        # Check dynamic TMDB candidate pool by tmdb:<id> or raw tmdb_id
        if self.tmdb_candidates_df is not None and not self.tmdb_candidates_df.empty:
            raw_id = str(movie_id).strip()
            if raw_id.startswith("tmdb:"):
                raw_id = raw_id.split(":", 1)[1]
            try:
                t_search = int(raw_id)
                tmdb_matches = self.tmdb_candidates_df[self.tmdb_candidates_df["tmdb_id"] == t_search]
                if not tmdb_matches.empty:
                    m = tmdb_matches.iloc[0]
                    t_val = m["tmdb_rating"]
                    if pd.isna(t_val):
                        t_val = None
                    else:
                        t_val = round(float(t_val), 1)
                    return {
                        "movieId": None,
                        "movie_id": f"tmdb:{t_search}",
                        "title": m["title"],
                        "genres": m["genres"],
                        "match_score": 1.0,
                        "breadth_score": 1.0,
                        "depth_score": 1.0,
                        "rating": None,
                        "tmdb_rating": t_val,
                        "tmdbId": t_search,
                        "tmdb_id": t_search,
                        "source": "tmdb",
                        "matched_genres": m["genre_list"],
                        "extra_genres": [],
                        "explanation": f"TMDB rating: {t_val:.1f}/10 (New TMDB candidate)" if t_val is not None else "New TMDB candidate (unrated)",
                        "poster": m.get("poster_path"),
                        "poster_url": m.get("poster_path"),
                        "overview": m.get("overview"),
                        "tmdb_url": f"https://www.themoviedb.org/movie/{t_search}",
                        "streaming_providers": []
                    }
            except Exception:
                pass

        return None


    # ---------------------------------------------------------
    # SEARCH MOVIES
    # ---------------------------------------------------------

    def search_movies(self, query, limit=20):
        if not query or not str(query).strip():
            return []

        q = str(query).strip().lower()
        matches = self.movies_df[
            self.movies_df["title"].str.lower().str.contains(re.escape(q), na=False)
        ]

        results = []
        for _, movie in matches.head(limit).iterrows():
            mid = int(movie["movieId"])
            tmdb_id = movie.get("tmdbId")
            if pd.isna(tmdb_id):
                tmdb_id = None
            else:
                try:
                    tmdb_id = int(tmdb_id)
                except (ValueError, TypeError):
                    tmdb_id = None

            results.append({
                "movieId": mid,
                "movie_id": str(mid),
                "title": movie["title"],
                "genres": movie["genres"],
                "match_score": 1.0,
                "breadth_score": 1.0,
                "depth_score": 1.0,
                "rating": round(float(movie["avg_rating"]), 2),
                "tmdbId": tmdb_id,
                "tmdb_id": tmdb_id,
                "matched_genres": movie["genre_list"],
                "extra_genres": [],
                "explanation": f"MovieLens rating: {float(movie['avg_rating']):.1f}/5",
                "poster": None,
                "poster_url": None,
                "overview": None,
                "tmdb_rating": None,
                "tmdb_url": None,
                "streaming_providers": []
            })

        return results


    # ---------------------------------------------------------
    # RECOMMEND BY VIBE
    # ---------------------------------------------------------

    def recommend_by_vibe(self, vibe, top_n=20, include_tmdb_candidates=None):
        if not vibe or not str(vibe).strip():
            vibe = "feel good"

        vibe_lower = str(vibe).lower().strip()

        vibe_to_genres = {
            "action": ["Action", "Adventure", "Thriller"],
            "adrenaline": ["Action", "Adventure", "Thriller"],
            "cozy": ["Comedy", "Romance", "Drama"],
            "heartwarming": ["Comedy", "Romance", "Drama", "Animation"],
            "feel good": ["Comedy", "Romance", "Drama", "Animation"],
            "mind-bending": ["Sci-Fi", "Mystery", "Thriller"],
            "dark": ["Crime", "Film-Noir", "Drama", "Mystery"],
            "gritty": ["Crime", "Drama", "Thriller"],
            "spooky": ["Horror", "Mystery", "Thriller"],
            "scary": ["Horror", "Thriller"],
            "funny": ["Comedy"],
            "laugh": ["Comedy"],
            "romantic": ["Romance", "Drama"],
            "love": ["Romance"],
            "space": ["Sci-Fi", "Adventure"],
            "fantasy": ["Fantasy", "Adventure"],
            "mystery": ["Mystery", "Crime"],
            "family": ["Children", "Animation", "Comedy"],
            "kids": ["Children", "Animation"],
            "tearjerker": ["Drama", "Romance"],
            "intense": ["Thriller", "Action", "Crime"]
        }

        matched_genres = []
        for keyword, glist in vibe_to_genres.items():
            if keyword in vibe_lower:
                for g in glist:
                    if g not in matched_genres and g in self.mlb.classes_:
                        matched_genres.append(g)

        if not matched_genres:
            for g in self.mlb.classes_:
                if g.lower() in vibe_lower and g not in matched_genres:
                    matched_genres.append(g)

        if not matched_genres:
            matched_genres = ["Drama", "Comedy", "Adventure"]

        recommendations = self.recommend(
            selected_genres=matched_genres,
            mode="discover",
            top_n=top_n,
            include_tmdb_candidates=include_tmdb_candidates
        )

        return recommendations, matched_genres


    # ---------------------------------------------------------
    # RECOMMEND MOVIES (DUAL POOL: MOVIELENS + TMDB)
    # ---------------------------------------------------------

    def recommend(
        self,
        selected_genres,
        mode="familiar",
        discover_genre=None,
        top_n=20,
        include_tmdb_candidates=None
    ):

        if include_tmdb_candidates is None:
            include_tmdb_candidates = self.enable_tmdb_candidates

        if not selected_genres and discover_genre:
            selected_genres = [discover_genre]

        if not selected_genres:
            return []

        # If TMDB candidates disabled or unavailable, strictly run the original untouched MovieLens algorithm
        if (
            not include_tmdb_candidates
            or self.tmdb_candidates_df is None
            or self.tmdb_candidates_df.empty
            or self.tmdb_genre_matrix is None
        ):
            return self._recommend_legacy(
                selected_genres=selected_genres,
                mode=mode,
                discover_genre=discover_genre,
                top_n=top_n
            )

        # 1. Evaluate MovieLens Candidates (preserving original ranking and scoring logic)
        movielens_recs = self._recommend_legacy(
            selected_genres=selected_genres,
            mode=mode,
            discover_genre=discover_genre,
            top_n=top_n * 2
        )

        # 2. Evaluate TMDB Candidates using the exact same user vector and mathematical formulas
        user_vector = self._build_user_vector(selected_genres)
        cosine_scores = cosine_similarity(user_vector, self.tmdb_genre_matrix)[0]

        selected_set = set(selected_genres)

        def calculate_depth(movie_genres):
            movie_set = set(movie_genres)
            if not movie_set:
                return 0.0
            return len(movie_set.intersection(selected_set)) / len(movie_set)

        def calculate_breadth(movie_genres):
            if not selected_set:
                return 0.0
            return len(set(movie_genres).intersection(selected_set)) / len(selected_set)

        tmdb_df = self.tmdb_candidates_df.copy()
        tmdb_df["similarity"] = cosine_scores
        tmdb_df["depth_score"] = tmdb_df["genre_list"].apply(calculate_depth)
        tmdb_df["breadth_score"] = tmdb_df["genre_list"].apply(calculate_breadth)

        # Discover mode: filter by discover_genre
        if mode == "discover" and discover_genre:
            tmdb_df = tmdb_df[
                tmdb_df["genre_list"].apply(
                    lambda genres: discover_genre.strip() in genres
                )
            ].copy()

        # Compute final score with exact same weights
        if mode == "familiar":
            tmdb_df["final_score"] = (
                0.50 * tmdb_df["similarity"]
                + 0.20 * tmdb_df["breadth_score"]
                + 0.15 * tmdb_df["depth_score"]
                + 0.15 * tmdb_df["rating_score"]
            )
        elif mode == "discover":
            tmdb_df["final_score"] = (
                0.35 * tmdb_df["similarity"]
                + 0.25 * tmdb_df["breadth_score"]
                + 0.10 * tmdb_df["depth_score"]
                + 0.30 * tmdb_df["rating_score"]
            )
        else:
            tmdb_df["final_score"] = (
                0.50 * tmdb_df["similarity"]
                + 0.20 * tmdb_df["breadth_score"]
                + 0.15 * tmdb_df["depth_score"]
                + 0.15 * tmdb_df["rating_score"]
            )

        tmdb_df = tmdb_df[tmdb_df["final_score"] > 0].copy()

        tmdb_recs = []
        for _, movie in tmdb_df.iterrows():
            movie_genres = set(movie["genre_list"])
            matched_genres = sorted(movie_genres.intersection(selected_set))
            extra_genres = sorted(movie_genres.difference(selected_set))

            depth_percentage = round(movie["depth_score"] * 100)
            breadth_percentage = round(movie["breadth_score"] * 100)

            explanation_parts = []
            if matched_genres:
                explanation_parts.append(
                    "Matches your preferred genres: " + ", ".join(matched_genres)
                )

            explanation_parts.append(f"{depth_percentage}% genre depth match")
            explanation_parts.append(f"{breadth_percentage}% preference coverage")

            tmdb_r = movie["tmdb_rating"]
            if pd.isna(tmdb_r):
                tmdb_r = None
            else:
                tmdb_r = round(float(tmdb_r), 1)

            if tmdb_r is not None:
                explanation_parts.append(
                    f"TMDB rating: {tmdb_r:.1f}/10 (New TMDB candidate)"
                )
            else:
                explanation_parts.append("New TMDB candidate (unrated)")

            if extra_genres:
                explanation_parts.append("Also includes: " + ", ".join(extra_genres))

            explanation = " • ".join(explanation_parts)
            t_id = int(movie["tmdb_id"])

            tmdb_recs.append({
                "movieId": None,
                "movie_id": f"tmdb:{t_id}",
                "title": movie["title"],
                "genres": movie["genres"],
                "match_score": round(float(movie["similarity"]), 4),
                "breadth_score": round(float(movie["breadth_score"]), 4),
                "depth_score": round(float(movie["depth_score"]), 4),
                "rating": None,  # Separate and strictly un-fabricated
                "tmdb_rating": tmdb_r,
                "tmdbId": t_id,
                "tmdb_id": t_id,
                "source": "tmdb",
                "matched_genres": matched_genres,
                "extra_genres": extra_genres,
                "explanation": explanation,
                "poster": movie.get("poster_path"),
                "poster_url": movie.get("poster_path"),
                "overview": movie.get("overview"),
                "tmdb_url": f"https://www.themoviedb.org/movie/{t_id}",
                "streaming_providers": [],
                "final_score": float(movie["final_score"]),
                "sort_rating": float(tmdb_r or 5.0) / 2.0
            })

        # Calculate final_score on movielens_recs for consistent global ranking
        for m in movielens_recs:
            m["source"] = "movielens"
            r_val = float(m["rating"] if m.get("rating") is not None else 3.0)
            r_norm = r_val / 5.0
            if mode == "familiar":
                m["final_score"] = 0.50 * m["match_score"] + 0.20 * m["breadth_score"] + 0.15 * m["depth_score"] + 0.15 * r_norm
            elif mode == "discover":
                m["final_score"] = 0.35 * m["match_score"] + 0.25 * m["breadth_score"] + 0.10 * m["depth_score"] + 0.30 * r_norm
            else:
                m["final_score"] = 0.50 * m["match_score"] + 0.20 * m["breadth_score"] + 0.15 * m["depth_score"] + 0.15 * r_norm
            m["sort_rating"] = r_val

        # Merge and deduplicate by canonical tmdb_id (MovieLens record preferred)
        seen_tmdb = set()
        merged = []

        all_candidates = movielens_recs + tmdb_recs
        all_candidates.sort(
            key=lambda x: (
                -x["final_score"],
                -x.get("sort_rating", 0.0),
                x["title"]
            )
        )

        for c in all_candidates:
            t_id = c.get("tmdb_id")
            if t_id and t_id in seen_tmdb:
                continue
            if t_id:
                seen_tmdb.add(t_id)

            c.pop("sort_rating", None)
            merged.append(c)
            if len(merged) >= top_n:
                break

        return merged


    # ---------------------------------------------------------
    # ORIGINAL MOVIELENS RECOMMENDATION ENGINE (LEGACY)
    # ---------------------------------------------------------

    def _recommend_legacy(
        self,
        selected_genres,
        mode="familiar",
        discover_genre=None,
        top_n=20
    ):

        if not selected_genres and discover_genre:
            selected_genres = [discover_genre]

        if not selected_genres:
            return []


        # -----------------------------------------------------
        # USER VECTOR + COSINE SIMILARITY
        # -----------------------------------------------------

        user_vector = (
            self._build_user_vector(
                selected_genres
            )
        )

        cosine_scores = cosine_similarity(
            user_vector,
            self.genre_matrix
        )[0]


        # -----------------------------------------------------
        # DEPTH + BREADTH
        # -----------------------------------------------------

        depth_scores = (
            self._compute_depth_scores(
                selected_genres
            )
        )

        breadth_scores = (
            self._compute_breadth_scores(
                selected_genres
            )
        )


        # -----------------------------------------------------
        # CREATE RESULT DATAFRAME
        # -----------------------------------------------------

        results = self.movies_df.copy()

        results["similarity"] = (
            cosine_scores
        )

        results["depth_score"] = (
            depth_scores
        )

        results["breadth_score"] = (
            breadth_scores
        )

        results["rating_score"] = (
            results["avg_rating"] / 5.0
        )


        # -----------------------------------------------------
        # MODE SELECTION
        # -----------------------------------------------------

        if mode == "familiar":

            results["final_score"] = (
                0.50 * results["similarity"]
                + 0.20 * results["breadth_score"]
                + 0.15 * results["depth_score"]
                + 0.15 * results["rating_score"]
            )


        elif mode == "discover":

            if discover_genre:

                results = results[
                    results["genre_list"].apply(
                        lambda genres:
                            discover_genre.strip() in genres
                    )
                ].copy()

            results["final_score"] = (
                0.35 * results["similarity"]
                + 0.25 * results["breadth_score"]
                + 0.10 * results["depth_score"]
                + 0.30 * results["rating_score"]
            )


        else:

            results["final_score"] = (
                0.50 * results["similarity"]
                + 0.20 * results["breadth_score"]
                + 0.15 * results["depth_score"]
                + 0.15 * results["rating_score"]
            )


        # -----------------------------------------------------
        # REMOVE ZERO-SCORE MOVIES
        # -----------------------------------------------------

        results = results[
            results["final_score"] > 0
        ].copy()


        # -----------------------------------------------------
        # SORT RECOMMENDATIONS
        # -----------------------------------------------------

        results = results.sort_values(
            by=[
                "final_score",
                "avg_rating",
                "title"
            ],
            ascending=[
                False,
                False,
                True
            ]
        )


        # -----------------------------------------------------
        # BUILD RECOMMENDATION OUTPUT
        # -----------------------------------------------------

        recommendations = []

        for _, movie in results.head(
            top_n
        ).iterrows():

            movie_genres = set(
                movie["genre_list"]
            )

            user_genres = set(
                selected_genres
            )

            matched_genres = sorted(
                movie_genres.intersection(
                    user_genres
                )
            )

            extra_genres = sorted(
                movie_genres.difference(
                    user_genres
                )
            )


            # ---------------------------------------------
            # EXPLAINABLE RECOMMENDATION
            # ---------------------------------------------

            explanation_parts = []

            if matched_genres:

                explanation_parts.append(
                    "Matches your preferred genres: "
                    + ", ".join(
                        matched_genres
                    )
                )

            depth_percentage = round(
                movie["depth_score"] * 100
            )

            breadth_percentage = round(
                movie["breadth_score"] * 100
            )

            explanation_parts.append(
                f"{depth_percentage}% genre depth match"
            )

            explanation_parts.append(
                f"{breadth_percentage}% preference coverage"
            )

            explanation_parts.append(
                f"MovieLens rating: "
                f"{movie['avg_rating']:.1f}/5"
            )

            if extra_genres:

                explanation_parts.append(
                    "Also includes: "
                    + ", ".join(
                        extra_genres
                    )
                )

            explanation = " • ".join(
                explanation_parts
            )


            # ---------------------------------------------
            # TMDB ID
            # ---------------------------------------------

            tmdb_id = movie.get(
                "tmdbId"
            )

            if pd.isna(tmdb_id):
                tmdb_id = None
            else:
                try:
                    tmdb_id = int(
                        tmdb_id
                    )
                except (
                    ValueError,
                    TypeError
                ):
                    tmdb_id = None


            # ---------------------------------------------
            # ADD RECOMMENDATION
            # ---------------------------------------------

            mid_int = int(movie["movieId"])

            recommendations.append(
                {
                    "movieId": mid_int,
                    "movie_id": str(mid_int),

                    "title": movie["title"],

                    "genres": movie["genres"],

                    # Similarity information
                    "match_score": round(
                        float(
                            movie["similarity"]
                        ),
                        4
                    ),

                    "breadth_score": round(
                        float(
                            movie["breadth_score"]
                        ),
                        4
                    ),

                    "depth_score": round(
                        float(
                            movie["depth_score"]
                        ),
                        4
                    ),

                    # Rating
                    "rating": round(
                        float(
                            movie["avg_rating"]
                        ),
                        2
                    ),

                    # TMDB mapping
                    "tmdbId": tmdb_id,
                    "tmdb_id": tmdb_id,
                    "source": "movielens",

                    # Explainability
                    "matched_genres":
                        matched_genres,

                    "extra_genres":
                        extra_genres,

                    "explanation":
                        explanation,

                    # Filled/enriched by app.py
                    "poster": None,
                    "poster_url": None,

                    "overview": None,

                    "tmdb_rating": None,

                    "tmdb_url": None,

                    "streaming_providers": []
                }
            )

        return recommendations
