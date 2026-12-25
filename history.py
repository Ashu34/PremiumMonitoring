import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo
import requests

HIST_URL = "https://api.upstox.com/v2/historical-candle/{key}/day/{to}/{frm}"
CACHE_FILE = "history_lows.json"
_cache_lock = threading.Lock()
logger = logging.getLogger(__name__)


def lookback_low(token, key, days, retries=3):
    """Lowest daily low over the last `days` calendar-adjusted sessions, today excluded."""
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    to = today - timedelta(days=1)
    frm = to - timedelta(days=days * 2)      # extra days to cover weekends
    url = HIST_URL.format(key=quote(key, safe=""), to=to, frm=frm)
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=headers, timeout=20)
            if r.status_code == 429:
                time.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            candles = r.json()["data"]["candles"]   # [ts, o, h, l, c, v, oi]
            candles = candles[:days]                # newest first
            lows = [c[3] for c in candles if c[3] and c[3] > 0]
            return min(lows) if lows else None
        except requests.exceptions.RequestException as exc:
            logger.warning("Historical low request failed for %s: %s", key, exc)
            time.sleep(1)
    logger.warning("No historical low available for %s after %s attempts", key, retries)
    return None


def bulk_lows(token, contracts, days, pause=0.05, cache_path=CACHE_FILE):
    """Attach cached or fetched `hist_low` values; contracts without history are dropped."""
    today = str(datetime.now(ZoneInfo("Asia/Kolkata")).date())
    with _cache_lock:
        if os.path.exists(cache_path):
            with open(cache_path) as cache_file:
                cache = json.load(cache_file)
            if not isinstance(cache, dict) or not isinstance(cache.get("lows", {}), dict):
                raise ValueError(f"Invalid historical-low cache format: {cache_path}")
            cached_lows = (cache["lows"] if cache.get("date") == today
                           and cache.get("days") == days else {})
        else:
            cached_lows = {}

    good = []
    lows = dict(cached_lows)
    for c in contracts:
        low = lows.get(c["key"])
        if low is None:
            low = lookback_low(token, c["key"], days)
            if low:
                lows[c["key"]] = low
        if low:
            c["hist_low"] = low
            good.append(c)
            if c["key"] not in cached_lows:
                time.sleep(pause)

    if lows != cached_lows:
        cache = {"date": today, "days": days, "lows": lows}
        temp_path = f"{cache_path}.tmp"
        with _cache_lock:
            with open(temp_path, "w") as cache_file:
                json.dump(cache, cache_file, separators=(",", ":"))
            os.replace(temp_path, cache_path)
    return good