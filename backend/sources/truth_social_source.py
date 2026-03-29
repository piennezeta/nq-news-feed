"""
Truth Social source via Mastodon-compatible public API.
No authentication required for public accounts.
Monitors @realDonaldTrump and other configured accounts.
"""
import asyncio
import logging
import re

import aiohttp

from sources.base_source import BaseSource

logger = logging.getLogger(__name__)

_BASE = "https://truthsocial.com"
_LOOKUP = f"{_BASE}/api/v1/accounts/lookup"
_STATUSES = f"{_BASE}/api/v1/accounts/{{account_id}}/statuses"

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
}

# Cache account_id lookups so we don't re-fetch them every time
_account_id_cache: dict[str, str] = {}


class TruthSocialSource(BaseSource):
    def __init__(self, account: str):
        # account = "realDonaldTrump" (without @)
        self.account = account.lstrip("@")
        self.name = f"TruthSocial:@{self.account}"
        self.source_url = f"https://truthsocial.com/@{self.account}"
        self.status = "STARTING"
        self.last_fetch = None
        self.last_error = ""
        self.items_today = 0
        self._backoff = 0.0
        self._max_backoff = 300.0
        self._account_id: str | None = None
        self._seen_guids: set[str] = set()

    async def _resolve_account_id(self) -> str | None:
        """Resolve @account to numeric account_id via Mastodon lookup API."""
        if self.account in _account_id_cache:
            return _account_id_cache[self.account]
        try:
            async with aiohttp.ClientSession(headers=_HEADERS) as session:
                async with session.get(
                    _LOOKUP,
                    params={"acct": self.account},
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    if resp.status != 200:
                        logger.warning("[%s] Account lookup HTTP %d", self.name, resp.status)
                        return None
                    data = await resp.json()
                    account_id = data.get("id")
                    if account_id:
                        _account_id_cache[self.account] = str(account_id)
                        logger.info("[%s] Resolved account_id=%s", self.name, account_id)
                        return str(account_id)
        except Exception as e:
            logger.warning("[%s] Account lookup error: %s", self.name, e)
        return None

    async def fetch(self) -> list[dict]:
        if self._backoff > 0:
            await asyncio.sleep(self._backoff)
            self._backoff = 0.0

        # Resolve account ID if not cached
        if not self._account_id:
            self._account_id = await self._resolve_account_id()
            if not self._account_id:
                self._error("Could not resolve account ID", degraded=True)
                return []

        url = _STATUSES.format(account_id=self._account_id)
        params = {"limit": 20, "exclude_replies": "true", "exclude_reblogs": "true"}

        try:
            async with aiohttp.ClientSession(headers=_HEADERS) as session:
                async with session.get(
                    url, params=params, timeout=aiohttp.ClientTimeout(total=10)
                ) as resp:
                    if resp.status == 429:
                        self._rate_limited(120.0)
                        return []
                    if resp.status == 404:
                        self._error("Account not found")
                        return []
                    if resp.status != 200:
                        self._error(f"HTTP {resp.status}")
                        return []
                    posts = await resp.json()
        except asyncio.TimeoutError:
            self._error("Timeout")
            return []
        except Exception as e:
            self._error(str(e))
            return []

        if not isinstance(posts, list):
            self._error("Unexpected response format")
            return []

        items = []
        for post in posts:
            post_id = post.get("id", "")
            if not post_id:
                continue

            guid = f"truth_{self.account}_{post_id}"
            if guid in self._seen_guids:
                continue
            self._seen_guids.add(guid)

            if len(self._seen_guids) > 1000:
                self._seen_guids = set(list(self._seen_guids)[-500:])

            # Strip HTML from content
            content = post.get("content", "")
            content = re.sub(r"<[^>]+>", " ", content)
            content = re.sub(r"\s+", " ", content).strip()

            if not content:
                continue

            # Truncate for title (first 200 chars)
            title = content[:200] + ("..." if len(content) > 200 else "")

            published_at = post.get("created_at", "")
            if published_at:
                # Truth Social returns ISO8601 with Z suffix
                published_at = published_at.replace("T", "T").replace("+00:00", "Z")
                if not published_at.endswith("Z"):
                    published_at = published_at[:19] + "Z"
            else:
                published_at = self._utcnow_str()

            post_url = post.get("url") or f"{_BASE}/@{self.account}/{post_id}"

            items.append({
                "guid": guid,
                "source_name": f"@{self.account} (Truth)",
                "title": title,
                "url": post_url,
                "published_at": published_at,
                "raw_content": content,
            })

        self._ok()
        self.items_today += len(items)
        if items:
            logger.debug("[%s] Got %d new posts", self.name, len(items))
        return items
