"""Forex Factory economic calendar scraper."""
import asyncio
import logging
import re
from datetime import datetime, timezone, timedelta

import aiohttp
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# Calendar is stored in memory; broadcast to frontend on change
_calendar_cache: list[dict] = []
_last_successful_fetch: datetime | None = None

# High-impact USD events we care about for NQ
_TRACKED_CURRENCIES = {"USD"}
_TRACKED_IMPACTS = {"High", "Medium"}  # Forex Factory impact ratings


async def fetch_calendar() -> list[dict]:
    """
    Scrape Forex Factory calendar for upcoming USD economic events.
    Returns list of events sorted by time, with minutes_until field.
    """
    global _calendar_cache, _last_successful_fetch

    url = "https://www.forexfactory.com/calendar"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
    }

    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    logger.warning("Forex Factory HTTP %d", resp.status)
                    return _refresh_minutes(_calendar_cache)
                html = await resp.text()
    except Exception as e:
        logger.warning("Forex Factory fetch failed: %s", e)
        return _refresh_minutes(_calendar_cache)

    try:
        events = _parse_calendar(html)
        _calendar_cache = events
        _last_successful_fetch = datetime.now(timezone.utc)
        logger.info("Forex Factory: %d upcoming events", len(events))
        return events
    except Exception as e:
        logger.warning("Forex Factory parse failed: %s — using cache", e)
        return _refresh_minutes(_calendar_cache)


def _parse_calendar(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", class_=re.compile("calendar"))
    if not table:
        # Try to find any table with calendar-like structure
        table = soup.find("table")
        if not table:
            raise ValueError("No calendar table found")

    events = []
    current_date = datetime.now(timezone.utc).date()
    current_date_str = ""

    for row in table.find_all("tr"):
        # Check if this row has a date
        date_cell = row.find("td", class_=re.compile("date"))
        if date_cell and date_cell.get_text(strip=True):
            current_date_str = date_cell.get_text(strip=True)

        # Get event details
        time_cell = row.find("td", class_=re.compile("time"))
        currency_cell = row.find("td", class_=re.compile("currency"))
        impact_cell = row.find("td", class_=re.compile("impact"))
        event_cell = row.find("td", class_=re.compile("event"))
        forecast_cell = row.find("td", class_=re.compile("forecast"))
        previous_cell = row.find("td", class_=re.compile("previous"))

        if not (time_cell and currency_cell and event_cell):
            continue

        currency = currency_cell.get_text(strip=True)
        if currency not in _TRACKED_CURRENCIES:
            continue

        # Parse impact
        impact_level = "Low"
        if impact_cell:
            impact_span = impact_cell.find("span")
            if impact_span:
                class_str = " ".join(impact_span.get("class", []))
                if "high" in class_str.lower():
                    impact_level = "High"
                elif "medium" in class_str.lower():
                    impact_level = "Medium"
                elif "low" in class_str.lower():
                    impact_level = "Low"

        if impact_level not in _TRACKED_IMPACTS:
            continue

        event_name = event_cell.get_text(strip=True)
        time_str = time_cell.get_text(strip=True)
        forecast = forecast_cell.get_text(strip=True) if forecast_cell else ""
        previous = previous_cell.get_text(strip=True) if previous_cell else ""

        # Parse event time
        event_dt = _parse_event_time(time_str, current_date_str)
        if event_dt is None:
            continue

        now = datetime.now(timezone.utc)
        # Only include future events (within next 7 days)
        if event_dt < now - timedelta(minutes=5):
            continue
        if event_dt > now + timedelta(days=7):
            continue

        minutes_until = int((event_dt - now).total_seconds() / 60)

        events.append({
            "event": event_name,
            "currency": currency,
            "impact": impact_level,
            "time_str": event_dt.strftime("%H:%M UTC"),
            "time_iso": event_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "minutes_until": minutes_until,
            "forecast": forecast,
            "previous": previous,
        })

    # Sort by time
    events.sort(key=lambda x: x["minutes_until"])
    return events[:20]  # Return next 20 events


def _parse_event_time(time_str: str, date_str: str) -> datetime | None:
    """Parse Forex Factory time strings like '8:30am' into UTC datetime."""
    try:
        time_str = time_str.strip().lower()
        if not time_str or time_str in ("all day", "tentative", ""):
            return None

        # Parse AM/PM time
        match = re.match(r"(\d{1,2}):(\d{2})(am|pm)", time_str)
        if not match:
            return None

        hour = int(match.group(1))
        minute = int(match.group(2))
        ampm = match.group(3)

        if ampm == "pm" and hour != 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0

        # Forex Factory shows times in US Eastern Time
        # EST = UTC-5, EDT = UTC-4
        # We'll use UTC-5 as approximation (most US economic releases are in EST)
        now = datetime.now(timezone.utc)
        est_offset = -5  # Simplified: use EST

        # Try today first, then tomorrow
        for day_offset in range(0, 8):
            candidate_date = (now + timedelta(days=day_offset)).date()
            dt_est = datetime(candidate_date.year, candidate_date.month, candidate_date.day,
                              hour, minute, 0)
            dt_utc = dt_est.replace(tzinfo=timezone.utc) - timedelta(hours=est_offset)
            if dt_utc >= now - timedelta(minutes=10):
                return dt_utc
        return None
    except Exception:
        return None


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
            if minutes_until > -60:  # Include events up to 1 hour past
                updated = dict(e)
                updated["minutes_until"] = minutes_until
                result.append(updated)
        except Exception:
            continue
    return result


def get_cached_calendar() -> list[dict]:
    """Return cached calendar with refreshed countdown."""
    return _refresh_minutes(_calendar_cache)


def is_stale() -> bool:
    """Return True if the calendar hasn't been successfully fetched in >30 min."""
    if _last_successful_fetch is None:
        return True
    return (datetime.now(timezone.utc) - _last_successful_fetch).total_seconds() > 1800
