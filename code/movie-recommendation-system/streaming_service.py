"""
Streaming Availability Tracking Service for Preference-Driven Movie Recommendation System.
Integrates TMDB Watch Providers and Watchmode API for India ('IN') region with:
- Normalized two-table schema (streaming_title_checks, streaming_availability)
- Conservative, configurable rate limiting honoring HTTP 429 Retry-After
- Watchmode API credit awareness (2 credits per alias check, monthly quota protection)
- Separate provider identity tracking (canonical key, TMDB ID, Watchmode source ID)
- Strict separation of subscription vs. transactional rental/purchase tiers
- Source-aware reconciliation protecting positive availability against partial API failures
- Independent expiry and retry tracking for TMDB vs. Watchmode
- Clean representation of unavailable movies without misleading dummy provider records
- Total decoupling: movies are never deleted from catalogue when unavailable on OTT
"""

import os
import re
import time
import json
import ssl
import urllib.request
import urllib.parse
import urllib.error
import sqlite3
from datetime import datetime, timedelta, timezone
import threading

def utc_now():
    """Return naive UTC datetime matching SQLite timestamp conventions without deprecation warning."""
    return datetime.now(timezone.utc).replace(tzinfo=None)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")

# Environment & Credentials
TMDB_API_TOKEN = os.getenv("TMDB_API_TOKEN", "")
WATCHMODE_API_KEY = os.getenv("WATCHMODE_API_KEY", "")

TMDB_BASE_URL = "https://api.themoviedb.org/3"
WATCHMODE_BASE_URL = "https://api.watchmode.com/v1"
TMDB_IMAGE_BASE_URL = "https://image.tmdb.org/t/p/w92"

# Rate Limiting & Quota Constants
TMDB_RATE_LIMIT_RPS = float(os.getenv("TMDB_RATE_LIMIT_RPS", "15.0"))
WATCHMODE_RATE_LIMIT_RPS = float(os.getenv("WATCHMODE_RATE_LIMIT_RPS", "1.0"))
WATCHMODE_MONTHLY_CREDIT_CAP = int(os.getenv("WATCHMODE_MONTHLY_CREDIT_CAP", "900"))
WATCHMODE_ALIAS_CREDIT_COST = 2

# Expiry / TTL Constants
TTL_AVAILABLE_DAYS = 7
TTL_UNAVAILABLE_HOURS = 48
TTL_FAILED_BASE_MINUTES = 15

# Standard secure TLS context
SSL_CONTEXT = ssl.create_default_context()


# =====================================================================
# 1. CANONICAL OTT PROVIDER REGISTRY (INDIA REGION)
# =====================================================================

