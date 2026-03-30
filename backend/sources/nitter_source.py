"""Nitter RSS source with instance rotation and health tracking."""
import asyncio
import hashlib
import logging
import feedparser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sources.base_source import BaseSource

logger = logging.getLogger(__name__)
_executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="nitter")

# Per-instance failure tracking: {url: fail_count}
_instance_failures: dict[str, int] = {}
_instance_retry_after: dict[str, float] = {}

_RETEST_INTERVAL = 600.0  # Re-test failed instances every 10 minutes
_MAX_FAILS_BEFORE_SKIP = 2


class NitterSource(BaseSource):
    """
    Polls a Twitter/X account via Nitter RSS feed.
    Rotates through available Nitter instances on failure.
    """

    def __init__(self, account: str, instances: list[str]):
        self.name = f"Nitter:{account}"
        self.account = account
        self.instances = instances
        self.source_url = f"https://x.com/{account}"
        self._instance_index = 0
        self.status = "STARTING"
        self.last_fetch = None
        self.last_error = ""
        self.items_today = 0
        self._backoff = 0.0
        self._max_backoff = 300.0
        self._seen_guids: set[str] = set()

    def _next_instance(self) -> str | None:
        """Return next available instance, skipping recently-failed ones."""
        import time
        now = time.monotonic()
        tried = 0
        while tried < len(self.instances):
            instance = self.instances[self._instance_index % len(self.instances)]
            self._instance_index += 1
            tried += 1

            fail_count = _instance_failures.get(instance, 0)
            retry_after = _instance_retry_after.get(instance, 0.0)

            if fail_count >= _MAX_FAILS_BEFORE_SKIP and now < retry_after:
                continue  # Skip this instance for now
            return instance
        return None

    def _mark_instance_fail(self, instance: str):
        import time
        _instance_failures[instance] = _instance_failures.get(instance, 0) + 1
        _instance_retry_after[instance] = time.monotonic() + _RETEST_INTERVAL

    def _mark_instance_ok(self, instance: str):
        _instance_failures[instance] = 0
        _instance_retry_after[instance] = 0.0

    async def fetch(self) -> list[dict]:
        if self._backoff > 0:
            await asyncio.sleep(self._backoff)
            self._backoff = 0.0

        if not self.instances:
            self.status = "ERROR"
            self.last_error = "No Nitter instances configured"
            return []

        instance = self._next_instance()
        if instance is None:
            self.status = "DEGRADED"
            self.last_error = "All Nitter instances are failing"
            return []

        url = f"{instance}/{self.account}/rss"
        loop = asyncio.get_event_loop()

        try:
            d = await loop.run_in_executor(
                _executor,
                lambda: feedparser.parse(
                    url,
                    request_headers={
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/122.0.0.0 Safari/537.36"
                        ),
                        "Accept": "application/rss+xml, application/xml, text/xml, */*",
                    },
                ),
            )
        except Exception as e:
            self._mark_instance_fail(instance)
            self._error(str(e), degraded=True)
            return []

        status_code = getattr(d, "status", 200)
        if status_code in (404, 403, 401):
            self._mark_instance_fail(instance)
            self._error(f"HTTP {status_code} from {instance}", degraded=True)
            return []

        if getattr(d, "bozo", False) and not d.entries:
            self._mark_instance_fail(instance)
            self._error(f"Parse error from {instance}: {getattr(d, 'bozo_exception', 'unknown')}", degraded=True)
            return []

        self._mark_instance_ok(instance)

        items = []
        for entry in d.entries:
            title = (entry.get("title") or "").strip()
            if not title or title.startswith("RT "):
                continue  # Skip retweets

            link = entry.get("link") or entry.get("id") or ""
            guid = f"nitter_{hashlib.sha256(link.encode()).hexdigest()[:48]}" if link else \
                   f"nitter_{hashlib.sha256(title.encode()).hexdigest()[:48]}"

            if guid in self._seen_guids:
                continue
            self._seen_guids.add(guid)
            if len(self._seen_guids) > 2000:
                self._seen_guids = set(list(self._seen_guids)[-1000:])

            pub = entry.get("published_parsed") or entry.get("updated_parsed")
            published_at = self._ts_to_iso(pub)

            summary = (entry.get("summary") or "")[:400]
            import re
            summary = re.sub(r"<[^>]+>", " ", summary).strip()

            items.append({
                "guid": guid,
                "source_name": f"@{self.account}",
                "title": title,
                "url": link,
                "published_at": published_at,
                "raw_content": summary,
            })

        self._ok()
        self.items_today += len(items)
        if items:
            logger.debug("[%s] Got %d new items via %s", self.name, len(items), instance)
        return items
