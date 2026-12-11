"""NSE morning momentum: 15-min ORB + relative strength + RVOL, traded with
stock options (CE for longs, PE for shorts). Portfolio-level intraday simulator.

Rules follow the strategy spec in sjbot/STRATEGY.md. Exits default to
holding until 15:15 (exit_mode="hold"); exit_mode="spec" restores the
original exits. Two entry rule sets:

  v1  baseline: regime filter (VIX, Nifty gap), 09:30 scan (OR height,
      RVOL, VWAP side, range position, RS vs Nifty), momentum score, top 4
      (1 per sector), 5-min breakout confirmation (close beyond OR, strong
      body, volume vs prior 3, VWAP slope, ATR extension cap, 15-min RSI band).
  v2  v1 plus the parts of the "institutional" layer that can be tested with
      price/volume history: daily 21-EMA posture, prior-day value area
      breakout, sector-index rotation (top 2 / bottom 2), VWAP +-1.5 SD band,
      prior-day high-volume move (volume stands in for delivery data),
      conviction score >= 72, 2 CE + 2 PE slots (neutral FII bias).

Not testable with free history (left out, see report): futures OI, option
chain OI walls / writer unwinding, futures CVD, NSE delivery %, participant OI.

Option prices are not available historically, so premiums are modelled with
Black-Scholes on the spot path: monthly expiry (roll if < 5 trading days),
strike 0.5% ITM, IV = 20-day realised vol x iv_mult, optional IV crush.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import date

import numpy as np
import pandas as pd

# ----------------------------------------------------------------------------
# parameters


@dataclass
class Params:
    version: str = "v1"                 # v1 | v2
    capital: float = 1_000_000.0
    risk_pct: float = 0.75              # % of capital at risk per trade (hard option stop)
    max_positions: int = 4
    # regime
    vix_full: float = 16.0
    vix_half: float = 20.0
    gap_skip_pct: float = 0.8
    # 09:30 scan
    or_min_pct: float = 0.5
    or_max_pct: float = 2.5
    rvol_min: float = 1.8
    range_pos: float = 0.70
    rs_min: float = 0.4
    # entry confirmation
    entry_last_bar: int = 11 * 60 + 25  # last signal bar start (closes 11:30)
    body_min: float = 0.70
    vol_mult: float = 1.35
    atr_ext: float = 1.5
    rsi_long: tuple = (55.0, 75.0)
    rsi_short: tuple = (25.0, 45.0)
    # exits
    hard_stop: float = 0.30             # option premium stop (fraction) = 1R
    partial_r: float = 1.5              # book 50% at +1.5R
    exit_mode: str = "hold"             # hold: hard stop, 50% at 1.5R + BE + 9-EMA runner, else 15:15
                                        # hold_pure: hard stop or 15:15 only
                                        # spec: original Gemini exits (failed breakout, time stop, trail)
    fail_level: str = "edge"            # spec mode: edge = back inside OR | mid = OR midpoint
    time_stop_bars: int = 4
    time_stop_min_gain: float = 0.08
    trail_after: float = 0.15
    squareoff: int = 15 * 60 + 15
    kill_switch_pct: float = 2.0
    # option model and costs
    itm_pct: float = 0.5
    iv_mult: float = 1.10
    iv_floor: float = 0.15
    iv_crush: float = 0.0               # relative IV drop applied over the first 60 min held
    rate: float = 0.065
    slippage: float = 0.005             # per side, fraction of premium
    brokerage: float = 20.0             # INR per order
    # v2
    score_min: float = 72.0
    # null-model switches
    select: str = "score"               # score | random
    confirm: str = "full"               # full | random_time
    seed: int = 0


# ----------------------------------------------------------------------------
# option model

def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_price(S, K, T, sig, r, call):
    if T <= 1e-9:
        return max(S - K, 0.0) if call else max(K - S, 0.0)
    v = sig * math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sig * sig) * T) / v
    d2 = d1 - v
    if call:
        return S * _ncdf(d1) - K * math.exp(-r * T) * _ncdf(d2)
    return K * math.exp(-r * T) * _ncdf(-d2) - S * _ncdf(-d1)


def spot_for_price(target, S0, K, T, sig, r, call):
    """Spot level at which the option is worth `target` (bisection)."""
    lo, hi = S0 * 0.6, S0 * 1.4
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        p = bs_price(mid, K, T, sig, r, call)
        if (p < target) == call:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _last_weekday(y, m, wd):
    d = (pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd(0)).date()
    while d.weekday() != wd:
        d = date.fromordinal(d.toordinal() - 1)
    return d


def monthly_expiry(d: date) -> date:
    """Stock F&O monthly expiry: last Thursday, last Tuesday from Sep 2025.
    Rolls to next month when fewer than 5 trading days remain."""
    def exp_for(y, m):
        wd = 1 if (y, m) >= (2025, 9) else 3
        return _last_weekday(y, m, wd)
    e = exp_for(d.year, d.month)
    if np.busday_count(d, e) < 5:
        y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
        e = exp_for(y, m)
    return e


def stt_sell_rate(d: date) -> float:
    if d >= date(2026, 4, 1):
        return 0.0015
    if d >= date(2024, 10, 1):
        return 0.0010
    return 0.000625


def order_costs(buy_turnover, sell_turnover, n_orders, d, p: Params) -> float:
    exch = 0.0003503 * (buy_turnover + sell_turnover)
    sebi = 1e-6 * (buy_turnover + sell_turnover)
    stamp = 0.00003 * buy_turnover
    stt = stt_sell_rate(d) * sell_turnover
    brok = p.brokerage * n_orders
    gst = 0.18 * (brok + exch + sebi)
    return exch + sebi + stamp + stt + brok + gst


# ----------------------------------------------------------------------------
# feature preparation

def _rsi(close: pd.Series, n=14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def _value_area(tp: np.ndarray, vol: np.ndarray, pct=0.70):
    if vol.sum() <= 0:
        return np.nan, np.nan, np.nan
    w = max(np.median(tp) * 0.001, 1e-6)
    lo = tp.min()
    b = ((tp - lo) / w).astype(int)
    hist = np.bincount(b, weights=vol)
    poc = int(hist.argmax())
    tot, acc = hist.sum(), hist[poc]
    i = j = poc
    while acc < pct * tot:
        up = hist[j + 1] if j + 1 < len(hist) else -1
        dn = hist[i - 1] if i - 1 >= 0 else -1
        if up < 0 and dn < 0:
            break
        if up >= dn:
            j += 1; acc += up
        else:
            i -= 1; acc += dn
    return lo + (j + 1) * w, lo + i * w, lo + (poc + 0.5) * w   # vah, val, poc


@dataclass
class Stock:
    sym: str
    sector: str
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray
    mod: np.ndarray
    vwap: np.ndarray
    vwap_sd: np.ndarray
    ema9: np.ndarray
    atr: np.ndarray
    rsi15: np.ndarray
    days: dict = field(default_factory=dict)   # date -> (start, end)


def prep_stock(sym: str, sector: str, df: pd.DataFrame):
    df = df[["open", "high", "low", "close", "volume"]].astype(float).copy()
    idx = df.index
    d = idx.date
    mod = idx.hour * 60 + idx.minute
    tp = (df["high"] + df["low"] + df["close"]) / 3
    v = df["volume"]
    g = pd.Series(d, index=idx)
    cv = v.groupby(g).cumsum()
    cpv = (tp * v).groupby(g).cumsum()
    cpv2 = (tp * tp * v).groupby(g).cumsum()
    vwap = (cpv / cv.replace(0, np.nan)).fillna(tp)
    var = (cpv2 / cv.replace(0, np.nan) - vwap ** 2).clip(lower=0).fillna(0)
    ema9 = df["close"].ewm(span=9, adjust=False).mean()
    prev_c = df["close"].shift()
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev_c).abs(), (df["low"] - prev_c).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / 14, adjust=False).mean()

    # 15-min RSI from completed 15-min bars only
    r15 = df["close"].resample("15min").last().dropna()
    rsi = _rsi(r15)
    avail = pd.DataFrame({"t": r15.index + pd.Timedelta(minutes=15), "rsi": rsi.values})
    left = pd.DataFrame({"t": idx + pd.Timedelta(minutes=5)})
    rsi15 = pd.merge_asof(left, avail, on="t", direction="backward")["rsi"].to_numpy()

    st = Stock(sym, sector, df["open"].to_numpy(), df["high"].to_numpy(), df["low"].to_numpy(),
               df["close"].to_numpy(), v.to_numpy(), np.asarray(mod), vwap.to_numpy(),
               np.sqrt(var).to_numpy(), ema9.to_numpy(), atr.to_numpy(), rsi15)
    pos = np.arange(len(df))
    bounds = pd.Series(pos).groupby(d).agg(["min", "max"])
    st.days = {k: (int(a), int(b) + 1) for k, (a, b) in bounds.iterrows()}

    # ---- daily table: opening-range features + prior-day context
    rows = []
    for day, (s, e) in st.days.items():
        m = st.mod[s:e]
        if len(m) < 4 or m[0] != 555 or m[1] != 560 or m[2] != 565:
            or_ok = False
        else:
            or_ok = True
        vah, val, poc = _value_area(tp.to_numpy()[s:e], st.v[s:e])
        rows.append(dict(
            date=day, or_ok=or_ok,
            or_open=st.o[s], or_high=st.h[s:s + 3].max(), or_low=st.l[s:s + 3].min(),
            or_close=st.c[s + 2], or_vol=st.v[s:s + 3].sum(),
            vwap_or=st.vwap[s + 2], vwap_sd_or=st.vwap_sd[s + 2],
            d_open=st.o[s], d_high=st.h[s:e].max(), d_low=st.l[s:e].min(), d_close=st.c[e - 1],
            d_vol=st.v[s:e].sum(), vah=vah, val=val))
    t = pd.DataFrame(rows).set_index("date")
    t["or_vol_avg20"] = t["or_vol"].shift().rolling(20, min_periods=15).mean()
    t["rvol"] = t["or_vol"] / t["or_vol_avg20"]
    t["ema21"] = t["d_close"].ewm(span=21, adjust=False).mean()
    t["above_21ema"] = (t["d_close"] > t["ema21"]).shift().astype("boolean")
    t["prev_ret"] = (t["d_close"].pct_change() * 100).shift()
    t["prev_vol_ratio"] = (t["d_vol"] / t["d_vol"].rolling(20).mean().shift()).shift()
    t["pd_vah"] = t["vah"].shift()
    t["pd_val"] = t["val"].shift()
    lr = np.log(t["d_close"]).diff()
    t["iv"] = (lr.rolling(20).std() * math.sqrt(252)).shift()
    t["sym"], t["sector"] = sym, sector
    return st, t


def index_open_ret(df: pd.DataFrame) -> pd.DataFrame:
    """Per day: 09:15 open, 09:25-bar close (15-min return) and prior close."""
    d = df.index.date
    mod = df.index.hour * 60 + df.index.minute
    x = pd.DataFrame({"d": d, "mod": mod, "o": df["open"].to_numpy(), "c": df["close"].to_numpy()})
    first = x[x["mod"] == 555].set_index("d")["o"]
    or_c = x[x["mod"] == 565].set_index("d")["c"]
    last = x.groupby("d")["c"].last()
    out = pd.DataFrame({"open": first, "or_close": or_c, "close": last})
    out["ret15"] = (out["or_close"] / out["open"] - 1) * 100
    out["gap"] = (out["open"] / out["close"].shift() - 1) * 100
    return out


# ----------------------------------------------------------------------------
# selection at 09:30

def select_candidates(day_tab: pd.DataFrame, nifty_ret15: float, sector_rank: list, p: Params, rng):
    d = day_tab[day_tab["or_ok"] & day_tab["rvol"].notna() & day_tab["iv"].notna()].copy()
    if d.empty:
        return d
    if p.select == "random":
        k = min(p.max_positions, len(d))
        pick = d.sample(n=k, random_state=int(rng.integers(1 << 31)))
        pick["direction"] = np.where(rng.random(k) < 0.5, "CE", "PE")
        return pick

    d["ret15"] = (d["or_close"] / d["or_open"] - 1) * 100
    d["range_pct"] = (d["or_high"] - d["or_low"]) / d["or_open"] * 100
    d["rs"] = d["ret15"] - nifty_ret15
    d["pos"] = (d["or_close"] - d["or_low"]) / (d["or_high"] - d["or_low"]).replace(0, np.nan)
    bull = (d["or_close"] > d["vwap_or"]) & (d["pos"] >= p.range_pos) & (d["rs"] > p.rs_min)
    bear = (d["or_close"] < d["vwap_or"]) & (d["pos"] <= 1 - p.range_pos) & (d["rs"] < -p.rs_min)
    base = (d["rvol"] >= p.rvol_min) & d["range_pct"].between(p.or_min_pct, p.or_max_pct)

    if p.version == "v2":
        top2, bot2 = set(sector_rank[:2]), set(sector_rank[-2:])
        z = (d["or_close"] - d["vwap_or"]) / d["vwap_sd_or"].replace(0, np.nan)
        d["vwap_z"] = z
        bull &= (d["above_21ema"].fillna(False).astype(bool) & (d["or_close"] > d["pd_vah"])
                 & z.between(0.1, 1.5) & d["sector"].isin(top2))
        bear &= ((~d["above_21ema"].fillna(True).astype(bool)) & (d["or_close"] < d["pd_val"])
                 & z.between(-1.5, -0.1) & d["sector"].isin(bot2))

    c = d[base & (bull | bear)].copy()
    if c.empty:
        return c
    c["direction"] = np.where(c["or_close"] > c["vwap_or"], "CE", "PE")
    rs_rank = c["rs"].abs().rank(pct=True) * 100
    rvol_rank = c["rvol"].rank(pct=True) * 100
    pos_rank = np.where(c["direction"] == "CE", c["pos"], 1 - c["pos"]) * 100

    if p.version == "v1":
        # spec weights 0.40 RS, 0.30 RVOL, 0.20 range position, 0.10 OI (no OI history -> dropped, renormalised)
        c["score"] = (0.40 * rs_rank + 0.30 * rvol_rank + 0.20 * pos_rank) / 0.90
        c = c.sort_values("score", ascending=False).drop_duplicates("sector").head(p.max_positions)
        return c

    # v2 conviction score: 0.25 sponsorship + 0.20 RS + 0.20 RVOL + 0.10 structure
    # (0.25 option-writer component has no history -> dropped, renormalised by 0.75)
    accum = (c["prev_ret"] >= 1.0) & (c["prev_vol_ratio"] >= 1.5)
    distrib = (c["prev_ret"] <= -1.0) & (c["prev_vol_ratio"] >= 1.5)
    spons = np.where(((c["direction"] == "CE") & accum) | ((c["direction"] == "PE") & distrib), 100.0, 50.0)
    struct = np.clip((1.5 - c["vwap_z"].abs()) / 1.5 * 100, 0, 100)
    c["score"] = (0.25 * spons + 0.20 * rs_rank + 0.20 * rvol_rank + 0.10 * struct) / 0.75
    c = c[c["score"] >= p.score_min]
    c = c.sort_values("score", ascending=False).drop_duplicates("sector")
    ce = c[c["direction"] == "CE"].head(2)
    pe = c[c["direction"] == "PE"].head(2)
    return pd.concat([ce, pe]).sort_values("score", ascending=False).head(p.max_positions)


# ----------------------------------------------------------------------------
# simulation

@dataclass
class Pos:
    sym: str
    sector: str
    call: bool
    K: float
    sig: float
    T0days: float
    entry_k: int
    entry_mod: int
    entry_spot: float
    prem_entry: float           # fill incl. slippage
    qty: float
    risk_inr: float
    stop_spot: float
    tgt_spot: float
    be_spot: float
    orh: float
    orl: float
    partial: bool = False
    partial_px: float = 0.0
    peak: float = 0.0
    pending: str | None = None
    done: bool = False
    exit_px: float = 0.0
    exit_mod: int = 0
    exit_spot: float = 0.0
    reason: str = ""


def _T(days_to_exp: float, mod: float) -> float:
    return max(days_to_exp + (930 - mod) / 1440.0, 1e-6) / 365.0


def run(stocks: dict, panel: pd.DataFrame, nifty: pd.DataFrame, sectors: dict,
        vix: pd.Series, p: Params, trade_days=None):
    rng = np.random.default_rng(p.seed)
    by_day = {d: g for d, g in panel.groupby(level=0)}
    sec_ret = pd.DataFrame({k: v["ret15"] for k, v in sectors.items()})
    trades, day_log = [], []
    days = sorted(by_day) if trade_days is None else trade_days

    for day in days:
        if day not in nifty.index or day not in by_day:
            continue
        gap = nifty.at[day, "gap"]
        vx = vix.get(day, np.nan)
        if np.isnan(gap) or abs(gap) > p.gap_skip_pct:
            day_log.append(dict(date=day, status="gap_skip", vix=vx, gap=gap)); continue
        mult = 1.0 if (np.isnan(vx) or vx < p.vix_full) else (0.7 if vx <= p.vix_half else 0.5)

        rank = []
        if day in sec_ret.index:
            rank = sec_ret.loc[day].dropna().sort_values(ascending=False).index.tolist()
        cands = select_candidates(by_day[day], nifty.at[day, "ret15"], rank, p, rng)
        day_log.append(dict(date=day, status="scan", vix=vx, gap=gap, candidates=len(cands)))
        if cands.empty:
            continue

        exp = monthly_expiry(day)
        dte = (exp - day).days
        risk_inr = p.capital * p.risk_pct / 100 * mult
        realized = 0.0
        halted = False
        watch = []
        for _, r in cands.iterrows():
            st = stocks[r["sym"]]
            s, e = st.days[day]
            rt = None
            if p.confirm == "random_time":
                ks = [k for k in range(s + 3, e) if 570 <= st.mod[k] <= p.entry_last_bar]
                rt = int(rng.choice(ks)) if ks else None
            watch.append(dict(st=st, s=s, e=e, call=r["direction"] == "CE", orh=r["or_high"], orl=r["or_low"],
                              iv=max(r["iv"] * p.iv_mult, p.iv_floor), state="watch", rand_k=rt, pos=None))

        for m in range(570, 15 * 60 + 30, 5):
            # ---- manage open positions on bar starting at m
            for w in watch:
                pos: Pos = w["pos"]
                if pos is None or pos.done:
                    continue
                st, k = w["st"], _bar(w, m)
                if k is None:
                    continue
                sig_now = _sig(pos, p, m)
                T = _T(pos.T0days, m + 2.5)
                if m >= p.squareoff or pos.pending:
                    _close(pos, bs_price(st.o[k], pos.K, T, sig_now, p.rate, pos.call), m, st.o[k],
                           pos.pending or "squareoff", p)
                    realized += _pnl(pos, day, p)
                    continue
                first = k == pos.entry_k
                lo_hit = (st.l[k] <= pos.stop_spot) if pos.call else (st.h[k] >= pos.stop_spot)
                hi_hit = (st.h[k] >= pos.tgt_spot) if pos.call else (st.l[k] <= pos.tgt_spot)
                if lo_hit:
                    fill = pos.stop_spot if first else (min(st.o[k], pos.stop_spot) if pos.call else max(st.o[k], pos.stop_spot))
                    _close(pos, bs_price(fill, pos.K, T, sig_now, p.rate, pos.call), m, fill,
                           "breakeven" if pos.partial else "hard_stop", p)
                    realized += _pnl(pos, day, p)
                    continue
                if hi_hit and not pos.partial and p.exit_mode != "hold_pure":
                    fill = pos.tgt_spot if first else (max(st.o[k], pos.tgt_spot) if pos.call else min(st.o[k], pos.tgt_spot))
                    pos.partial = True
                    pos.partial_px = bs_price(fill, pos.K, T, sig_now, p.rate, pos.call) * (1 - p.slippage)
                    pos.stop_spot = pos.be_spot
                # bar close evaluation
                Tc = _T(pos.T0days, m + 5)
                val = bs_price(st.c[k], pos.K, Tc, sig_now, p.rate, pos.call)
                gain = val / pos.prem_entry - 1
                pos.peak = max(pos.peak, gain)
                held = k - pos.entry_k + 1
                c, vw, ema = st.c[k], st.vwap[k], st.ema9[k]
                if p.exit_mode == "hold_pure":
                    pass
                elif pos.partial:
                    if (pos.call and c < ema) or (not pos.call and c > ema):
                        pos.pending = "trail_9ema"
                elif p.exit_mode == "spec":
                    if p.confirm == "random_time":
                        failed = (c < vw) if pos.call else (c > vw)
                    else:
                        lvl_c = pos.orh if p.fail_level == "edge" else 0.5 * (pos.orh + pos.orl)
                        lvl_p = pos.orl if p.fail_level == "edge" else 0.5 * (pos.orh + pos.orl)
                        failed = (c < vw or c < lvl_c) if pos.call else (c > vw or c > lvl_p)
                    if failed:
                        pos.pending = "failed_breakout"
                    elif held >= p.time_stop_bars and pos.peak < p.time_stop_min_gain:
                        pos.pending = "time_stop"
                    elif pos.peak >= p.trail_after and ((pos.call and c < ema) or (not pos.call and c > ema)):
                        pos.pending = "trail_9ema"
                if k == w["e"] - 1 and not pos.done:
                    _close(pos, val, m + 5, c, "eod", p)
                    realized += _pnl(pos, day, p)

            # ---- kill switch on realised + open MTM
            if not halted:
                mtm = 0.0
                for w in watch:
                    pos = w["pos"]
                    if pos is not None and not pos.done:
                        k = _bar(w, m)
                        if k is not None:
                            v = bs_price(w["st"].c[k], pos.K, _T(pos.T0days, m + 5), _sig(pos, p, m), p.rate, pos.call)
                            mtm += _open_pnl(pos, v * (1 - p.slippage))
                if realized + mtm <= -p.capital * p.kill_switch_pct / 100:
                    halted = True
                    for w in watch:
                        if w["pos"] is not None and not w["pos"].done:
                            w["pos"].pending = "kill_switch"

            # ---- entries: signal on bar m close, fill at next bar open
            if halted or m > p.entry_last_bar:
                continue
            for w in watch:
                if w["state"] != "watch":
                    continue
                st, k = w["st"], _bar(w, m)
                if k is None or k + 1 >= w["e"]:
                    continue
                if not _confirm(w, k, p):
                    continue
                w["state"] = "entered"
                k1 = k + 1
                S0 = st.o[k1]
                call = w["call"]
                K = S0 * (1 - p.itm_pct / 100) if call else S0 * (1 + p.itm_pct / 100)
                T = _T(dte, st.mod[k1])
                prem = bs_price(S0, K, T, w["iv"], p.rate, call)
                fill = prem * (1 + p.slippage)
                qty = risk_inr / (p.hard_stop * fill)
                pos = Pos(st.sym, st.sector, call, K, w["iv"], dte, k1, int(st.mod[k1]), S0, fill, qty, risk_inr,
                          stop_spot=spot_for_price(fill * (1 - p.hard_stop), S0, K, T, w["iv"], p.rate, call),
                          tgt_spot=spot_for_price(fill * (1 + p.partial_r * p.hard_stop), S0, K, T, w["iv"], p.rate, call),
                          be_spot=spot_for_price(fill / (1 - p.slippage), S0, K, T, w["iv"], p.rate, call),
                          orh=w["orh"], orl=w["orl"])
                w["pos"] = pos

        for w in watch:
            pos = w["pos"]
            if pos is None:
                continue
            pnl = _pnl(pos, day, p)
            trades.append(dict(date=day, sym=pos.sym, sector=pos.sector, side="CE" if pos.call else "PE",
                               entry_time=_hhmm(pos.entry_mod), exit_time=_hhmm(pos.exit_mod),
                               entry_spot=pos.entry_spot, exit_spot=pos.exit_spot,
                               spot_move_pct=(pos.exit_spot / pos.entry_spot - 1) * 100 * (1 if pos.call else -1),
                               prem_entry=pos.prem_entry, prem_exit=pos.exit_px, partial=pos.partial,
                               iv=pos.sig, vix=vx, size_mult=mult, qty=pos.qty, risk_inr=pos.risk_inr,
                               pnl=pnl, R=pnl / pos.risk_inr, reason=pos.reason))
    return pd.DataFrame(trades), pd.DataFrame(day_log)


def _hhmm(m):
    return f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def _bar(w, m):
    st, s, e = w["st"], w["s"], w["e"]
    k = s + (m - 555) // 5
    if k < e and st.mod[k] == m:
        return k
    hit = np.flatnonzero(st.mod[s:e] == m)
    return s + int(hit[0]) if len(hit) else None


def _sig(pos: Pos, p: Params, m) -> float:
    if p.iv_crush <= 0:
        return pos.sig
    frac = min(max((m - pos.entry_mod) / 60.0, 0.0), 1.0)
    return pos.sig * (1 - p.iv_crush * frac)


def _confirm(w, k, p: Params) -> bool:
    st = w["st"]
    if p.confirm == "random_time":
        return k == w["rand_k"]
    if k - 3 < w["s"]:
        return False
    rng_ = st.h[k] - st.l[k]
    if rng_ <= 0:
        return False
    prev_v = st.v[k - 3:k].mean()
    vol_ok = st.v[k] >= p.vol_mult * prev_v if prev_v > 0 else False
    ext_ok = abs(st.c[k] - st.vwap[k]) <= p.atr_ext * st.atr[k]
    rsi = st.rsi15[k]
    if np.isnan(rsi):
        return False
    if w["call"]:
        ok = (st.c[k] > w["orh"] and st.c[k] > st.vwap[k] and (st.c[k] - st.l[k]) / rng_ >= p.body_min
              and st.vwap[k] > st.vwap[k - 3] and p.rsi_long[0] <= rsi <= p.rsi_long[1])
        if ok and p.version == "v2" and st.vwap_sd[k] > 0:
            z = (st.c[k] - st.vwap[k]) / st.vwap_sd[k]
            ok = 0.0 < z <= 1.5
    else:
        ok = (st.c[k] < w["orl"] and st.c[k] < st.vwap[k] and (st.h[k] - st.c[k]) / rng_ >= p.body_min
              and st.vwap[k] < st.vwap[k - 3] and p.rsi_short[0] <= rsi <= p.rsi_short[1])
        if ok and p.version == "v2" and st.vwap_sd[k] > 0:
            z = (st.c[k] - st.vwap[k]) / st.vwap_sd[k]
            ok = -1.5 <= z < 0.0
    return bool(ok and vol_ok and ext_ok)


def _close(pos: Pos, model_px, m, spot, reason, p: Params):
    pos.exit_px = model_px * (1 - p.slippage)
    pos.exit_mod, pos.exit_spot, pos.reason, pos.done = m, spot, reason, True


def _open_pnl(pos: Pos, px_after_slip):
    if pos.partial:
        return 0.5 * pos.qty * (pos.partial_px - pos.prem_entry) + 0.5 * pos.qty * (px_after_slip - pos.prem_entry)
    return pos.qty * (px_after_slip - pos.prem_entry)


def _pnl(pos: Pos, d, p: Params) -> float:
    if not pos.done:
        return 0.0
    buy = pos.qty * pos.prem_entry
    if pos.partial:
        sell = 0.5 * pos.qty * pos.partial_px + 0.5 * pos.qty * pos.exit_px
        n = 3
    else:
        sell = pos.qty * pos.exit_px
        n = 2
    return sell - buy - order_costs(buy, sell, n, d, p)


# ----------------------------------------------------------------------------
# loading helpers

def load_all(start="2022-01-01", end="2026-12-10"):
    from ..data import fetch
    from ..universe import SECTOR_INDEX, resolve_keys

    keys = resolve_keys()
    stocks, tabs = {}, []
    for sym, info in keys.items():
        df = fetch(info["key"], "minutes", 5, start, end)
        if df.empty:
            continue
        st, t = prep_stock(sym, info["sector"], df)
        stocks[sym] = st
        tabs.append(t)
    panel = pd.concat(tabs).reset_index().set_index(["date"]).sort_index()
    nifty = index_open_ret(fetch("NIFTY", "minutes", 5, start, end))
    sectors = {k: index_open_ret(fetch(v, "minutes", 5, start, end)) for k, v in SECTOR_INDEX.items()}
    vd = fetch("NSE_INDEX|India VIX", "days", 1, start, end)
    vix = pd.Series(vd["open"].to_numpy(), index=vd.index.date)
    return stocks, panel, nifty, sectors, vix


def variant(p: Params, **kw) -> Params:
    return replace(p, **kw)