CANONICAL_PROVIDERS = {
    "netflix": {
        "canonical_id": "netflix",
        "name": "Netflix",
        "tmdb_id": 8,
        "watchmode_id": 203,
        "base_url": "https://www.netflix.com/watch",
        "aliases": ["netflix"]
    },
    "prime_video": {
        "canonical_id": "prime_video",
        "name": "Amazon Prime Video",
        "tmdb_id": 119,
        "watchmode_id": 26,
        "base_url": "https://www.primevideo.com",
        "aliases": ["amazon prime video", "prime video", "amazon video", "amazon"]
    },
    "jiohotstar": {
        "canonical_id": "jiohotstar",
        "name": "JioHotstar",
        "tmdb_id": 122,
        "watchmode_id": 386,
        "base_url": "https://www.hotstar.com/in",
        "aliases": ["hotstar", "disney+ hotstar", "disney plus hotstar", "jiohotstar", "jio hotstar"]
    },
    "zee5": {
        "canonical_id": "zee5",
        "name": "ZEE5",
        "tmdb_id": 232,
        "watchmode_id": 418,
        "base_url": "https://www.zee5.com/movies",
        "aliases": ["zee5", "zee 5"]
    },
    "sonyliv": {
        "canonical_id": "sonyliv",
        "name": "SonyLIV",
        "tmdb_id": 237,
        "watchmode_id": 421,
        "base_url": "https://www.sonyliv.com/movies",
        "aliases": ["sonyliv", "sony liv"]
    },
    "amazon_mx_player": {
        "canonical_id": "amazon_mx_player",
        "name": "Amazon MX Player",
        "tmdb_id": 532,
        "watchmode_id": 433,
        "base_url": "https://www.mxplayer.in/movie",
        "aliases": ["mx player", "amazon mx player", "mxplayer"]
    },
    "apple_tv_plus": {
        "canonical_id": "apple_tv_plus",
        "name": "Apple TV+",
        "tmdb_id": 350,
        "watchmode_id": 371,
        "base_url": "https://tv.apple.com/in",
        "aliases": ["apple tv plus", "apple tv+", "apple tv"]
    },
    "aha": {
        "canonical_id": "aha",
        "name": "aha",
        "tmdb_id": 533,
        "watchmode_id": 436,
        "base_url": "https://www.aha.video/movies",
        "aliases": ["aha", "aha video"]
    },
    "youtube": {
        "canonical_id": "youtube",
        "name": "YouTube",
        "tmdb_id": 192,
        "watchmode_id": 368,
        "base_url": "https://www.youtube.com",
        "aliases": ["youtube", "google play movies", "google play"]
    },
    "lionsgate_play": {
        "canonical_id": "lionsgate_play",
        "name": "Lionsgate Play",
        "tmdb_id": 561,
        "watchmode_id": 444,
        "base_url": "https://lionsgateplay.com",
        "aliases": ["lionsgate play", "lionsgate"]
    }
}


def normalize_provider(name=None, tmdb_id=None, wm_id=None):
    """
    Deterministically map provider metadata to a canonical provider dictionary.
    Matches primarily on provider ID if known, falling back to alias matches.
    """
    if tmdb_id is not None:
        try:
            t_int = int(tmdb_id)
            for c_id, prov in CANONICAL_PROVIDERS.items():
                if prov["tmdb_id"] == t_int:
                    return prov
        except (ValueError, TypeError):
            pass

    if wm_id is not None:
        try:
            w_int = int(wm_id)
            for c_id, prov in CANONICAL_PROVIDERS.items():
                if prov["watchmode_id"] == w_int:
                    return prov
        except (ValueError, TypeError):
            pass

    if name:
        clean_name = re.sub(r"[^a-z0-9]", "", str(name).lower())
        for c_id, prov in CANONICAL_PROVIDERS.items():
            for alias in prov["aliases"]:
                clean_alias = re.sub(r"[^a-z0-9]", "", alias.lower())
                if clean_name == clean_alias or clean_alias in clean_name:
                    return prov

        # Dynamic fallback for unlisted legal providers (e.g. Discovery+, Hoichoi, Sun NXT)
        clean_slug = re.sub(r"[^a-z0-9_]", "", str(name).lower().replace(" ", "_"))
        return {
            "canonical_id": clean_slug or "other_provider",
            "name": str(name).strip(),
            "tmdb_id": None,
            "watchmode_id": None,
            "base_url": None,
            "aliases": [str(name).strip().lower()]
        }

    return None


def normalize_availability_type(raw_type):
    """
    Normalize raw availability tiers to one of:
    - 'subscription' (SVOD flatrate)
    - 'free' (AVOD / completely free)
    - 'ads' (Ad-supported streaming)
    - 'rent' (TVOD transactional rental)
    - 'buy' (EST transactional purchase)
    """
    t = str(raw_type or "").strip().lower()
    if t in ("flatrate", "sub", "subscription"):
        return "subscription"
    if t in ("free",):
        return "free"
    if t in ("ads", "ad-supported", "avod"):
        return "ads"
    if t in ("rent", "tvod"):
        return "rent"
    if t in ("buy", "est", "purchase"):
        return "buy"
    return "subscription"


