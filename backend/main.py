"""
NQ News Feed — main entry point.
Starts all poll loops, classifier, WebSocket server, and opens browser.
"""
import asyncio
import logging
import os
import random
import sys
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

# Add backend dir to path (needed when running as .exe)
_backend_dir = Path(__file__).parent
if str(_backend_dir) not in sys.path:
    sys.path.insert(0, str(_backend_dir))

import tornado.ioloop
import tornado.web

import config
import db
import alert_manager
from classifier import classifier_loop, pending_queue, anthropic_status
from websocket_server import make_app, broadcast_loop, ping_loop, broadcast
from sources.rss_source import RSSSource
from sources.reddit_source import RedditSource
from sources.finnhub_source import FinnhubSource
from sources.nitter_source import NitterSource
from sources.truth_social_source import TruthSocialSource
from sources.nq_price import nq_price_loop, nq_status
from sources import forex_factory

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger(__name__)


def _check_config():
    """Warn about missing API keys."""
    warnings = []
    if not config.ANTHROPIC_API_KEY:
        warnings.append("ANTHROPIC_API_KEY not set — news classification will not work")
    if not config.FINNHUB_API_KEY:
        warnings.append("FINNHUB_API_KEY not set — Finnhub source will be disabled")
    for w in warnings:
        logger.warning("CONFIG WARNING: %s", w)


def _build_sources() -> list:
    """Instantiate all configured sources."""
    sources = []

    # RSS sources
    for src_cfg in config.RSS_SOURCES:
        name = src_cfg.get("name", "Unknown")
        url = src_cfg.get("url", "")
        homepage = src_cfg.get("homepage", "")
        tier = src_cfg.get("tier", "slow")
        if url:
            s = RSSSource(name=name, url=url, homepage=homepage)
            s._poll_interval = (
                config.INTERVAL_RSS_FAST if tier == "fast" else config.INTERVAL_RSS_SLOW
            )
            sources.append(s)

    # Reddit
    if config.REDDIT_SUBREDDITS:
        r = RedditSource(subreddits=config.REDDIT_SUBREDDITS)
        r._poll_interval = config.INTERVAL_REDDIT
        sources.append(r)

    # Finnhub
    if config.FINNHUB_API_KEY:
        f = FinnhubSource(api_key=config.FINNHUB_API_KEY)
        f._poll_interval = config.INTERVAL_FINNHUB
        sources.append(f)

    # Truth Social — one source per account
    for account in config.TRUTH_SOCIAL_ACCOUNTS:
        t = TruthSocialSource(account=account)
        t._poll_interval = config.INTERVAL_TRUTH_SOCIAL
        sources.append(t)

    # Nitter — one source per account
    for account in config.NITTER_ACCOUNTS:
        n = NitterSource(account=account, instances=config.NITTER_INSTANCES)
        n._poll_interval = config.INTERVAL_NITTER
        sources.append(n)

    logger.info("Loaded %d sources", len(sources))
    return sources


async def poll_loop(source, interval: int):
    """Poll a single source on its interval, with startup jitter."""
    jitter = random.uniform(0, interval / 2)
    await asyncio.sleep(jitter)
    logger.info("Starting poll loop for %s (interval=%ds, jitter=%.1fs)", source.name, interval, jitter)

    while True:
        try:
            items = await source.fetch()
            if items:
                loop = asyncio.get_event_loop()
                new_items = await loop.run_in_executor(
                    None, lambda i=items: db.insert_items_batch(i)
                )
                if new_items:
                    logger.debug("%s: %d new items queued for classification", source.name, len(new_items))
                    for item in new_items:
                        try:
                            pending_queue.put_nowait(item)
                        except asyncio.QueueFull:
                            logger.warning("Pending queue full — dropping item from %s", source.name)
        except Exception as e:
            logger.error("Poll loop error for %s: %s", source.name, e)

        await asyncio.sleep(interval)


