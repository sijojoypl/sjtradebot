"""Historical candle loader for the Upstox v3 history API.

The history endpoints need no access token. Limits seen from the API:
  * minute candles (1-15 min): data from Jan 2022, at most one month per request
  * day candles: at most ten years per request

Candles are cached as CSV under ``data_cache/`` so repeat backtests do not hit
the network.
"""

from __future__ import annotations

import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests

BASE = "https://api.upstox.com/v3/historical-candle"
CACHE_DIR = Path(__file__).resolve().parent.parent / "data_cache"

# Common instrument keys (see Upstox instrument master for others).
INSTRUMENTS = {
    "NIFTY": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "SENSEX": "BSE_INDEX|SENSEX",
}

COLUMNS = ["open", "high", "low", "close", "volume", "oi"]


def _get(url: str, retries: int = 8) -> list:
    for attempt in range(retries):
        try:
            r = requests.get(url, headers={"Accept": "application/json"}, timeout=30)
        except requests.RequestException:
            time.sleep(min(60, 2 ** attempt))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(min(60, 2 ** attempt))
            continue
        payload = r.json()
        if payload.get("status") != "success":
            raise RuntimeError(f"Upstox error for {url}: {payload.get('errors')}")
        return payload["data"]["candles"]
    raise RuntimeError(f"Upstox request kept failing: {url}")


def _to_frame(candles: list) -> pd.DataFrame:
    if not candles:
        return pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([], name="ts"))
    df = pd.DataFrame(candles, columns=["ts", *COLUMNS])
    df["ts"] = pd.to_datetime(df["ts"])
    return df.set_index("ts").sort_index()


def _month_chunks(start: date, end: date):
    cur = start
    while cur <= end:
        nxt = min(end, (pd.Timestamp(cur) + pd.offsets.MonthEnd(0)).date())
        yield cur, nxt
        cur = nxt + timedelta(days=1)


def fetch(symbol: str, unit: str = "minutes", interval: int = 5,
          start: str = "2022-01-01", end: str | None = None,
          use_cache: bool = True) -> pd.DataFrame:
    """Return OHLCV candles indexed by IST timestamp.

    ``symbol`` is a key of INSTRUMENTS or a raw Upstox instrument key.
    ``unit`` is one of minutes, hours, days, weeks, months.
    """
    key = INSTRUMENTS.get(symbol.upper(), symbol)
    end = end or date.today().isoformat()
    tag = f"{key.replace('|', '_').replace(' ', '')}_{unit}{interval}_{start}_{end}.csv"
    cache = CACHE_DIR / tag
    if use_cache and cache.exists():
        df = pd.read_csv(cache, index_col="ts")
        df.index = pd.to_datetime(df.index)
        return df

    s, e = date.fromisoformat(start), date.fromisoformat(end)
    if unit in ("minutes", "hours"):
        chunks = list(_month_chunks(s, e))
    else:
        chunks = [(s, e)]

    frames = []
    for a, b in chunks:
        url = f"{BASE}/{quote(key, safe='')}/{unit}/{interval}/{b.isoformat()}/{a.isoformat()}"
        frames.append(_to_frame(_get(url)))
        time.sleep(0.25)
    df = pd.concat(frames).sort_index()
    df = df[~df.index.duplicated(keep="last")]

    if unit in ("minutes", "hours"):
        # Drop the post-close prints (15:30+) the API sometimes returns.
        t = df.index.time
        df = df[(t >= pd.Timestamp("09:15").time()) & (t < pd.Timestamp("15:30").time())]

    CACHE_DIR.mkdir(exist_ok=True)
    df.to_csv(cache)
    return df