# =====================================================================
# 2. TOKEN-BUCKET RATE LIMITER WITH RETRY-AFTER HONORING
# =====================================================================

class RateLimiter:
    """Thread-safe Token Bucket Rate Limiter with Retry-After support."""
    def __init__(self, rate_rps=10.0, capacity=20.0):
        self.rate = float(rate_rps)
        self.capacity = float(capacity)
        self.tokens = float(capacity)
        self.last_update = time.time()
        self.lock = threading.Lock()
        self.retry_after_until = 0.0

    def set_retry_after(self, delay_seconds):
        with self.lock:
            self.retry_after_until = max(self.retry_after_until, time.time() + float(delay_seconds))

    def acquire(self):
        with self.lock:
            now = time.time()
            if now < self.retry_after_until:
                sleep_needed = self.retry_after_until - now
                time.sleep(sleep_needed)
                now = time.time()

            elapsed = now - self.last_update
            self.last_update = now
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)

            if self.tokens < 1.0:
                sleep_time = (1.0 - self.tokens) / self.rate
                time.sleep(sleep_time)
                self.tokens = 0.0
            else:
                self.tokens -= 1.0


# Module-level singletons
TMDB_LIMITER = RateLimiter(rate_rps=TMDB_RATE_LIMIT_RPS, capacity=20.0)
WATCHMODE_LIMITER = RateLimiter(rate_rps=WATCHMODE_RATE_LIMIT_RPS, capacity=2.0)


# =====================================================================
# 3. STREAMING AVAILABILITY SERVICE
# =====================================================================