async def source_status_loop(sources: list):
    """Broadcast source status to WebSocket clients every 10 seconds."""
    loop = asyncio.get_event_loop()
    while True:
        await asyncio.sleep(10)
        try:
            status_data = {s.name: s.to_status_dict() for s in sources}
            status_data["Claude API (Haiku)"] = anthropic_status
            status_data["NQ Price"] = nq_status
            sentiment = await loop.run_in_executor(None, db.get_sentiment_last_hour)
            broadcast({"type": "source_status", "data": status_data, "sentiment": sentiment})
        except Exception as e:
            logger.error("Source status loop error: %s", e)


async def calendar_loop():
    """Fetch and broadcast Forex Factory calendar every INTERVAL_FOREX_FACTORY seconds."""
    first_run = True
    while True:
        if not first_run:
            await asyncio.sleep(config.INTERVAL_FOREX_FACTORY)
        first_run = False

        try:
            events = await forex_factory.fetch_calendar()
            stale = forex_factory.is_stale()
            broadcast({
                "type": "calendar",
                "data": events,
                "stale": stale,
            })
        except Exception as e:
            logger.error("Calendar loop error: %s", e)


async def calendar_tick_loop():
    """Broadcast refreshed calendar countdowns every minute."""
    while True:
        await asyncio.sleep(60)
        try:
            events = forex_factory.get_cached_calendar()
            if events:
                broadcast({
                    "type": "calendar",
                    "data": events,
                    "stale": forex_factory.is_stale(),
                })
        except Exception as e:
            logger.error("Calendar tick error: %s", e)


def _broadcast_with_alerts(data: dict):
    """Wrapper around broadcast that also triggers sound/desktop alerts."""
    broadcast(data)
    if data.get("type") == "news_item":
        item = data.get("data", {})
        impact = item.get("impact", "")
        if impact in ("HIGH", "MEDIUM"):
            alert_manager.trigger_alert(
                guid=item.get("guid", ""),
                title=item.get("title", ""),
                impact=impact,
                direction=item.get("direction"),
                explanation=item.get("explanation"),
            )


async def main():
    _check_config()

    # Initialize DB (create tables, purge old items)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, db.initialize)
    await loop.run_in_executor(None, db.purge_old_items)
    # Skip any PENDING backlog from previous sessions — prevents burst classification
    skipped = await loop.run_in_executor(None, db.skip_all_pending)
    if skipped:
        logger.info("Skipped %d stale PENDING items from previous session", skipped)

    # Generate WAV sound files
    alert_manager.initialize()

    # Build sources
    sources = _build_sources()

    # Start Tornado
    app = make_app()
    app.listen(config.PORT)
    logger.info("Server started at http://localhost:%d", config.PORT)

    # Launch all async tasks
    tasks = []

    # Poll loops
    for source in sources:
        interval = getattr(source, "_poll_interval", 30)
        tasks.append(asyncio.create_task(poll_loop(source, interval)))

    # Classifier
    tasks.append(asyncio.create_task(classifier_loop(_broadcast_with_alerts)))

    # WebSocket broadcast
    tasks.append(asyncio.create_task(broadcast_loop()))

    # Ping keepalive
    tasks.append(asyncio.create_task(ping_loop()))

    # Source status
    tasks.append(asyncio.create_task(source_status_loop(sources)))

    # NQ Price
    tasks.append(asyncio.create_task(nq_price_loop(_broadcast_with_alerts)))

    # Calendar
    tasks.append(asyncio.create_task(calendar_loop()))
    tasks.append(asyncio.create_task(calendar_tick_loop()))

    # Open browser after a short delay
    async def _open_browser():
        await asyncio.sleep(1.5)
        webbrowser.open(f"http://localhost:{config.PORT}")
        logger.info("Opened browser at http://localhost:%d", config.PORT)

    tasks.append(asyncio.create_task(_open_browser()))

    logger.info("NQ News Feed is running — press Ctrl+C to stop")

    try:
        await asyncio.gather(*tasks)
    except KeyboardInterrupt:
        logger.info("Shutting down...")
    except Exception as e:
        logger.error("Fatal error: %s", e)
        raise


if __name__ == "__main__":
    asyncio.run(main())
