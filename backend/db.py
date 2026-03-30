"""SQLite database operations for NQ News Feed"""
import sqlite3
import hashlib
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional
from contextlib import contextmanager

from config import DB_PATH, NEWS_RETENTION_DAYS

logger = logging.getLogger(__name__)

_SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS news_items (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    guid         TEXT UNIQUE NOT NULL,
    source_name  TEXT NOT NULL,
    title        TEXT NOT NULL,
    url          TEXT,
    published_at TEXT NOT NULL,
    fetched_at   TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    impact       TEXT DEFAULT 'PENDING',
    direction    TEXT,
    explanation  TEXT,
    raw_content  TEXT
);

CREATE INDEX IF NOT EXISTS idx_published ON news_items(published_at DESC);
CREATE INDEX IF NOT EXISTS idx_impact    ON news_items(impact);
CREATE INDEX IF NOT EXISTS idx_source    ON news_items(source_name);
"""


def make_guid(text: str) -> str:
    """SHA-256 hash of a string, truncated to 64 chars."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:64]


@contextmanager
def _get_conn():
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize():
    """Create tables and indexes if they don't exist."""
    with _get_conn() as conn:
        conn.executescript(_SCHEMA)
    logger.info("Database initialized at %s", DB_PATH)


def purge_old_items():
    """Delete items older than NEWS_RETENTION_DAYS."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=NEWS_RETENTION_DAYS)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    with _get_conn() as conn:
        cur = conn.execute("DELETE FROM news_items WHERE published_at < ?", (cutoff,))
        count = cur.rowcount
    if count:
        logger.info("Purged %d items older than %d days", count, NEWS_RETENTION_DAYS)


def insert_item(item: dict) -> bool:
    """
    Insert a news item. Returns True if it was new, False if duplicate.
    Performs GUID-based exact dedup and fuzzy title dedup (last 3 min).
    item must have: guid, source_name, title, published_at
    optional: url, raw_content
    """
    try:
        # Fuzzy dedup: skip if a very similar title was seen in the last 3 minutes
        if find_similar_recent(item["title"], minutes=3):
            logger.debug("Fuzzy dedup: '%s...'", item["title"][:50])
            return False
        with _get_conn() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO news_items
                    (guid, source_name, title, url, published_at, raw_content, impact)
                VALUES (?, ?, ?, ?, ?, ?, 'PENDING')
                """,
                (
                    item["guid"],
                    item["source_name"],
                    item["title"],
                    item.get("url"),
                    item["published_at"],
                    item.get("raw_content"),
                ),
            )
            return cur.rowcount > 0
    except Exception as e:
        logger.error("DB insert_item error: %s", e)
        return False


def insert_items_batch(items: list[dict]) -> list[dict]:
    """Insert multiple items, return only the newly inserted ones."""
    new_items = []
    for item in items:
        if insert_item(item):
            new_items.append(item)
    return new_items


