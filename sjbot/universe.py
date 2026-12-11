"""Liquid NSE F&O stock universe with sectors, and instrument-key lookup.

The list is the large, liquid F&O names that traded in F&O through the whole
2022-2026 backtest window (recent listings and demerged names are left out so
the history is continuous). It is picked from today's knowledge, so the
backtest carries some survivorship bias: stocks that fell out of F&O are not
in it.

Sector -> NSE sector index used for the sector-rotation filter.
"""

from __future__ import annotations

import gzip
import json

import requests

from .data import CACHE_DIR

MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"

SECTOR_INDEX = {
    "BANK": "NSE_INDEX|Nifty Bank",
    "FIN": "NSE_INDEX|Nifty Fin Service",
    "IT": "NSE_INDEX|Nifty IT",
    "AUTO": "NSE_INDEX|Nifty Auto",
    "METAL": "NSE_INDEX|Nifty Metal",
    "ENERGY": "NSE_INDEX|Nifty Energy",
    "PHARMA": "NSE_INDEX|Nifty Pharma",
    "FMCG": "NSE_INDEX|Nifty FMCG",
    "REALTY": "NSE_INDEX|Nifty Realty",
    "INFRA": "NSE_INDEX|Nifty Infra",
}

UNIVERSE = {
    # banks
    "HDFCBANK": "BANK", "ICICIBANK": "BANK", "SBIN": "BANK", "AXISBANK": "BANK",
    "KOTAKBANK": "BANK", "INDUSINDBK": "BANK", "BANKBARODA": "BANK", "PNB": "BANK",
    "CANBK": "BANK", "FEDERALBNK": "BANK",
    # financial services
    "BAJFINANCE": "FIN", "BAJAJFINSV": "FIN", "SHRIRAMFIN": "FIN", "CHOLAFIN": "FIN",
    "HDFCLIFE": "FIN", "SBILIFE": "FIN", "RECLTD": "FIN", "PFC": "FIN",
    # IT
    "TCS": "IT", "INFY": "IT", "HCLTECH": "IT", "WIPRO": "IT", "TECHM": "IT",
    "PERSISTENT": "IT", "COFORGE": "IT",
    # auto
    "MARUTI": "AUTO", "M&M": "AUTO", "BAJAJ-AUTO": "AUTO", "EICHERMOT": "AUTO",
    "HEROMOTOCO": "AUTO", "TVSMOTOR": "AUTO",
    # metals
    "TATASTEEL": "METAL", "JSWSTEEL": "METAL", "HINDALCO": "METAL", "VEDL": "METAL",
    "JINDALSTEL": "METAL", "SAIL": "METAL",
    # energy / oil & gas / power
    "RELIANCE": "ENERGY", "ONGC": "ENERGY", "BPCL": "ENERGY", "IOC": "ENERGY",
    "NTPC": "ENERGY", "POWERGRID": "ENERGY", "TATAPOWER": "ENERGY", "COALINDIA": "ENERGY",
    # pharma / health
    "SUNPHARMA": "PHARMA", "DRREDDY": "PHARMA", "CIPLA": "PHARMA", "DIVISLAB": "PHARMA",
    "LUPIN": "PHARMA", "APOLLOHOSP": "PHARMA",
    # FMCG / consumer
    "ITC": "FMCG", "HINDUNILVR": "FMCG", "NESTLEIND": "FMCG", "BRITANNIA": "FMCG",
    "TATACONSUM": "FMCG", "TITAN": "FMCG", "ASIANPAINT": "FMCG",
    # realty
    "DLF": "REALTY", "GODREJPROP": "REALTY",
    # infra / capital goods / telecom / cement
    "LT": "INFRA", "ULTRACEMCO": "INFRA", "GRASIM": "INFRA", "ADANIPORTS": "INFRA",
    "ADANIENT": "INFRA", "BHARTIARTL": "INFRA", "HAL": "INFRA", "BEL": "INFRA",
}


def instrument_master() -> list[dict]:
    path = CACHE_DIR / "NSE.json.gz"
    if not path.exists():
        CACHE_DIR.mkdir(exist_ok=True)
        r = requests.get(MASTER_URL, timeout=120)
        r.raise_for_status()
        path.write_bytes(r.content)
    with gzip.open(path) as f:
        return json.load(f)


def resolve_keys(symbols=UNIVERSE) -> dict[str, dict]:
    """symbol -> {key, lot_size, sector} using the current F&O contracts."""
    master = instrument_master()
    eq = {x["trading_symbol"]: x["instrument_key"] for x in master
          if x.get("segment") == "NSE_EQ" and x.get("instrument_type") == "EQ"}
    lots = {}
    for x in master:
        if x.get("segment") == "NSE_FO" and x.get("instrument_type") == "FUT":
            lots.setdefault(x["underlying_symbol"], x["lot_size"])
    out = {}
    for s in symbols:
        if s not in eq:
            raise KeyError(f"{s} not found in instrument master")
        out[s] = {"key": eq[s], "lot_size": lots.get(s), "sector": UNIVERSE[s]}
    return out
