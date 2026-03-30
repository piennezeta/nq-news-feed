"""
Economic calendar via TradingView's public API.
Replaces Forex Factory scraping which is blocked by Cloudflare.
"""
import asyncio
import logging
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import aiohttp

logger = logging.getLogger(__name__)

_calendar_cache: list[dict] = []
_last_successful_fetch: datetime | None = None

_EASTERN = ZoneInfo("America/New_York")

# TradingView public economic calendar API (used by their free embedded widgets)
_TV_URL = "https://economic-calendar.tradingview.com/events"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Origin": "https://www.tradingview.com",
    "Referer": "https://www.tradingview.com/",
}

# TradingView importance: 1=high, 0=medium, -1=low
_IMPORTANCE_MAP = {1: "High", 0: "Medium", -1: "Low"}


async def fetch_calendar() -> list[dict]:
    """
    Fetch upcoming USD economic events from TradingView public calendar API.
    Returns list of events sorted by time, with minutes_until field.
    """
    global _calendar_cache, _last_successful_fetch

    now = datetime.now(timezone.utc)
    from_dt = now.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    to_dt   = (now + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    params = {
        "from":       from_dt,
        "to":         to_dt,
        "countries":  "US",
        "importance": "1",     # high only
    }

    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(headers=_HEADERS, timeout=timeout) as session:
            async with session.get(_TV_URL, params=params) as resp:
                logger.info(
                    "TradingView calendar HTTP %d (content-type: %s)",
                    resp.status, resp.content_type,
                )
                if resp.status != 200:
                    logger.warning("TradingView calendar HTTP %d — using cache", resp.status)
                    return _refresh_minutes(_calendar_cache)
                data = await resp.json(content_type=None)
    except asyncio.TimeoutError:
        logger.warning("TradingView calendar timeout — using cache")
        return _refresh_minutes(_calendar_cache)
    except Exception as e:
        logger.warning("TradingView calendar fetch failed: %s — using cache", e)
        return _refresh_minutes(_calendar_cache)

    try:
        events = _parse_response(data, now)
        if not events and _calendar_cache:
            logger.info("TradingView calendar: 0 events returned — keeping cache")
            return _refresh_minutes(_calendar_cache)
        _calendar_cache = events
        _last_successful_fetch = now
        logger.info("TradingView calendar: %d upcoming USD events", len(events))
        return events
    except Exception as e:
        logger.warning("TradingView calendar parse error: %s — using cache", e)
        return _refresh_minutes(_calendar_cache)


def _parse_response(data: dict | list, now: datetime) -> list[dict]:
    # Response is either {"result": [...]} or a bare list
    if isinstance(data, dict):
        raw = data.get("result") or data.get("events") or []
    else:
        raw = data

    events = []
    for item in raw:
        try:
            # Date field is ISO string like "2024-01-11T13:30:00.000Z"
            date_str = item.get("date") or item.get("time") or ""
            if not date_str:
                continue

            # Parse to UTC
            date_str = date_str.replace("Z", "+00:00")
            event_dt = datetime.fromisoformat(date_str).astimezone(timezone.utc)

            # Skip events more than 5 min in the past
            if event_dt < now - timedelta(minutes=5):
                continue

            importance_raw = item.get("importance", item.get("impact", 0))
            try:
                importance_int = int(importance_raw)
            except (TypeError, ValueError):
                importance_int = 0

            impact = _IMPORTANCE_MAP.get(importance_int, "Medium")
            if impact != "High":
                continue  # High only (red events)

            title = (
                item.get("title")
                or item.get("name")
                or item.get("event")
                or ""
            ).strip()
            if not title:
                continue

            minutes_until = int((event_dt - now).total_seconds() / 60)

            # Format time as Eastern for display
            time_et = event_dt.astimezone(_EASTERN).strftime("%I:%M%p ET").lstrip("0")

            events.append({
                "event":        title,
                "currency":     item.get("country", "US"),
                "impact":       impact,
                "time_str":     time_et,
                "time_iso":     event_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "minutes_until": minutes_until,
                "forecast":     str(item.get("forecast") or item.get("estimate") or ""),
                "previous":     str(item.get("previous") or ""),
            })
        except Exception:
            continue

    events.sort(key=lambda x: x["minutes_until"])
    return events[:20]


def _refresh_minutes(events: list[dict]) -> list[dict]:
    """Recalculate minutes_until for cached events."""
    if not events:
        return []
    now = datetime.now(timezone.utc)
    result = []
    for e in events:
        try:
            event_dt = datetime.strptime(e["time_iso"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            minutes_until = int((event_dt - now).total_seconds() / 60)
            if minutes_until > -60:
                updated = dict(e)
                updated["minutes_until"] = minutes_until
                result.append(updated)
        except Exception:
            continue
    return result


def get_cached_calendar() -> list[dict]:
    return _refresh_minutes(_calendar_cache)


def is_stale() -> bool:
    if _last_successful_fetch is None:
        return True
    return (datetime.now(timezone.utc) - _last_successful_fetch).total_seconds() > 1800
