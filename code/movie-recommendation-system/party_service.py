"""
Party Mode Shared Playback, Real-Time Synchronisation & Room Interaction Service.
Server-authoritative playback state, drift management, modular source validation,
in-room chat, and ephemeral emoji reactions.
"""

import html
import json
import logging
import queue
import re
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# Strict domain allowlist for embedded video providers
APPROVED_EMBED_DOMAINS = {
    "www.youtube.com",
    "www.youtube-nocookie.com",
    "archive.org",
    "ia800108.us.archive.org",
    "ia900108.us.archive.org",
    "ia600108.us.archive.org"
}

# Approved emoji set for safe, ephemeral reactions
APPROVED_EMOJIS = {
    "❤️", "😂", "😮", "👏", "🔥", "🍿", "🎉", "👍", "👀", "💯"
}

# Drift thresholds (in seconds)
DRIFT_TOLERANCE_SECONDS = 1.5   # Under 1.5s: tolerate without correction
DRIFT_MODERATE_SECONDS = 4.0    # 1.5s to 4.0s: gentle rate adjust if supported, else seek
# Over 4.0s: authoritative seek

# Rate limits
MAX_CHAT_LENGTH = 500
CHAT_RATE_WINDOW = 3.0          # seconds
CHAT_MAX_PER_WINDOW = 5
REACTION_RATE_WINDOW = 5.0      # seconds
REACTION_MAX_PER_WINDOW = 5