class StreamingAvailabilityService:
    def __init__(self, db_path=None, tmdb_token=None, watchmode_key=None):
        if db_path is None:
            env_db = os.getenv("DATABASE_FILE")
            self.db_path = env_db if env_db else os.path.join(DATA_DIR, "movie_users.db")
        else:
            self.db_path = db_path

        self.tmdb_token = tmdb_token if tmdb_token is not None else TMDB_API_TOKEN
        self.watchmode_key = watchmode_key if watchmode_key is not None else WATCHMODE_API_KEY
        
        self.watchmode_quota_exhausted = False
        self._in_flight_checks = set()
        self._in_flight_lock = threading.Lock()

    def get_db(self):
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    # -----------------------------------------------------------------
    # CACHE & FRESHNESS INSPECTION
    # -----------------------------------------------------------------

    def get_title_check(self, tmdb_id, region="IN"):
        """Fetch title-level check tracking record for (tmdb_id, region)."""
        conn = self.get_db()
        try:
            row = conn.execute("""
                SELECT * FROM streaming_title_checks
                WHERE tmdb_id = ? AND region = ?
            """, (int(tmdb_id), region)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_cached_providers(self, tmdb_id, region="IN"):
        """Fetch all verified streaming provider rows for (tmdb_id, region)."""
        conn = self.get_db()
        try:
            rows = conn.execute("""
                SELECT * FROM streaming_availability
                WHERE tmdb_id = ? AND region = ?
                ORDER BY 
                    CASE availability_type
                        WHEN 'subscription' THEN 1
                        WHEN 'free' THEN 2
                        WHEN 'ads' THEN 3
                        WHEN 'rent' THEN 4
                        WHEN 'buy' THEN 5
                        ELSE 6
                    END,
                    provider_name ASC
            """, (int(tmdb_id), region)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def is_fresh(self, timestamp_str):
        """Check if a timestamp string is in the future."""
        if not timestamp_str:
            return False
        try:
            # Handles 'YYYY-MM-DD HH:MM:SS' or ISO formats
            ts_clean = str(timestamp_str).replace("T", " ").split(".")[0]
            exp = datetime.strptime(ts_clean, "%Y-%m-%d %H:%M:%S")
            return exp > utc_now()
        except Exception:
            return False

    def compute_backoff_expiry(self, failure_count):
        """Exponential backoff for retry: 15m -> 1h -> 4h."""
        fc = max(1, int(failure_count or 1))
        if fc == 1:
            delta = timedelta(minutes=TTL_FAILED_BASE_MINUTES)
        elif fc == 2:
            delta = timedelta(hours=1)
        else:
            delta = timedelta(hours=4)
        return (utc_now() + delta).strftime("%Y-%m-%d %H:%M:%S")

    # -----------------------------------------------------------------
    # API FETCHERS WITH ERROR AND RETRY-AFTER HANDLING
    # -----------------------------------------------------------------

    def fetch_tmdb_watch_providers(self, tmdb_id, region="IN"):
        """
        Fetch India watch providers from TMDB /movie/{id}/watch/providers.
        Returns tuple: (status, providers_list, error_str)
        status: 'AVAILABLE' | 'UNAVAILABLE' | 'CHECK_FAILED' | 'SKIPPED'
        """
        if not self.tmdb_token:
            return "SKIPPED", [], "TMDB_API_TOKEN not configured"

        TMDB_LIMITER.acquire()
        url = f"{TMDB_BASE_URL}/movie/{int(tmdb_id)}/watch/providers"
        req = urllib.request.Request(url)
        req.add_header("Authorization", f"Bearer {self.tmdb_token}")
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "PreferenceMovieRecommender/4.0")

        try:
            with urllib.request.urlopen(req, timeout=8.0, context=SSL_CONTEXT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                results = data.get("results", {})
                reg_data = results.get(region, {})

                if not reg_data:
                    return "UNAVAILABLE", [], None

                tiers = [
                    ("flatrate", "subscription"),
                    ("free", "free"),
                    ("ads", "ads"),
                    ("rent", "rent"),
                    ("buy", "buy")
                ]

                parsed_providers = []
                for tier_key, av_type in tiers:
                    items = reg_data.get(tier_key, [])
                    for item in items:
                        p_name = item.get("provider_name")
                        p_id = item.get("provider_id")
                        logo_path = item.get("logo_path")
                        logo_url = f"{TMDB_IMAGE_BASE_URL}{logo_path}" if logo_path else None
                        
                        norm = normalize_provider(name=p_name, tmdb_id=p_id)
                        if norm:
                            parsed_providers.append({
                                "canonical_provider_id": norm["canonical_id"],
                                "provider_name": norm["name"],
                                "tmdb_provider_id": p_id,
                                "watchmode_source_id": None,
                                "provider_logo": logo_url,
                                "availability_type": av_type,
                                "web_url": None,
                                "price": None,
                                "currency": "INR",
                                "quality": None,
                                "source": "tmdb"
                            })

                if parsed_providers:
                    return "AVAILABLE", parsed_providers, None
                return "UNAVAILABLE", [], None

        except urllib.error.HTTPError as e:
            if e.code == 429:
                retry_header = e.headers.get("Retry-After")
                delay = float(retry_header) if retry_header and retry_header.isdigit() else 3.0
                TMDB_LIMITER.set_retry_after(delay)
            return "CHECK_FAILED", [], f"HTTP {e.code}: {e.reason}"
        except Exception as e:
            return "CHECK_FAILED", [], str(e)

    def fetch_watchmode_sources(self, tmdb_id, region="IN"):
        """
        Fetch India streaming sources from Watchmode API for movie-{tmdb_id}.
        Consumes 2 credits per request.
        Returns tuple: (status, sources_list, credits_used, error_str)
        status: 'AVAILABLE' | 'UNAVAILABLE' | 'CHECK_FAILED' | 'SKIPPED' | 'QUOTA_EXHAUSTED'
        """
        if not self.watchmode_key:
            return "SKIPPED", [], 0, "WATCHMODE_API_KEY not configured"

        if self.watchmode_quota_exhausted:
            return "QUOTA_EXHAUSTED", [], 0, "Watchmode monthly quota exhausted"

        WATCHMODE_LIMITER.acquire()
        watchmode_id = f"movie-{int(tmdb_id)}"
        encoded_id = urllib.parse.quote(watchmode_id)
        url = f"{WATCHMODE_BASE_URL}/title/{encoded_id}/sources?regions={region}"

        req = urllib.request.Request(url)
        req.add_header("X-API-Key", self.watchmode_key)
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "PreferenceMovieRecommender/4.0")

        try:
            with urllib.request.urlopen(req, timeout=8.0, context=SSL_CONTEXT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                credits_used = WATCHMODE_ALIAS_CREDIT_COST

                if not isinstance(data, list) or len(data) == 0:
                    return "UNAVAILABLE", [], credits_used, None

                parsed_sources = []
                for src in data:
                    s_name = src.get("name")
                    s_id = src.get("source_id")
                    s_type = normalize_availability_type(src.get("type"))
                    web_url = src.get("web_url")
                    price = src.get("price")
                    format_str = src.get("format")

                    norm = normalize_provider(name=s_name, wm_id=s_id)
                    if norm and web_url:
                        parsed_sources.append({
                            "canonical_provider_id": norm["canonical_id"],
                            "provider_name": norm["name"],
                            "tmdb_provider_id": None,
                            "watchmode_source_id": s_id,
                            "provider_logo": None,
                            "availability_type": s_type,
                            "web_url": web_url,
                            "price": float(price) if price is not None else None,
                            "currency": "INR",
                            "quality": format_str,
                            "source": "watchmode"
                        })

                if parsed_sources:
                    return "AVAILABLE", parsed_sources, credits_used, None
                return "UNAVAILABLE", [], credits_used, None

        except urllib.error.HTTPError as e:
            if e.code in (402, 429):
                self.watchmode_quota_exhausted = True
                return "QUOTA_EXHAUSTED", [], 0, f"HTTP {e.code}: Quota exceeded / Payment required"
            return "CHECK_FAILED", [], 0, f"HTTP {e.code}: {e.reason}"
        except Exception as e:
            return "CHECK_FAILED", [], 0, str(e)

    # -----------------------------------------------------------------
    # SOURCE-AWARE RECONCILIATION ENGINE
    # -----------------------------------------------------------------

    def reconcile_and_save(self, tmdb_id, region, tmdb_res, wm_res, existing_check=None):
        """
        Reconcile results according to the source-aware matrix:
        - Never wipe positive availability due to a failure in one source.
        - Deduplicate matching providers into 'reconciled' records.
        - Strictly separate subscription tiers from rental/purchase tiers.
        - Maintain independent retry/expiry tracking for TMDB and Watchmode.
        """
        tmdb_status, tmdb_provs, tmdb_err = tmdb_res
        wm_status, wm_provs, wm_credits, wm_err = wm_res

        now_utc = utc_now()
        now_str = now_utc.strftime("%Y-%m-%d %H:%M:%S")

        fc_tmdb = existing_check.get("tmdb_failure_count", 0) if existing_check else 0
        fc_wm = existing_check.get("watchmode_failure_count", 0) if existing_check else 0

        # 1. Independent TMDB Expiry & Retry calculation
        if tmdb_status == "AVAILABLE":
            tmdb_exp = (now_utc + timedelta(days=TTL_AVAILABLE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
            fc_tmdb = 0
        elif tmdb_status == "UNAVAILABLE":
            tmdb_exp = (now_utc + timedelta(hours=TTL_UNAVAILABLE_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
            fc_tmdb = 0
        elif tmdb_status == "CHECK_FAILED":
            fc_tmdb += 1
            tmdb_exp = self.compute_backoff_expiry(fc_tmdb)
        else: # SKIPPED / retained
            tmdb_exp = existing_check.get("tmdb_expires_at") if existing_check else now_str

        # 2. Independent Watchmode Expiry & Retry calculation
        if wm_status == "AVAILABLE":
            wm_exp = (now_utc + timedelta(days=TTL_AVAILABLE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
            fc_wm = 0
        elif wm_status == "UNAVAILABLE":
            wm_exp = (now_utc + timedelta(hours=TTL_UNAVAILABLE_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
            fc_wm = 0
        elif wm_status in ("CHECK_FAILED", "QUOTA_EXHAUSTED"):
            fc_wm += 1
            wm_exp = self.compute_backoff_expiry(fc_wm)
        else: # SKIPPED / retained
            wm_exp = existing_check.get("watchmode_expires_at") if existing_check else now_str

        # 3. Overall status resolution (Applying approved Matrix)
        disagreement = 0
        if tmdb_status == "AVAILABLE" or wm_status == "AVAILABLE":
            overall_status = "AVAILABLE"
            if tmdb_status in ("UNAVAILABLE",) or wm_status in ("UNAVAILABLE",):
                disagreement = 1
        elif tmdb_status == "UNAVAILABLE" and wm_status == "UNAVAILABLE":
            overall_status = "UNAVAILABLE"
        elif tmdb_status == "UNAVAILABLE" and wm_status in ("CHECK_FAILED", "QUOTA_EXHAUSTED", "SKIPPED"):
            # Critical safeguard: One source saw 0, other failed -> do NOT mark UNAVAILABLE!
            overall_status = "CHECK_FAILED" if wm_status != "SKIPPED" else "UNAVAILABLE"
        elif wm_status == "UNAVAILABLE" and tmdb_status in ("CHECK_FAILED", "SKIPPED"):
            overall_status = "CHECK_FAILED" if tmdb_status != "SKIPPED" else "UNAVAILABLE"
        elif tmdb_status == "CHECK_FAILED" or wm_status == "CHECK_FAILED":
            overall_status = "CHECK_FAILED"
        else:
            overall_status = existing_check.get("overall_status", "UNKNOWN") if existing_check else "UNKNOWN"

        # Overall expires_at is the soonest retry needed (or standard expiry)
        valid_expiries = [exp for exp in (tmdb_exp, wm_exp) if exp]
        overall_expires = min(valid_expiries) if valid_expiries else (now_utc + timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")

        # 4. Merge provider records (Deduplicate per canonical_id + availability_type)
        merged_providers = {}

        # Load existing verified providers if only one source was refreshed
        existing_provs = self.get_cached_providers(tmdb_id, region) if existing_check else []
        for p in existing_provs:
            key = (p["canonical_provider_id"], p["availability_type"])
            merged_providers[key] = p

        # Add / update TMDB discoveries
        if tmdb_status == "AVAILABLE":
            for p in tmdb_provs:
                key = (p["canonical_provider_id"], p["availability_type"])
                if key in merged_providers:
                    # Update logo and tmdb_id on existing record
                    merged_providers[key]["provider_logo"] = p.get("provider_logo") or merged_providers[key].get("provider_logo")
                    merged_providers[key]["tmdb_provider_id"] = p.get("tmdb_provider_id")
                    merged_providers[key]["source"] = "reconciled"
                else:
                    merged_providers[key] = p

        # Add / update Watchmode discoveries
        if wm_status == "AVAILABLE":
            for p in wm_provs:
                key = (p["canonical_provider_id"], p["availability_type"])
                if key in merged_providers:
                    merged_providers[key]["web_url"] = p.get("web_url") or merged_providers[key].get("web_url")
                    merged_providers[key]["watchmode_source_id"] = p.get("watchmode_source_id")
                    merged_providers[key]["price"] = p.get("price")
                    merged_providers[key]["quality"] = p.get("quality")
                    merged_providers[key]["source"] = "reconciled"
                else:
                    merged_providers[key] = p

        # If overall status is confirmed UNAVAILABLE, clear any stale providers
        if overall_status == "UNAVAILABLE":
            merged_providers.clear()

        # 5. Persist to SQLite atomically
        conn = self.get_db()
        try:
            # Upsert streaming_title_checks
            credits_total = (existing_check.get("watchmode_credits_used", 0) if existing_check else 0) + wm_credits
            conn.execute("""
                INSERT INTO streaming_title_checks (
                    tmdb_id, region, overall_status,
                    tmdb_status, tmdb_checked_at, tmdb_expires_at, tmdb_failure_count,
                    watchmode_status, watchmode_checked_at, watchmode_expires_at, watchmode_failure_count,
                    watchmode_credits_used, disagreement, last_checked_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tmdb_id, region) DO UPDATE SET
                    overall_status = excluded.overall_status,
                    tmdb_status = CASE WHEN excluded.tmdb_status != 'SKIPPED' THEN excluded.tmdb_status ELSE streaming_title_checks.tmdb_status END,
                    tmdb_checked_at = CASE WHEN excluded.tmdb_status != 'SKIPPED' THEN excluded.tmdb_checked_at ELSE streaming_title_checks.tmdb_checked_at END,
                    tmdb_expires_at = CASE WHEN excluded.tmdb_status != 'SKIPPED' THEN excluded.tmdb_expires_at ELSE streaming_title_checks.tmdb_expires_at END,
                    tmdb_failure_count = excluded.tmdb_failure_count,
                    watchmode_status = CASE WHEN excluded.watchmode_status != 'SKIPPED' THEN excluded.watchmode_status ELSE streaming_title_checks.watchmode_status END,
                    watchmode_checked_at = CASE WHEN excluded.watchmode_status != 'SKIPPED' THEN excluded.watchmode_checked_at ELSE streaming_title_checks.watchmode_checked_at END,
                    watchmode_expires_at = CASE WHEN excluded.watchmode_status != 'SKIPPED' THEN excluded.watchmode_expires_at ELSE streaming_title_checks.watchmode_expires_at END,
                    watchmode_failure_count = excluded.watchmode_failure_count,
                    watchmode_credits_used = excluded.watchmode_credits_used,
                    disagreement = excluded.disagreement,
                    last_checked_at = excluded.last_checked_at,
                    expires_at = excluded.expires_at
            """, (
                int(tmdb_id), region, overall_status,
                tmdb_status, now_str if tmdb_status != "SKIPPED" else None, tmdb_exp, fc_tmdb,
                wm_status, now_str if wm_status != "SKIPPED" else None, wm_exp, fc_wm,
                credits_total, disagreement, now_str, overall_expires
            ))

            # Update streaming_availability table
            if overall_status == "UNAVAILABLE":
                conn.execute("DELETE FROM streaming_availability WHERE tmdb_id = ? AND region = ?", (int(tmdb_id), region))
            elif merged_providers:
                for (c_id, av_type), prov in merged_providers.items():
                    conn.execute("""
                        INSERT INTO streaming_availability (
                            tmdb_id, region, canonical_provider_id, tmdb_provider_id, watchmode_source_id,
                            provider_name, provider_logo, availability_type, web_url, price, currency,
                            quality, source, last_verified_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(tmdb_id, region, canonical_provider_id, availability_type) DO UPDATE SET
                            tmdb_provider_id = COALESCE(excluded.tmdb_provider_id, streaming_availability.tmdb_provider_id),
                            watchmode_source_id = COALESCE(excluded.watchmode_source_id, streaming_availability.watchmode_source_id),
                            provider_name = excluded.provider_name,
                            provider_logo = COALESCE(excluded.provider_logo, streaming_availability.provider_logo),
                            web_url = COALESCE(excluded.web_url, streaming_availability.web_url),
                            price = COALESCE(excluded.price, streaming_availability.price),
                            currency = excluded.currency,
                            quality = COALESCE(excluded.quality, streaming_availability.quality),
                            source = excluded.source,
                            last_verified_at = excluded.last_verified_at
                    """, (
                        int(tmdb_id), region, c_id, prov.get("tmdb_provider_id"), prov.get("watchmode_source_id"),
                        prov["provider_name"], prov.get("provider_logo"), av_type, prov.get("web_url"),
                        prov.get("price"), prov.get("currency", "INR"), prov.get("quality"),
                        prov.get("source", "tmdb"), now_str
                    ))

            conn.commit()
        finally:
            conn.close()

        return overall_status, list(merged_providers.values())

    # -----------------------------------------------------------------
    # MAIN PUBLIC INTERFACE
    # -----------------------------------------------------------------

    def get_streaming_availability(self, tmdb_id, region="IN", force_refresh=False):
        """
        Primary entrypoint for retrieving streaming availability for a movie in region 'IN'.
        - Checks independent expiry for TMDB and Watchmode.
        - Skips external calls on valid cache hit.
        - Retries only the expired/failed source without re-querying fresh results.
        - Returns dict with overall_status, providers list, and required attribution.
        """
        try:
            tmdb_id = int(tmdb_id)
        except (ValueError, TypeError):
            return {
                "tmdb_id": tmdb_id,
                "region": region,
                "overall_status": "UNKNOWN",
                "providers": [],
                "error": "Invalid TMDB ID"
            }

        # Deduplicate simultaneous concurrent requests for same movie
        lock_key = (tmdb_id, region)
        with self._in_flight_lock:
            if lock_key in self._in_flight_checks:
                # Concurrent request in-flight, return cached state
                check = self.get_title_check(tmdb_id, region)
                providers = self.get_cached_providers(tmdb_id, region)
                return self._format_response(tmdb_id, region, check, providers)
            self._in_flight_checks.add(lock_key)

        try:
            check = self.get_title_check(tmdb_id, region)

            # Freshness evaluation per source
            need_tmdb = force_refresh or check is None or not self.is_fresh(check.get("tmdb_expires_at"))
            need_wm = force_refresh or check is None or not self.is_fresh(check.get("watchmode_expires_at"))

            # If both are fresh, serve from database with ZERO external calls
            if not need_tmdb and not need_wm:
                providers = self.get_cached_providers(tmdb_id, region)
                return self._format_response(tmdb_id, region, check, providers)

            # Query only what is expired or missing
            tmdb_res = self.fetch_tmdb_watch_providers(tmdb_id, region) if need_tmdb else ("SKIPPED", [], None)
            wm_res = self.fetch_watchmode_sources(tmdb_id, region) if need_wm else ("SKIPPED", [], 0, None)

            # Reconcile and save
            overall_status, providers = self.reconcile_and_save(tmdb_id, region, tmdb_res, wm_res, existing_check=check)
            updated_check = self.get_title_check(tmdb_id, region)
            return self._format_response(tmdb_id, region, updated_check, providers)

        finally:
            with self._in_flight_lock:
                self._in_flight_checks.discard(lock_key)

    def _format_response(self, tmdb_id, region, check, providers):
        overall_status = check.get("overall_status", "UNKNOWN") if check else "UNKNOWN"
        return {
            "success": True,
            "tmdb_id": tmdb_id,
            "region": region,
            "overall_status": overall_status,
            "providers_count": len(providers),
            "providers": providers,
            "tmdb_status": check.get("tmdb_status") if check else None,
            "watchmode_status": check.get("watchmode_status") if check else None,
            "last_checked_at": check.get("last_checked_at") if check else None,
            "expires_at": check.get("expires_at") if check else None,
            "disagreement": bool(check.get("disagreement", 0)) if check else False,
            "attribution": "Streaming data powered by Watchmode.com and JustWatch via TMDB."
        }
