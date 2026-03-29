"""RSS/Atom feed source using feedparser with ETag/Last-Modified caching."""
import asyncio
import hashlib
import logging
import feedparser
from concurrent.futures import ThreadPoolExecutor

from sources.base_source import BaseSource

logger = logging.getLogger(__name__)
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="rss")


class RSSSource(BaseSource):
    def __init__(self, name: str, url: str, homepage: str = ""):
        self.name = f"RSS:{name}"
        self.display_name = name
        self.url = url
        self.source_url = homepage or url
        self.status = "STARTING"
        self.last_fetch = None
        self.last_error = ""
        self.items_today = 0
        self._backoff = 0.0
        self._max_backoff = 300.0
        self._etag: str | None = None
        self._modified: str | None = None
        self._seen_guids: set[str] = set()

    async def fetch(self) -> list[dict]:
        if self._backoff > 0:
            await asyncio.sleep(self._backoff)
            self._backoff = 0.0

        loop = asyncio.get_event_loop()
        try:
            d = await loop.run_in_executor(
                _executor,
                lambda: feedparser.parse(
                    self.url,
                    etag=self._etag,
                    modified=self._modified,
                    agent="NQ-News-Feed/1.0",
                    request_headers={"Accept-Encoding": "gzip"},
                ),
            )
        except Exception as e:
            self._error(str(e))
            return []

        # 304 Not Modified — nothing new
        if getattr(d, "status", 200) == 304:
            self._ok()
            return []

        if getattr(d, "bozo", False) and not d.entries:
            self._error(f"Feed parse error: {getattr(d, 'bozo_exception', 'unknown')}", degraded=True)
            return []

        # Cache conditional GET headers for next request
        self._etag = getattr(d, "etag", None)
        self._modified = getattr(d, "modified", None)

        items = []
        for entry in d.entries:
            title = entry.get("title", "").strip()
            if not title:
                continue

            link = entry.get("link") or entry.get("id") or ""
            guid_raw = link or title
            guid = f"rss_{hashlib.sha256(guid_raw.encode()).hexdigest()[:48]}"

            if guid in self._seen_guids:
                continue
            self._seen_guids.add(guid)

            # Keep seen_guids bounded
            if len(self._seen_guids) > 2000:
                self._seen_guids = set(list(self._seen_guids)[-1000:])

            pub = (
                entry.get("published_parsed")
                or entry.get("updated_parsed")
                or entry.get("created_parsed")
            )
            published_at = self._ts_to_iso(pub)

            summary = entry.get("summary", "") or entry.get("description", "")
            # Strip HTML tags from summary
            import re
            summary = re.sub(r"<[^>]+>", " ", summary).strip()[:500]

            items.append({
                "guid": guid,
                "source_name": self.display_name,
                "title": title,
                "url": link,
                "published_at": published_at,
                "raw_content": summary,
            })

        self._ok()
        self.items_today += len(items)
        if items:
            logger.debug("[%s] Got %d new items", self.name, len(items))
        return items
