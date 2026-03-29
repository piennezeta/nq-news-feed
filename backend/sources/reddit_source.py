"""Reddit JSON API source — no authentication required for public subreddits."""
import asyncio
import hashlib
import logging
from datetime import datetime, timezone

import aiohttp

from sources.base_source import BaseSource
import config

logger = logging.getLogger(__name__)


class RedditSource(BaseSource):
    """
    Polls multiple subreddits in rotation (one per fetch call) to spread
    requests across the 60 req/min free limit.
    """

    def __init__(self, subreddits: list[str]):
        self.name = "Reddit"
        self.subreddits = subreddits
        self.source_url = "https://www.reddit.com/r/" + (subreddits[0] if subreddits else "")
        self._index = 0
        self.status = "STARTING"
        self.last_fetch = None
        self.last_error = ""
        self.items_today = 0
        self._backoff = 0.0
        self._max_backoff = 300.0
        self._seen_guids: set[str] = set()

    async def fetch(self) -> list[dict]:
        if self._backoff > 0:
            await asyncio.sleep(self._backoff)
            self._backoff = 0.0

        if not self.subreddits:
            return []

        sub = self.subreddits[self._index % len(self.subreddits)]
        self._index += 1

        url = f"https://www.reddit.com/r/{sub}/new.json?limit=25"
        headers = {"User-Agent": config.REDDIT_USER_AGENT}

        try:
            async with aiohttp.ClientSession(headers=headers) as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status == 429:
                        self._rate_limited(60.0)
                        return []
                    if resp.status != 200:
                        self._error(f"HTTP {resp.status}")
                        return []
                    data = await resp.json()
        except asyncio.TimeoutError:
            self._error("Timeout")
            return []
        except Exception as e:
            self._error(str(e))
            return []

        items = []
        try:
            posts = data["data"]["children"]
        except (KeyError, TypeError):
            self._error("Unexpected JSON structure")
            return []

        for post_wrapper in posts:
            post = post_wrapper.get("data", {})
            score = post.get("score", 0)
            num_comments = post.get("num_comments", 0)

            # Skip low-signal posts
            if score < config.REDDIT_MIN_SCORE and num_comments < config.REDDIT_MIN_COMMENTS:
                continue

            post_id = post.get("id", "")
            if not post_id:
                continue

            guid = f"reddit_{post_id}"
            if guid in self._seen_guids:
                continue
            self._seen_guids.add(guid)

            if len(self._seen_guids) > 2000:
                self._seen_guids = set(list(self._seen_guids)[-1000:])

            title = post.get("title", "").strip()
            if not title:
                continue

            url_post = post.get("url") or f"https://reddit.com{post.get('permalink', '')}"
            created_utc = post.get("created_utc")
            published_at = self._ts_to_iso(created_utc)

            selftext = (post.get("selftext") or "")[:300]

            items.append({
                "guid": guid,
                "source_name": f"Reddit/{sub}",
                "title": title,
                "url": url_post,
                "published_at": published_at,
                "raw_content": selftext,
            })

        self._ok()
        self.items_today += len(items)
        if items:
            logger.debug("[Reddit/%s] Got %d new items", sub, len(items))
        return items
