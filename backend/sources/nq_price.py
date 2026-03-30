"""
NQ Futures (NQ=F) price poller via Yahoo Finance public API.
Broadcasts {"type": "nq_price", "data": {...}} every NQ_PRICE_INTERVAL seconds.
"""
import asyncio
import logging
from datetime import datetime, timezone

import aiohttp

logger = logging.getLogger(__name__)

_QUOTE_URL = (
    "https://query1.finance.yahoo.com/v8/finance/chart/NQ%3DF"
    "?interval=1m&range=1d"
)
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

NQ_PRICE_INTERVAL = 10  # seconds between polls

nq_status = {
    "name": "NQ Price",
    "status": "STARTING",
    "last_fetch": "never",
    "last_error": "",
    "url": "https://finance.yahoo.com/quote/NQ%3DF/",
}


async def _fetch() -> dict | None:
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(headers=_HEADERS, timeout=timeout) as session:
            async with session.get(_QUOTE_URL) as resp:
                if resp.status != 200:
                    nq_status["status"] = "ERROR"
                    nq_status["last_error"] = f"HTTP {resp.status}"
                    return None
                data = await resp.json(content_type=None)
    except asyncio.TimeoutError:
        nq_status["status"] = "ERROR"
        nq_status["last_error"] = "Timeout"
        return None
    except Exception as e:
        nq_status["status"] = "ERROR"
        nq_status["last_error"] = str(e)[:80]
        return None

    try:
        result = data["chart"]["result"][0]
        meta = result["meta"]
        price = meta.get("regularMarketPrice")
        prev_close = meta.get("chartPreviousClose") or meta.get("previousClose")
        market_state = meta.get("marketState", "UNKNOWN")

        if price is None:
            raise ValueError("No regularMarketPrice in response")

        change = round(price - prev_close, 2) if prev_close else 0.0
        change_pct = round((change / prev_close) * 100, 2) if prev_close else 0.0

        nq_status["status"] = "OK"
        nq_status["last_fetch"] = datetime.now(timezone.utc).strftime("%H:%M:%S")
        nq_status["last_error"] = ""

        return {
            "price": round(price, 2),
            "change": change,
            "change_pct": change_pct,
            "market_state": market_state,
        }
    except Exception as e:
        logger.warning("NQ price parse error: %s", e)
        nq_status["status"] = "ERROR"
        nq_status["last_error"] = f"Parse: {str(e)[:60]}"
        return None


async def nq_price_loop(broadcast_fn):
    """Poll NQ=F price every NQ_PRICE_INTERVAL seconds and broadcast to WS clients."""
    logger.info("NQ price loop started (interval=%ds)", NQ_PRICE_INTERVAL)
    while True:
        data = await _fetch()
        if data:
            broadcast_fn({"type": "nq_price", "data": data})
        await asyncio.sleep(NQ_PRICE_INTERVAL)
