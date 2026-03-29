"""Central configuration — loads from .env and sources.json"""
import json
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

# Resolve project root (works both from source and PyInstaller .exe)
if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).parent
else:
    PROJECT_ROOT = Path(__file__).parent.parent

load_dotenv(PROJECT_ROOT / ".env")

# ── API Keys ────────────────────────────────────────────────
ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
FINNHUB_API_KEY: str = os.getenv("FINNHUB_API_KEY", "")

# ── Server ──────────────────────────────────────────────────
PORT: int = int(os.getenv("PORT", "8765"))
FRONTEND_DIR = PROJECT_ROOT / "frontend"

# ── Database ─────────────────────────────────────────────────
DATA_DIR = PROJECT_ROOT / "backend" / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "news.db"

# ── Sounds ───────────────────────────────────────────────────
SOUNDS_DIR = PROJECT_ROOT / "backend" / "sounds"
SOUNDS_DIR.mkdir(parents=True, exist_ok=True)
SOUND_HIGH = SOUNDS_DIR / "alert_high.wav"
SOUND_MEDIUM = SOUNDS_DIR / "alert_medium.wav"

# ── Alerts ───────────────────────────────────────────────────
DISABLE_SOUNDS: bool = os.getenv("DISABLE_SOUNDS", "false").lower() == "true"
DISABLE_NOTIFICATIONS: bool = os.getenv("DISABLE_NOTIFICATIONS", "false").lower() == "true"

# ── News retention ───────────────────────────────────────────
NEWS_RETENTION_DAYS: int = 7

# ── Classifier settings ──────────────────────────────────────
CLASSIFY_INTERVAL_SECONDS: int = 10
CLASSIFY_BATCH_SIZE: int = 5
CLASSIFY_MAX_AGE_SECONDS: int = 90    # Skip items older than 90 seconds
CLASSIFY_MAX_QUEUE_SIZE: int = 50     # If queue > 50, drop old items

# ── Sources that always bypass pre-filter → always sent to Claude ────────────
# Anything from these sources is market-relevant by definition
ALWAYS_CLASSIFY_SOURCES = {
    "realDonaldTrump",   # Truth Social
    "WhiteHouse45",      # Truth Social
    "DeItaone",          # Breaking news aggregator
    "FirstSquawk",       # Breaking news
    "zerohedge",
}

# ── Keyword pre-filters ──────────────────────────────────────
HIGH_KEYWORDS = {
    # People / institutions
    "trump", "powell", "fed chair", "federal reserve", "yellen", "bessent",
    "white house", "treasury", "pentagon", "oval office",
    # Macro policy
    "tariff", "tariffs", "duty", "duties", "levy", "trade war", "trade deal",
    "sanction", "sanctions", "embargo", "ban on", "restrict",
    "rate cut", "rate hike", "interest rate", "emergency cut", "pivot",
    "fomc", "basis point", "quantitative", "balance sheet",
    "executive order", "executive action",
    # Geopolitical
    "war", "invasion", "invade", "military", "airstrike", "air strike",
    "missile", "bomb", "attack", "strike", "explosion", "nuclear",
    "ceasefire", "cease-fire", "coup", "escalat", "retaliat",
    "nato", "ukraine", "russia", "china", "iran", "israel", "taiwan",
    "north korea", "middle east",
    # Market stress
    "circuit breaker", "halt", "trading halt", "margin call",
    "default", "bank run", "bailout", "bank failure", "bankrupt",
    "crash", "collapse", "crisis", "catastroph", "emergency",
    "contagion", "systemic", "liquidity",
    # Deal / policy moves that move markets
    "deal", "agreement", "accord", "signed", "impose", "announce",
    "negotiat", "talks", "summit", "meeting with",
    # Inflation / recession
    "recession", "inflation", "cpi", "ppi", "nfp", "jobs report",
    "gdp", "unemployment", "jobless", "pcе", "pce",
}

LOW_KEYWORDS = {
    "price target", "pt raised", "pt lowered", "overweight", "underweight",
    "initiates coverage", "stock split", "dividend declared", "share buyback",
    "insider buying", "analyst day", "conference call", "target raised",
    "target lowered", "reiterates", "maintains rating", "coverage initiated",
    "raises price", "lowers price",
}

# ── Sources config (loaded from sources.json) ────────────────
_sources_path = PROJECT_ROOT / "sources.json"
try:
    with open(_sources_path, "r", encoding="utf-8") as f:
        _sources = json.load(f)
except FileNotFoundError:
    _sources = {
        "rss": [],
        "nitter_accounts": [],
        "nitter_instances": [],
        "reddit_subreddits": [],
        "intervals": {}
    }

RSS_SOURCES: list[dict] = _sources.get("rss", [])
NITTER_ACCOUNTS: list[str] = _sources.get("nitter_accounts", [])
NITTER_INSTANCES: list[str] = _sources.get("nitter_instances", [])
REDDIT_SUBREDDITS: list[str] = _sources.get("reddit_subreddits", [])
TRUTH_SOCIAL_ACCOUNTS: list[str] = _sources.get("truth_social_accounts", [])

_intervals = _sources.get("intervals", {})
INTERVAL_RSS_FAST: int = int(_intervals.get("rss_fast", 15))
INTERVAL_RSS_SLOW: int = int(_intervals.get("rss_slow", 60))
INTERVAL_REDDIT: int = int(_intervals.get("reddit", 30))
INTERVAL_FINNHUB: int = int(_intervals.get("finnhub", 20))
INTERVAL_NITTER: int = int(_intervals.get("nitter", 45))
INTERVAL_FOREX_FACTORY: int = int(_intervals.get("forex_factory", 300))
INTERVAL_TRUTH_SOCIAL: int = int(_intervals.get("truth_social", 30))

# ── Finnhub categories ───────────────────────────────────────
FINNHUB_CATEGORIES = ["general", "forex", "merger"]

# ── Reddit settings ──────────────────────────────────────────
REDDIT_MIN_SCORE: int = 10
REDDIT_MIN_COMMENTS: int = 5
REDDIT_USER_AGENT: str = "nq-news-feed/1.0 (trading tool)"

# ── Forex Factory ────────────────────────────────────────────
FOREX_FACTORY_URL = "https://www.forexfactory.com/calendar"
FOREX_FACTORY_CALENDAR_STALE_MINUTES: int = 30