def utc_now():
    """Return timezone-naive UTC timestamp for consistent SQLite storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _row_to_dict(row, cols):
    """Safely convert sqlite3.Row, dict, or tuple to dict."""
    if not row:
        return None
    if isinstance(row, dict):
        return dict(row)
    if hasattr(row, "keys"):
        return dict(row)
    return dict(zip(cols, row))


class UserRateLimiter:
    """Thread-safe per-user sliding window rate limiter."""
    def __init__(self, window_seconds: float, max_actions: int):
        self.window_seconds = window_seconds
        self.max_actions = max_actions
        self.user_timestamps = {}
        self.lock = threading.Lock()

    def is_allowed(self, user_key: str) -> bool:
        now = time.time()
        with self.lock:
            timestamps = self.user_timestamps.get(user_key, [])
            cutoff = now - self.window_seconds
            timestamps = [t for t in timestamps if t > cutoff]
            if len(timestamps) >= self.max_actions:
                self.user_timestamps[user_key] = timestamps
                return False
            timestamps.append(now)
            self.user_timestamps[user_key] = timestamps
            return True


chat_rate_limiter = UserRateLimiter(CHAT_RATE_WINDOW, CHAT_MAX_PER_WINDOW)
reaction_rate_limiter = UserRateLimiter(REACTION_RATE_WINDOW, REACTION_MAX_PER_WINDOW)


class RoomEventManager:
    """
    In-memory pub/sub manager for real-time room events (SSE and fast sync).
    Maintains active subscriber queues and recent ephemeral reaction buffers.
    """
    def __init__(self):
        self.room_subscribers = {}  # room_code -> set of queue.Queue
        self.recent_reactions = {}  # room_code -> list of dict
        self.lock = threading.Lock()

    def subscribe(self, room_code: str) -> queue.Queue:
        q = queue.Queue(maxsize=100)
        with self.lock:
            if room_code not in self.room_subscribers:
                self.room_subscribers[room_code] = set()
            self.room_subscribers[room_code].add(q)
        return q

    def unsubscribe(self, room_code: str, q: queue.Queue):
        with self.lock:
            if room_code in self.room_subscribers:
                self.room_subscribers[room_code].discard(q)
                if not self.room_subscribers[room_code]:
                    del self.room_subscribers[room_code]

    def broadcast(self, room_code: str, event_type: str, data: dict):
        payload = {
            "type": event_type,
            "room_code": room_code,
            "data": data,
            "timestamp": time.time()
        }
        with self.lock:
            subscribers = list(self.room_subscribers.get(room_code, []))

        for q in subscribers:
            try:
                q.put_nowait(payload)
            except queue.Full:
                pass  # Client is slow, drop to prevent memory leak

    def record_reaction(self, room_code: str, reaction: dict):
        with self.lock:
            if room_code not in self.recent_reactions:
                self.recent_reactions[room_code] = []
            buf = self.recent_reactions[room_code]
            buf.append(reaction)
            # Keep only last 25 reactions per room
            if len(buf) > 25:
                self.recent_reactions[room_code] = buf[-25:]

    def get_recent_reactions(self, room_code: str, since_ts: float = 0.0) -> list:
        with self.lock:
            buf = self.recent_reactions.get(room_code, [])
            return [r for r in buf if r.get("timestamp", 0) > since_ts]


event_manager = RoomEventManager()


def validate_embed_url(url: str) -> bool:
    """Validate that an embed URL belongs strictly to an approved domain."""
    if not url:
        return False
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        hostname = (parsed.hostname or "").lower()
        return hostname in APPROVED_EMBED_DOMAINS
    except Exception:
        return False


def get_playable_source_for_movie(conn, movie_id_or_tmdb, conn_owns=False):
    """
    Retrieve an approved, verified playable source from playback_sources table.
    Matches either numeric tmdb_id or string matching movie title.
    Returns None if no verified source exists (clean reporting, zero fake players).
    """
    cursor = conn.cursor() if hasattr(conn, "cursor") else conn
    tmdb_num = None
    try:
        tmdb_num = int(movie_id_or_tmdb)
    except (ValueError, TypeError):
        pass

    src_cols = ["id", "tmdb_id", "provider", "external_id", "title", "canonical_url", "embed_url", "source_type", "license_info", "is_verified", "is_active"]
    source = None
    if tmdb_num is not None:
        row = cursor.execute("""
            SELECT id, tmdb_id, provider, external_id, title, canonical_url,
                   embed_url, source_type, license_info, is_verified, is_active
            FROM playback_sources
            WHERE tmdb_id = ? AND is_verified = 1 AND is_active = 1
            LIMIT 1
        """, (tmdb_num,)).fetchone()
        if row:
            source = _row_to_dict(row, src_cols)

    if not source and isinstance(movie_id_or_tmdb, str):
        row = cursor.execute("""
            SELECT id, tmdb_id, provider, external_id, title, canonical_url,
                   embed_url, source_type, license_info, is_verified, is_active
            FROM playback_sources
            WHERE title LIKE ? AND is_verified = 1 AND is_active = 1
            LIMIT 1
        """, (f"%{movie_id_or_tmdb}%",)).fetchone()
        if row:
            source = _row_to_dict(row, src_cols)

    if source:
        # Strict URL domain validation
        if not validate_embed_url(source.get("embed_url", "")):
            logger.warning(f"Source {source['id']} embed URL rejected by domain allowlist: {source['embed_url']}")
            return None
        return source

    return None


def calculate_expected_position(state: dict, now_ts: float = None) -> float:
    """
    Calculate server-authoritative playback position:
    expected_position = current_position_seconds + (now - server_timestamp) * playback_rate
    When paused, ended, or ready, position remains fixed.
    """
    if not state:
        return 0.0

    current_pos = float(state.get("current_position_seconds") or 0.0)
    status = state.get("playback_status", "PAUSED")
    duration = float(state.get("duration_seconds") or 0.0)

    if status == "PLAYING":
        if now_ts is None:
            now_ts = time.time()
        last_ts = float(state.get("server_timestamp") or now_ts)
        rate = float(state.get("playback_rate") or 1.0)
        elapsed = max(0.0, now_ts - last_ts)
        expected = current_pos + (elapsed * rate)
        if duration > 0 and expected >= duration:
            expected = duration
        return round(max(0.0, expected), 2)

    return round(max(0.0, current_pos), 2)


def get_or_create_playback_state(conn, room_code: str, host_user_id=None, selected_movie_id=None):
    """
    Retrieve or initialize persistent playback state for a party room.
    Integrates verified playable source if available.
    """
    room_code = str(room_code).strip().upper()
    row = conn.execute("""
        SELECT room_code, playback_status, current_position_seconds, duration_seconds,
               playback_rate, media_source_id, host_user_id, state_version,
               updated_at, server_timestamp, last_command, last_command_by
        FROM party_playback_state
        WHERE room_code = ?
    """, (room_code,)).fetchone()

    pb_cols = [
        "room_code", "playback_status", "current_position_seconds", "duration_seconds",
        "playback_rate", "media_source_id", "host_user_id", "state_version",
        "updated_at", "server_timestamp", "last_command", "last_command_by"
    ]
    if row:
        state = _row_to_dict(row, pb_cols)
        state["expected_position"] = calculate_expected_position(state)
        return state

    # Initialize new playback state for this room
    source = None
    if selected_movie_id:
        source = get_playable_source_for_movie(conn, selected_movie_id)

    media_source_id = source["id"] if source else None
    now_ts = time.time()
    now_dt = utc_now().isoformat()

    conn.execute("""
        INSERT INTO party_playback_state (
            room_code, playback_status, current_position_seconds, duration_seconds,
            playback_rate, media_source_id, host_user_id, state_version,
            updated_at, server_timestamp, last_command, last_command_by
        ) VALUES (?, 'PAUSED', 0.0, 0.0, 1.0, ?, ?, 1, ?, ?, 'INIT', 'system')
    """, (room_code, media_source_id, host_user_id, now_dt, now_ts))
    conn.commit()

    return {
        "room_code": room_code,
        "playback_status": "PAUSED",
        "current_position_seconds": 0.0,
        "duration_seconds": 0.0,
        "playback_rate": 1.0,
        "media_source_id": media_source_id,
        "host_user_id": host_user_id,
        "state_version": 1,
        "updated_at": now_dt,
        "server_timestamp": now_ts,
        "last_command": "INIT",
        "last_command_by": "system",
        "expected_position": 0.0
    }


def apply_playback_command(conn, room_code: str, command: str, actor_name: str,
                           actor_user_id=None, is_host: bool = False,
                           params: dict = None, client_state_version: int = None):
    """
    Server-authoritative execution of playback commands (PLAY, PAUSE, SEEK, ENDED, RATE).
    Strictly enforces host authorization, state versioning, and parameter bounds.
    Broadcasts state update to connected room participants.
    """
    if not is_host:
        return False, "Unauthorized: Only the verified room host can control playback.", 403

    room_code = str(room_code).strip().upper()
    command = str(command).strip().upper()
    params = params or {}

    valid_commands = {"PLAY", "PAUSE", "SEEK", "ENDED", "RATE", "SET_SOURCE"}
    if command not in valid_commands:
        return False, f"Invalid playback command '{command}'.", 400

    row = conn.execute("""
        SELECT room_code, playback_status, current_position_seconds, duration_seconds,
               playback_rate, media_source_id, host_user_id, state_version,
               updated_at, server_timestamp
        FROM party_playback_state
        WHERE room_code = ?
    """, (room_code,)).fetchone()

    if not row:
        return False, "Party playback state not found.", 404

    cmd_cols = [
        "room_code", "playback_status", "current_position_seconds", "duration_seconds",
        "playback_rate", "media_source_id", "host_user_id", "state_version",
        "updated_at", "server_timestamp"
    ]
    state = _row_to_dict(row, cmd_cols)
    current_version = state["state_version"]

    # Concurrency and stale command protection
    if client_state_version is not None and client_state_version < current_version:
        return False, f"Stale command rejected: client version {client_state_version} < server version {current_version}.", 409

    now_ts = time.time()
    now_dt = utc_now().isoformat()
    duration = float(state["duration_seconds"] or 0.0)

    # Calculate position before transition
    expected_pos = calculate_expected_position(state, now_ts=now_ts)

    new_status = state["playback_status"]
    new_position = expected_pos
    new_rate = float(state["playback_rate"] or 1.0)
    new_source_id = state["media_source_id"]
    new_duration = duration

    if command == "PLAY":
        new_status = "PLAYING"
        new_position = expected_pos
        if "position" in params:
            try:
                p = float(params["position"])
                if 0 <= p <= (duration if duration > 0 else 86400):
                    new_position = p
            except (ValueError, TypeError):
                pass

    elif command == "PAUSE":
        new_status = "PAUSED"
        new_position = expected_pos
        if "position" in params:
            try:
                p = float(params["position"])
                if 0 <= p <= (duration if duration > 0 else 86400):
                    new_position = p
            except (ValueError, TypeError):
                pass

    elif command == "SEEK":
        if "position" not in params:
            return False, "Seek command requires 'position' parameter in seconds.", 400
        try:
            target_pos = float(params["position"])
        except (ValueError, TypeError):
            return False, "Invalid seek position.", 400

        if target_pos < 0.0:
            return False, "Seek position cannot be negative.", 400
        if duration > 0.0 and target_pos > duration:
            return False, f"Seek position ({target_pos}s) exceeds media duration ({duration}s).", 400

        new_position = target_pos

    elif command == "ENDED":
        new_status = "ENDED"
        new_position = duration if duration > 0 else expected_pos

    elif command == "RATE":
        if "rate" not in params:
            return False, "Rate command requires 'rate' parameter.", 400
        try:
            target_rate = float(params["rate"])
        except (ValueError, TypeError):
            return False, "Invalid rate value.", 400

        if not (0.25 <= target_rate <= 2.0):
            return False, "Playback rate must be between 0.25 and 2.0.", 400

        new_rate = target_rate
        new_position = expected_pos

    elif command == "SET_SOURCE":
        source_id = params.get("source_id")
        if not source_id:
            return False, "source_id is required.", 400
        src_row = conn.execute("SELECT id FROM playback_sources WHERE id = ? AND is_verified = 1", (source_id,)).fetchone()
        if not src_row:
            return False, "Invalid or unverified playback source.", 400
        new_source_id = source_id
        new_position = 0.0
        new_status = "PAUSED"

    if "duration" in params:
        try:
            d = float(params["duration"])
            if d > 0:
                new_duration = d
        except (ValueError, TypeError):
            pass

    next_version = current_version + 1

    conn.execute("""
        UPDATE party_playback_state
        SET playback_status = ?,
            current_position_seconds = ?,
            duration_seconds = ?,
            playback_rate = ?,
            media_source_id = ?,
            state_version = ?,
            updated_at = ?,
            server_timestamp = ?,
            last_command = ?,
            last_command_by = ?
        WHERE room_code = ?
    """, (
        new_status, new_position, new_duration, new_rate, new_source_id,
        next_version, now_dt, now_ts, command, actor_name, room_code
    ))
    conn.commit()

    updated_state = {
        "room_code": room_code,
        "playback_status": new_status,
        "current_position_seconds": new_position,
        "expected_position": new_position,
        "duration_seconds": new_duration,
        "playback_rate": new_rate,
        "media_source_id": new_source_id,
        "state_version": next_version,
        "updated_at": now_dt,
        "server_timestamp": now_ts,
        "last_command": command,
        "last_command_by": actor_name
    }

    # Broadcast updated authoritative state to all participants in this room
    event_manager.broadcast(room_code, "playback_update", updated_state)

    return True, updated_state, 200


def sanitize_chat_message(raw_text: str) -> str:
    """Sanitize and strip dangerous tags/scripts to prevent XSS."""
    if not raw_text:
        return ""
    # Strip leading/trailing whitespaces
    clean = str(raw_text).strip()
    # Limit length
    clean = clean[:MAX_CHAT_LENGTH]
    # HTML escape
    clean = html.escape(clean, quote=True)
    return clean


def post_room_chat_message(conn, room_code: str, sender_name: str, sender_user_id, raw_message: str):
    """
    Validate, sanitize, rate-limit, and persist an in-room chat message.
    Broadcasts message event to room subscribers.
    """
    room_code = str(room_code).strip().upper()
    sender_name = str(sender_name).strip()

    # Rate limiting
    rate_key = f"{room_code}:{sender_user_id or sender_name}"
    if not chat_rate_limiter.is_allowed(rate_key):
        return False, "You are sending messages too quickly. Please slow down.", 429

    sanitized = sanitize_chat_message(raw_message)
    if not sanitized:
        return False, "Message cannot be empty.", 400

    now_dt = utc_now().isoformat()
    cursor = conn.execute("""
        INSERT INTO party_messages (party_code, sender_name, sender_user_id, message_text, created_at)
        VALUES (?, ?, ?, ?, ?)
    """, (room_code, sender_name, sender_user_id, sanitized, now_dt))
    msg_id = cursor.lastrowid
    conn.commit()

    # Auto-prune old messages (retention: keep last 500 messages per room)
    try:
        conn.execute("""
            DELETE FROM party_messages
            WHERE party_code = ? AND id NOT IN (
                SELECT id FROM party_messages
                WHERE party_code = ?
                ORDER BY id DESC
                LIMIT 500
            )
        """, (room_code, room_code))
        conn.commit()
    except Exception:
        pass

    msg_data = {
        "id": msg_id,
        "party_code": room_code,
        "sender_name": sender_name,
        "sender_user_id": sender_user_id,
        "message_text": sanitized,
        "created_at": now_dt
    }

    event_manager.broadcast(room_code, "chat_message", msg_data)
    return True, msg_data, 201


def get_room_chat_history(conn, room_code: str, limit: int = 50, since_id: int = 0):
    """Retrieve recent chat history for a room."""
    room_code = str(room_code).strip().upper()
    limit = min(max(1, limit), 100)

    if since_id > 0:
        rows = conn.execute("""
            SELECT id, party_code, sender_name, sender_user_id, message_text, created_at
            FROM party_messages
            WHERE party_code = ? AND id > ?
            ORDER BY id ASC
            LIMIT ?
        """, (room_code, since_id, limit)).fetchall()
    else:
        rows = conn.execute("""
            SELECT id, party_code, sender_name, sender_user_id, message_text, created_at
            FROM party_messages
            WHERE party_code = ?
            ORDER BY id DESC
            LIMIT ?
        """, (room_code, limit)).fetchall()
        rows = list(reversed(rows))

    msg_cols = ["id", "party_code", "sender_name", "sender_user_id", "message_text", "created_at"]
    return [_row_to_dict(r, msg_cols) for r in rows]


def post_room_reaction(room_code: str, sender_name: str, sender_user_id, emoji: str):
    """
    Validate, rate-limit, and broadcast an approved ephemeral emoji reaction.
    Does not touch playback state.
    """
    room_code = str(room_code).strip().upper()
    sender_name = str(sender_name).strip()
    emoji = str(emoji).strip()

    if emoji not in APPROVED_EMOJIS:
        return False, "Unapproved emoji or reaction payload.", 400

    rate_key = f"{room_code}:{sender_user_id or sender_name}"
    if not reaction_rate_limiter.is_allowed(rate_key):
        return False, "Reactions sent too quickly.", 429

    reaction_data = {
        "room_code": room_code,
        "sender_name": sender_name,
        "emoji": emoji,
        "timestamp": time.time()
    }

    event_manager.record_reaction(room_code, reaction_data)
    event_manager.broadcast(room_code, "emoji_reaction", reaction_data)

    return True, reaction_data, 200


def get_delta_sync(conn, room_code: str, since_version: int = 0, since_msg_id: int = 0, since_reaction_ts: float = 0.0):
    """
    Comprehensive delta sync for room state, chat, reactions, and participants.
    Used for reliable short polling fallback.
    """
    room_code = str(room_code).strip().upper()
    state = get_or_create_playback_state(conn, room_code)
    chat_msgs = get_room_chat_history(conn, room_code, limit=50, since_id=since_msg_id)
    reactions = event_manager.get_recent_reactions(room_code, since_ts=since_reaction_ts)

    # Get playable source info if set
    source_info = None
    if state.get("media_source_id"):
        s_row = conn.execute("""
            SELECT id, tmdb_id, provider, external_id, title, canonical_url,
                   embed_url, source_type, license_info
            FROM playback_sources
            WHERE id = ? AND is_verified = 1
        """, (state["media_source_id"],)).fetchone()
        if s_row:
            src_cols = ["id", "tmdb_id", "provider", "external_id", "title", "canonical_url", "embed_url", "source_type", "license_info"]
            source_info = _row_to_dict(s_row, src_cols)

    return {
        "playback_state": state,
        "playback_source": source_info,
        "messages": chat_msgs,
        "reactions": reactions,
        "server_time": time.time()
    }
