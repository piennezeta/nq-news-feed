============================================================
 NQ NEWS FEED — Real-Time Market News for NQ Traders
============================================================

SETUP (3 steps)
---------------

1. COPY .env.example TO .env
   Rename ".env.example" to ".env" (remove the .example part)

2. GET YOUR FREE API KEYS and add them to .env:

   a) ANTHROPIC_API_KEY (for AI news classification):
      - Go to: https://console.anthropic.com/
      - Sign in and create an API key
      - Paste it next to ANTHROPIC_API_KEY= in .env

   b) FINNHUB_API_KEY (for financial news):
      - Go to: https://finnhub.io/register
      - Register (free, 30 seconds, no credit card)
      - Copy your API key
      - Paste it next to FINNHUB_API_KEY= in .env

3. DOUBLE-CLICK start.bat (or nq-news-feed.exe)
   Your browser opens automatically at http://localhost:8765


WHAT YOU SEE
------------
- LEFT PANEL: Live news feed, color-coded by impact
    RED   = HIGH IMPACT (potential 50+ point NQ move)
    ORANGE = MEDIUM IMPACT (scheduled macro, big tech earnings)
    GRAY  = LOW IMPACT (background noise)

- RIGHT PANEL TOP: Upcoming macro events with countdown
- RIGHT PANEL BOTTOM: Source connection status

- BUTTONS (top bar):
    ALL / MED+ / HIGH  = filter by impact level
    SND ON/OFF         = toggle sound alerts
    REVIEW             = session summary (last 8 hours)


ALERTS
------
- HIGH impact: loud double-beep + desktop notification
- MEDIUM impact: single beep
- News links are clickable (opens in browser)


SOURCES MONITORED
-----------------
- CNBC, Reuters, AP News, MarketWatch (RSS)
- Federal Reserve press releases (RSS)
- Finnhub financial news
- Reddit: r/wallstreetbets, r/stocks, r/investing, r/economics
- Twitter/X via Nitter: @DeItaone, @FirstSquawk, @zaborhedge,
                        @unusual_whales, @WatcherGuru
- Forex Factory economic calendar


CUSTOMIZING SOURCES
-------------------
Edit sources.json to add/remove sources.
Changes take effect on next restart.
No Python knowledge needed.


TROUBLESHOOTING
---------------
- "Source shows ERROR/DEGRADED" → That source is temporarily
  unreachable. The app continues with the other sources.

- "Nitter shows DEGRADED" → Normal! Nitter instances are
  often blocked by X/Twitter. The app automatically tries
  other instances.

- "Calendar shows stale warning" → Forex Factory temporarily
  blocked scraping. Data from last successful fetch is shown.

- Sound doesn't work on first start → Click anywhere on the
  page first (browser security requires user gesture).


COST
----
This app uses your Anthropic API key.
Estimated cost: ~$0.004/day (nearly free).
Claude Haiku model is used (fastest + cheapest).


BUDGET
------
Everything runs locally. Zero monthly subscriptions.
Only cost: occasional Anthropic API charges (~$1-2/month max).


VERSION HISTORY
---------------
v1.0 - Initial release
============================================================
