"""
Claude Haiku news classifier.
Batches up to 5 PENDING items every 10 seconds → one API call.
Pre-filters obvious LOW items to save tokens.
"""
import asyncio
import json
import logging
import re
from datetime import datetime, timezone

import anthropic

import config
import db

logger = logging.getLogger(__name__)

_client: anthropic.AsyncAnthropic | None = None

# Shared queue: items dropped here by poll loops, picked up by classifier
pending_queue: asyncio.Queue = asyncio.Queue(maxsize=200)

_SYSTEM_PROMPT = """\
You are a financial news classifier for an NQ (Nasdaq 100 futures) day trader.
Classify each news headline by its potential impact on NQ futures price.

Impact levels:
- HIGH: Could cause 50+ point NQ move within minutes. Examples: surprise Fed rate decisions, Trump statements on tariffs/trade/sanctions/war, geopolitical escalation (military strikes, invasions), major bank failures, circuit breakers, emergency economic measures
- MEDIUM: Scheduled macro releases (NFP, CPI, PPI, FOMC, GDP, PCE, jobless claims), big tech earnings (AAPL, MSFT, NVDA, GOOGL, AMZN, META, TSLA), major index moves >1.5%, Fed official speeches at key events
- LOW: Everything else — analyst upgrades/downgrades, price target changes, routine company announcements, minor geopolitical noise, social media buzz without fundamental backing

For HIGH items only, also provide:
- direction: BULLISH (positive for NQ) or BEARISH (negative for NQ) or NEUTRAL
- reason: max 10 words explaining why

Return ONLY a valid JSON array. No preamble, no explanation, no markdown.

Example response:
[{"id":"a1","impact":"HIGH","direction":"BEARISH","reason":"Emergency rate hike crushes tech valuations"},{"id":"b2","impact":"MEDIUM","direction":null,"reason":null},{"id":"c3","impact":"LOW","direction":null,"reason":null}]"""


def _pre_filter(title: str, source_name: str = "") -> str | None:
    """
    Quick keyword pre-filter before sending to Claude.
    Returns 'LOW' if obviously low-impact, None to let Claude decide.
    VIP sources always bypass the filter.
    """
    # VIP sources always go to Claude — never auto-LOW
    for vip in config.ALWAYS_CLASSIFY_SOURCES:
        if vip.lower() in source_name.lower():
            return None

    t = title.lower()

    # HIGH keyword → always send to Claude
    for kw in config.HIGH_KEYWORDS:
        if kw in t:
            return None

    # 2+ LOW keywords → auto-LOW without API call
    low_matches = sum(1 for kw in config.LOW_KEYWORDS if kw in t)
    if low_matches >= 2:
        return "LOW"

    return None  # Let Claude decide


def _get_client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        if not config.ANTHROPIC_API_KEY:
            raise ValueError("ANTHROPIC_API_KEY not set in .env")
        _client = anthropic.AsyncAnthropic(api_key=config.ANTHROPIC_API_KEY)
    return _client


async def _classify_batch(items: list[dict]) -> list[dict]:
    """
    Call Claude Haiku with a batch of items.
    Returns list of dicts: {guid, impact, direction, explanation}
    """
    if not items:
        return []

    # Build the user message
    batch_input = [{"id": item["guid"][:16], "title": item["title"]} for item in items]
    # Keep a mapping from short id → full guid
    id_map = {item["guid"][:16]: item["guid"] for item in items}

    try:
        client = _get_client()
        response = await client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=400,
            system=_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": json.dumps(batch_input)}],
        )
        raw = response.content[0].text.strip()
        # Mark API as healthy
        anthropic_status["status"] = "OK"
        anthropic_status["last_fetch"] = datetime.now(timezone.utc).strftime("%H:%M:%S")
        anthropic_status["last_error"] = ""
        anthropic_status["items_today"] += len(items)
    except anthropic.RateLimitError:
        logger.warning("Claude rate limited — backing off 60s")
        anthropic_status["status"] = "RATE_LIMITED"
        anthropic_status["last_error"] = "Rate limited"
        await asyncio.sleep(60)
        return []
    except anthropic.APIStatusError as e:
        msg = str(e)
        logger.error("Claude API error: %s", msg)
        if "credit" in msg.lower() or "billing" in msg.lower():
            anthropic_status["status"] = "ERROR"
            anthropic_status["last_error"] = "No credits — add balance at console.anthropic.com"
        else:
            anthropic_status["status"] = "ERROR"
            anthropic_status["last_error"] = msg[:80]
        await asyncio.sleep(30)
        return []
    except Exception as e:
        logger.error("Classifier error: %s", e)
        anthropic_status["status"] = "ERROR"
        anthropic_status["last_error"] = str(e)[:80]
        return []

    # Parse JSON response
    try:
        # Strip any markdown code fences Claude might add despite instructions
        raw = re.sub(r"```(?:json)?", "", raw).strip()
        results = json.loads(raw)
        if not isinstance(results, list):
            raise ValueError("Expected list")
    except Exception as e:
        logger.warning("Classifier JSON parse error: %s — raw: %.100s", e, raw)
        # Retry once
        try:
            # Try to extract JSON array from response
            match = re.search(r"\[.*\]", raw, re.DOTALL)
            if match:
                results = json.loads(match.group())
            else:
                raise ValueError("No JSON array found")
        except Exception:
            logger.error("Classifier retry failed — marking batch as LOW")
            return [{"guid": item["guid"], "impact": "LOW", "direction": None, "explanation": None}
                    for item in items]

    # Map results back to full guids
    output = []
    for r in results:
        short_id = r.get("id", "")
        full_guid = id_map.get(short_id)
        if not full_guid:
            # Try to match by position
            idx = list(id_map.keys()).index(short_id) if short_id in id_map else -1
            if idx >= 0:
                full_guid = items[idx]["guid"]
            else:
                continue

        impact = r.get("impact", "LOW")
        if impact not in ("HIGH", "MEDIUM", "LOW"):
            impact = "LOW"

        direction = r.get("direction") if impact == "HIGH" else None
        if direction and direction not in ("BULLISH", "BEARISH", "NEUTRAL"):
            direction = None

        explanation = r.get("reason") if impact == "HIGH" else None
        if explanation:
            explanation = str(explanation)[:150]

        output.append({
            "guid": full_guid,
            "impact": impact,
            "direction": direction,
            "explanation": explanation,
        })

    # Ensure all input items have a result (fill missing with LOW)
    result_guids = {r["guid"] for r in output}
    for item in items:
        if item["guid"] not in result_guids:
            output.append({
                "guid": item["guid"],
                "impact": "LOW",
                "direction": None,
                "explanation": None,
            })

    return output


