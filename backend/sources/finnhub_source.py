"""Finnhub REST API source — free tier, 60 req/min."""
import asyncio
import logging

import aiohttp

from sources.base_source import BaseSource
import config

logger = logging.getLogger(__name__)


class FinnhubSource(BaseSource):
    """
    Polls Finnhub news API across multiple categories in rotation.
    Free tier: 60 req/min — we stay well under that.
    """

    def __init__(self, api_key: str, categories: list[str] = None):
        self.name = "Finnhub"
        self.api_key = api_key
        self.source_url = "https://finnhub.io/dashboard"
        self.categories = categories or config.FINNHUB_CATEGORIES
        self._cat_index = 0
        self.status = "STARTING"
        self.last_fetch = None
        self.last_error = ""
        self.items_today = 0
        self._backoff = 0.0
        self._max_backoff = 300.0
        self._seen_guids: set[str] = set()

    async def fetch(self) -> list[dict]:
        if not self.api_key:
            self.status = "ERROR"
            self.last_error = "No API key — set FINNHUB_API_KEY in .env"
            return []

        if self._backoff > 0:
            await asyncio.sleep(self._backoff)
            self._backoff = 0.0

        category = self.categories[self._cat_index % len(self.categories)]
        self._cat_index += 1

        url = "https://finnhub.io/api/v1/news"
        params = {"category": category, "token": self.api_key}

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    url, params=params, timeout=aiohttp.ClientTimeout(total=10)
                ) as resp:
                    if resp.status == 429:
                        self._rate_limited(60.0)
                        return []
                    if resp.status == 401:
                        self.status = "ERROR"
                        self.last_error = "Invalid API key"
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

        if not isinstance(data, list):
            self._error("Unexpected JSON format")
            return []

        items = []
        for article in data:
            article_id = str(article.get("id", ""))
            if not article_id:
                continue

            guid = f"finnhub_{article_id}"
            if guid in self._seen_guids:
                continue
            self._seen_guids.add(guid)

            if len(self._seen_guids) > 2000:
                self._seen_guids = set(list(self._seen_guids)[-1000:])

            headline = article.get("headline", "").strip()
            if not headline:
                continue

            published_at = self._ts_to_iso(article.get("datetime"))
            summary = (article.get("summary") or "")[:400]

            items.append({
                "guid": guid,
                "source_name": f"Finnhub/{category}",
                "title": headline,
                "url": article.get("url", ""),
                "published_at": published_at,
                "raw_content": summary,
            })

        self._ok()
        self.items_today += len(items)
        if items:
            logger.debug("[Finnhub/%s] Got %d new items", category, len(items))
        return items
