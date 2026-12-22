import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from zoneinfo import ZoneInfo

DB_PATH = Path(__file__).parent / "countdowns.db"
DEFAULT_TIMEZONE = "Asia/Phnom_Penh"


@dataclass
class Countdown:
    id: int
    chat_id: int
    title: str
    target_iso: str
    emoji: str = "🏖️"
    created_iso: str = ""
    notified_7d: int = 0
    notified_1d: int = 0
    notified_1h: int = 0
    notified_1m: int = 0
    notified_0: int = 0


_MIGRATION_COLUMNS = {
    "emoji": "TEXT NOT NULL DEFAULT '🏖️'",
    "created_iso": "TEXT NOT NULL DEFAULT ''",
    "notified_7d": "INTEGER NOT NULL DEFAULT 0",
    "notified_1d": "INTEGER NOT NULL DEFAULT 0",
    "notified_1h": "INTEGER NOT NULL DEFAULT 0",
    "notified_1m": "INTEGER NOT NULL DEFAULT 0",
    "notified_0": "INTEGER NOT NULL DEFAULT 0",
}

VALID_MILESTONE_COLS = frozenset(
    {"notified_7d", "notified_1d", "notified_1h", "notified_1m", "notified_0"}
)


def init_db(db_path: Path = DB_PATH) -> None:
    """Create the countdowns table and migrate any missing columns."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS countdowns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                target_iso TEXT NOT NULL,
                emoji TEXT NOT NULL DEFAULT '🏖️',
                created_iso TEXT NOT NULL DEFAULT '',
                notified_7d INTEGER NOT NULL DEFAULT 0,
                notified_1d INTEGER NOT NULL DEFAULT 0,
                notified_1h INTEGER NOT NULL DEFAULT 0,
                notified_1m INTEGER NOT NULL DEFAULT 0,
                notified_0 INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        existing_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(countdowns)").fetchall()
        }
        for col, col_def in _MIGRATION_COLUMNS.items():
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE countdowns ADD COLUMN {col} {col_def}")
        conn.commit()


def _row_to_countdown(row: tuple) -> Countdown:
    return Countdown(
        id=row[0],
        chat_id=row[1],
        title=row[2],
        target_iso=row[3],
        emoji=row[4] or "🏖️",
        created_iso=row[5] or "",
        notified_7d=row[6],
        notified_1d=row[7],
        notified_1h=row[8],
        notified_1m=row[9],
        notified_0=row[10],
    )


_SELECT_COLS = (
    "id, chat_id, title, target_iso, emoji, created_iso, "
    "notified_7d, notified_1d, notified_1h, notified_1m, notified_0"
)


def add_countdown(
    chat_id: int,
    title: str,
    target_dt: datetime,
    emoji: str = "🏖️",
    created_dt: Optional[datetime] = None,
    db_path: Path = DB_PATH,
) -> int:
    """Insert a new countdown and return its row ID. Rejects duplicates."""
    target_iso = target_dt.isoformat()
    created_iso = (created_dt or datetime.now(target_dt.tzinfo)).isoformat()
    with sqlite3.connect(db_path) as conn:
        dup = conn.execute(
            "SELECT id FROM countdowns WHERE chat_id = ? AND LOWER(title) = LOWER(?) AND target_iso = ?",
            (chat_id, title.strip(), target_iso),
        ).fetchone()
        if dup:
            raise ValueError(
                f"A countdown for '{title}' at that exact time already exists (#{dup[0]})."
            )
        cur = conn.execute(
            "INSERT INTO countdowns (chat_id, title, target_iso, emoji, created_iso) VALUES (?, ?, ?, ?, ?)",
            (chat_id, title.strip(), target_iso, emoji, created_iso),
        )
        conn.commit()
        return cur.lastrowid


def get_countdowns(chat_id: int, db_path: Path = DB_PATH) -> List[Countdown]:
    """Return all countdowns for a given chat, ordered by target time."""
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT {_SELECT_COLS} FROM countdowns WHERE chat_id = ? ORDER BY target_iso ASC",
            (chat_id,),
        ).fetchall()
    return [_row_to_countdown(r) for r in rows]


def get_all_countdowns(db_path: Path = DB_PATH) -> List[Countdown]:
    """Return all countdowns across all chats, ordered by target time."""
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT {_SELECT_COLS} FROM countdowns ORDER BY target_iso ASC"
        ).fetchall()
    return [_row_to_countdown(r) for r in rows]


def get_countdown_by_id(
    countdown_id: int, chat_id: Optional[int] = None, db_path: Path = DB_PATH
) -> Optional[Countdown]:
    """Return a single countdown by ID (optionally scoped to chat_id)."""
    with sqlite3.connect(db_path) as conn:
        if chat_id is not None:
            row = conn.execute(
                f"SELECT {_SELECT_COLS} FROM countdowns WHERE id = ? AND chat_id = ?",
                (countdown_id, chat_id),
            ).fetchone()
        else:
            row = conn.execute(
                f"SELECT {_SELECT_COLS} FROM countdowns WHERE id = ?",
                (countdown_id,),
            ).fetchone()
    return _row_to_countdown(row) if row else None


def update_countdown(
    chat_id: int,
    countdown_id: int,
    title: Optional[str] = None,
    target_dt: Optional[datetime] = None,
    emoji: Optional[str] = None,
    db_path: Path = DB_PATH,
) -> bool:
    """Update title, target_dt, and/or emoji for a countdown. Returns True if updated."""
    fields = []
    params: list = []
    if title is not None:
        fields.append("title = ?")
        params.append(title.strip())
    if target_dt is not None:
        fields.append("target_iso = ?")
        params.append(target_dt.isoformat())
        for col in VALID_MILESTONE_COLS:
            fields.append(f"{col} = 0")
    if emoji is not None:
        fields.append("emoji = ?")
        params.append(emoji)

    if not fields:
        return False

    params.extend([countdown_id, chat_id])
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            f"UPDATE countdowns SET {', '.join(fields)} WHERE id = ? AND chat_id = ?",
            params,
        )
        conn.commit()
        return cur.rowcount > 0


def mark_notified(
    countdown_id: int, milestone_col: str, db_path: Path = DB_PATH
) -> None:
    """Mark a milestone notification column as sent (1)."""
    if milestone_col not in VALID_MILESTONE_COLS:
        raise ValueError(f"Invalid milestone column: {milestone_col}")
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            f"UPDATE countdowns SET {milestone_col} = 1 WHERE id = ?",
            (countdown_id,),
        )
        conn.commit()


def get_all_chat_ids(db_path: Path = DB_PATH) -> List[int]:
    """Return distinct chat IDs that have at least one countdown."""
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT DISTINCT chat_id FROM countdowns").fetchall()
    return [row[0] for row in rows]


def remove_countdown(
    chat_id: int, countdown_id: int, db_path: Path = DB_PATH
) -> bool:
    """Delete a countdown by ID for a specific chat. Returns True if deleted."""
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            "DELETE FROM countdowns WHERE id = ? AND chat_id = ?",
            (countdown_id, chat_id),
        )
        conn.commit()
        return cur.rowcount > 0


def get_remaining_parts(
    target_iso: str, now: datetime
) -> Optional[tuple[int, int, int, int]]:
    """Return (days, hours, minutes, seconds) remaining, or None if target has passed."""
    target = datetime.fromisoformat(target_iso)
    if target.tzinfo is None and now.tzinfo is not None:
        target = target.replace(tzinfo=now.tzinfo)
    diff = target - now
    total_seconds = int(diff.total_seconds())
    if total_seconds <= 0:
        return None

    days, rem = divmod(total_seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    return days, hours, minutes, seconds


def compute_progress(created_iso: str, target_iso: str, now: datetime) -> float:
    """Return completion percentage (0.0 to 100.0) between created_iso and target_iso."""
    target = datetime.fromisoformat(target_iso)
    if target.tzinfo is None and now.tzinfo is not None:
        target = target.replace(tzinfo=now.tzinfo)
    if now >= target:
        return 100.0
    if not created_iso:
        return 0.0
    created = datetime.fromisoformat(created_iso)
    if created.tzinfo is None and now.tzinfo is not None:
        created = created.replace(tzinfo=now.tzinfo)
    total = (target - created).total_seconds()
    if total <= 0:
        return 100.0
    elapsed = (now - created).total_seconds()
    return max(0.0, min(100.0, (elapsed / total) * 100.0))


def format_remaining(target_iso: str, now: datetime) -> Optional[str]:
    """Return formatted 'Xd XXh XXm XXs' string, or None if target has passed."""
    parts = get_remaining_parts(target_iso, now)
    if parts is None:
        return None
    days, hours, minutes, seconds = parts
    if days > 0:
        return f"{days}d {hours:02d}h {minutes:02d}m {seconds:02d}s"
    return f"{hours:02d}h {minutes:02d}m {seconds:02d}s"


def _looks_like_emoji(token: str) -> bool:
    """Heuristic: short non-ASCII token without digits/colons/hyphens."""
    if not token or len(token) > 8:
        return False
    return any(ord(ch) > 127 for ch in token)


def parse_target_datetime(
    args: List[str], tz: ZoneInfo
) -> tuple[datetime, str, str]:
    """Parse `/add YYYY-MM-DD [HH:MM] [emoji] <title>` arguments.

    Returns (target_dt, title, emoji). Raises ValueError on invalid input.
    """
    if len(args) < 2:
        raise ValueError("Usage: /add YYYY-MM-DD [HH:MM] [emoji] <event title>")

    date_str = args[0]
    idx = 1
    time_str = "00:00"
    if idx < len(args) and ":" in args[idx]:
        time_str = args[idx]
        idx += 1

    emoji = "🏖️"
    if idx < len(args) and _looks_like_emoji(args[idx]) and idx + 1 < len(args):
        emoji = args[idx]
        idx += 1

    title = " ".join(args[idx:]).strip()
    if not title:
        raise ValueError("Please provide an event title.")

    naive_dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
    return naive_dt.replace(tzinfo=tz), title, emoji
