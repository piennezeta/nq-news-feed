"""Abstract base class for all news sources."""
import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)


class BaseSource:
    """
    All sources inherit from this. They must implement fetch() which returns
    a list of normalized item dicts ready to insert into the DB.
    """

    name: str = "unknown"
    status: str = "STARTING"   # OK | ERROR | DEGRADED | RATE_LIMITED | STARTING
    last_fetch: Optional[datetime] = None
    last_error: str = ""
    items_today: int = 0
    _backoff: float = 0.0      # seconds to wait before next attempt
    _max_backoff: float = 300.0

    async def fetch(self) -> list[dict]:
        """
        Fetch and return normalized items. Must never raise — catches internally.
        Returns list of dicts with keys:
            guid, source_name, title, url, published_at (ISO UTC string), raw_content
        """
        raise NotImplementedError

    def _ok(self):
        self.status = "OK"
        self.last_fetch = datetime.now(timezone.utc)
        self.last_error = ""
        self._backoff = 0.0

    def _error(self, msg: str, degraded: bool = False):
        self.status = "DEGRADED" if degraded else "ERROR"
        self.last_error = str(msg)[:200]
        self._backoff = min(self._backoff * 2 if self._backoff else 30.0, self._max_backoff)
        logger.warning("[%s] %s — backoff %.0fs", self.name, msg, self._backoff)

    def _rate_limited(self, wait: float = 60.0):
        self.status = "RATE_LIMITED"
        self.last_error = "Rate limited"
        self._backoff = wait
        logger.warning("[%s] Rate limited — waiting %.0fs", self.name, wait)

    source_url: str = ""   # URL to open when clicking the source name

    def to_status_dict(self) -> dict:
        return {
            "name": self.name,
            "status": self.status,
            "last_fetch": self.last_fetch.strftime("%H:%M:%S") if self.last_fetch else "never",
            "last_error": self.last_error,
            "items_today": self.items_today,
            "url": self.source_url,
        }

    @staticmethod
    def _utcnow_str() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @staticmethod
    def _ts_to_iso(ts) -> str:
        """Convert a Unix timestamp or time.struct_time to ISO UTC string."""
        import time as _time
        if ts is None:
            return BaseSource._utcnow_str()
        if isinstance(ts, (int, float)):
            return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if isinstance(ts, _time.struct_time):
            try:
                return datetime(*ts[:6], tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                return BaseSource._utcnow_str()
        return BaseSource._utcnow_str()