async def classifier_loop(broadcast_fn):
    """
    Main classifier loop. Runs every CLASSIFY_INTERVAL_SECONDS.
    Picks up items from pending_queue, classifies them, saves to DB,
    and calls broadcast_fn for each classified HIGH/MEDIUM item.
    """
    logger.info("Classifier loop started")
    while True:
        await asyncio.sleep(config.CLASSIFY_INTERVAL_SECONDS)
        await _process_pending(broadcast_fn)


# Anthropic API status — exported so main.py can broadcast it
anthropic_status = {
    "name": "Claude API (Haiku)",
    "status": "STARTING",   # → OK after first success, ERROR on failure
    "last_fetch": "never",
    "last_error": "",
    "items_today": 0,
    "url": "https://console.anthropic.com/settings/billing",
}

_api_calls_this_minute: list = []  # timestamps of recent API calls
_MAX_API_CALLS_PER_MINUTE = 3      # hard rate limit: max 3 Claude calls/min


def _check_rate_limit() -> bool:
    """Return True if we can make an API call, False if rate limited."""
    import time
    now = time.monotonic()
    # Remove calls older than 60 seconds
    while _api_calls_this_minute and now - _api_calls_this_minute[0] > 60:
        _api_calls_this_minute.pop(0)
    if len(_api_calls_this_minute) >= _MAX_API_CALLS_PER_MINUTE:
        return False
    _api_calls_this_minute.append(now)
    return True


async def _process_pending(broadcast_fn):
    """Process real-time items from the queue only (no DB backlog)."""
    loop = asyncio.get_event_loop()

    # Only drain from real-time queue — never touch DB backlog
    queue_items = []
    try:
        while len(queue_items) < config.CLASSIFY_BATCH_SIZE:
            item = pending_queue.get_nowait()
            queue_items.append(item)
    except asyncio.QueueEmpty:
        pass

    # Silently drop items older than max age (don't classify stale news)
    now_dt = datetime.now(timezone.utc)
    all_items = []
    stale_guids = []
    for item in queue_items:
        try:
            pub = datetime.strptime(item["published_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            age = (now_dt - pub).total_seconds()
            if age > config.CLASSIFY_MAX_AGE_SECONDS:
                stale_guids.append(item["guid"])
                continue
        except Exception:
            pass
        all_items.append(item)

    if stale_guids:
        await loop.run_in_executor(None, lambda: db.mark_items_skip(stale_guids))

    if not all_items:
        return

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Separate pre-filterable from Claude-bound
    auto_low = []
    needs_claude = []

    for item in all_items.values():
        pre = _pre_filter(item["title"], item.get("source_name", ""))
        if pre == "LOW":
            auto_low.append(item)
        else:
            needs_claude.append(item)

    # Save auto-LOW items without API call
    for item in auto_low:
        await loop.run_in_executor(
            None,
            lambda i=item: db.update_classification(i["guid"], "LOW", None, None),
        )
        # Don't broadcast LOW items (too noisy), but DO broadcast if we need to show feed
        await _broadcast_item(item["guid"], "LOW", None, None, broadcast_fn, loop)

    # Process Claude-bound items — one batch max per cycle (rate limit)
    if needs_claude:
        batch = needs_claude[: config.CLASSIFY_BATCH_SIZE]
        # Put leftover back in queue for next cycle
        for leftover in needs_claude[config.CLASSIFY_BATCH_SIZE:]:
            try:
                pending_queue.put_nowait(leftover)
            except asyncio.QueueFull:
                pass

        if _check_rate_limit():
            results = await _classify_batch(batch)
        else:
            logger.debug("Classifier rate limited — deferring batch to next cycle")
            for item in batch:
                try:
                    pending_queue.put_nowait(item)
                except asyncio.QueueFull:
                    pass
            return

        for r in results:
            await loop.run_in_executor(
                None,
                lambda rr=r: db.update_classification(
                    rr["guid"], rr["impact"], rr["direction"], rr["explanation"]
                ),
            )
            await _broadcast_item(
                r["guid"], r["impact"], r["direction"], r["explanation"],
                broadcast_fn, loop,
            )


async def _broadcast_item(guid, impact, direction, explanation, broadcast_fn, loop):
    """Fetch full item from DB and broadcast to WS clients."""
    try:
        item = await loop.run_in_executor(None, lambda: db.get_item_by_guid(guid))
        if item:
            broadcast_fn({
                "type": "news_item",
                "data": {
                    "id": item["id"],
                    "guid": guid,
                    "title": item["title"],
                    "source": item["source_name"],
                    "url": item["url"] or "",
                    "published_at": item["published_at"],
                    "impact": impact,
                    "direction": direction,
                    "explanation": explanation,
                },
            })
    except Exception as e:
        logger.error("Broadcast item error: %s", e)