def get_pending_items(limit: int = 20, max_age_seconds: int = 300) -> list[dict]:
    """Fetch items with impact=PENDING that are recent enough to classify."""
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=max_age_seconds)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    with _get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, guid, source_name, title, url, published_at
            FROM news_items
            WHERE impact = 'PENDING' AND published_at >= ?
            ORDER BY published_at DESC
            LIMIT ?
            """,
            (cutoff, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def update_classification(
    guid: str,
    impact: str,
    direction: Optional[str] = None,
    explanation: Optional[str] = None,
):
    """Update impact/direction/explanation for a news item."""
    with _get_conn() as conn:
        conn.execute(
            """
            UPDATE news_items
            SET impact=?, direction=?, explanation=?
            WHERE guid=?
            """,
            (impact, direction, explanation, guid),
        )


def mark_items_skip(guids: list[str]):
    """Mark stale pending items as SKIP (too old to classify)."""
    if not guids:
        return
    placeholders = ",".join("?" * len(guids))
    with _get_conn() as conn:
        conn.execute(
            f"UPDATE news_items SET impact='SKIP' WHERE guid IN ({placeholders})",
            guids,
        )


def get_recent_items(hours: int = 8, min_impact: Optional[str] = None) -> list[dict]:
    """Return recent items for the feed, newest first."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    if min_impact:
        impact_filter = {
            "HIGH": ("HIGH",),
            "MEDIUM": ("HIGH", "MEDIUM"),
            "LOW": ("HIGH", "MEDIUM", "LOW"),
        }.get(min_impact, ("HIGH", "MEDIUM", "LOW"))
        placeholders = ",".join("?" * len(impact_filter))
        with _get_conn() as conn:
            rows = conn.execute(
                f"""
                SELECT id, guid, source_name, title, url, published_at, impact, direction, explanation
                FROM news_items
                WHERE published_at >= ? AND impact IN ({placeholders})
                ORDER BY published_at DESC
                LIMIT 500
                """,
                (cutoff, *impact_filter),
            ).fetchall()
    else:
        with _get_conn() as conn:
            rows = conn.execute(
                """
                SELECT id, guid, source_name, title, url, published_at, impact, direction, explanation
                FROM news_items
                WHERE published_at >= ? AND impact NOT IN ('PENDING', 'SKIP')
                ORDER BY published_at DESC
                LIMIT 500
                """,
                (cutoff,),
            ).fetchall()
    return [dict(r) for r in rows]


def skip_all_pending() -> int:
    """
    Mark all existing PENDING items as SKIP at startup.
    Prevents processing backlog from previous sessions.
    Returns count of items skipped.
    """
    with _get_conn() as conn:
        cur = conn.execute("UPDATE news_items SET impact='SKIP' WHERE impact='PENDING'")
        return cur.rowcount


def get_source_stats() -> dict:
    """Return last fetch stats per source (for status panel)."""
    with _get_conn() as conn:
        rows = conn.execute(
            """
            SELECT source_name,
                   MAX(fetched_at) as last_fetch,
                   COUNT(*) as items_today
            FROM news_items
            WHERE fetched_at >= strftime('%Y-%m-%dT%H:%M:%SZ', datetime('now', '-1 day'))
            GROUP BY source_name
            """,
        ).fetchall()
    return {r["source_name"]: {"last_fetch": r["last_fetch"], "items_today": r["items_today"]} for r in rows}


def get_item_by_guid(guid: str) -> Optional[dict]:
    """Fetch a single item by guid."""
    with _get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM news_items WHERE guid=?", (guid,)
        ).fetchone()
    return dict(row) if row else None


def find_similar_recent(title: str, minutes: int = 3, threshold: float = 0.82) -> bool:
    """
    Return True if a very similar title already exists in the last `minutes` minutes.
    Uses difflib SequenceMatcher — filters with quick_ratio first for performance.
    """
    from difflib import SequenceMatcher
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    with _get_conn() as conn:
        rows = conn.execute(
            "SELECT title FROM news_items WHERE fetched_at >= ? AND impact != 'SKIP'",
            (cutoff,),
        ).fetchall()
    t_lower = title.lower()
    for row in rows:
        existing = row["title"].lower()
        # quick_ratio is an upper bound — skip if it can't possibly reach threshold
        if SequenceMatcher(None, t_lower, existing).quick_ratio() < threshold * 0.8:
            continue
        if SequenceMatcher(None, t_lower, existing).ratio() >= threshold:
            return True
    return False


def get_sentiment_last_hour() -> dict:
    """Return BULLISH/BEARISH/NEUTRAL counts from HIGH items in the last 60 minutes."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    with _get_conn() as conn:
        rows = conn.execute(
            """
            SELECT direction, COUNT(*) as cnt
            FROM news_items
            WHERE impact = 'HIGH' AND published_at >= ?
            GROUP BY direction
            """,
            (cutoff,),
        ).fetchall()
    counts = {"BULLISH": 0, "BEARISH": 0, "NEUTRAL": 0}
    for row in rows:
        d = row["direction"]
        if d in counts:
            counts[d] = row["cnt"]
    counts["total"] = sum(counts.values())
    return counts
