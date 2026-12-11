"""Bar-by-bar backtest engine with costs, stops, targets and intraday square-off.

No look-ahead: a signal computed on bar *i* (using data up to its close) is
filled at the open of bar *i+1*. Stops and targets are checked inside each bar
with the high/low; if both are touched in the same bar the stop is assumed to
fill first (the pessimistic case). A bar that gaps through a level fills at its
open.

A strategy returns a DataFrame aligned to the candles with these columns
(any missing column is treated as False / NaN):

  long_entry, short_entry   bool  enter at next open
  long_exit,  short_exit    bool  exit at next open
  stop_dist                 float stop distance in points from the fill price
  target_dist               float target distance in points from the fill price
  trail_dist                float trailing-stop distance in points (optional)
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


@dataclass
class Config:
    capital: float = 500_000.0     # INR
    qty: int = 75                  # units per trade (NIFTY lot = 75; BANKNIFTY = 35)
    intraday: bool = True
    last_entry: str = "14:45"      # no new entries from this bar start
    squareoff: str = "15:15"       # flat at the open of this bar
    slippage_bps: float = 1.0      # per side, on price
    cost_bps: float = 2.5          # per side: STT, exchange, SEBI, stamp, GST (approx, futures)
    fixed_per_order: float = 20.0  # INR brokerage per order
    allow_short: bool = True


@dataclass
class Result:
    trades: pd.DataFrame
    equity: pd.Series              # equity marked at each trade exit
    daily_pnl: pd.Series
    config: Config
    stats: dict = field(default_factory=dict)


def _col(sig: pd.DataFrame, name: str, default) -> np.ndarray:
    if name in sig:
        return sig[name].to_numpy()
    return np.full(len(sig), default)


def run(df: pd.DataFrame, sig: pd.DataFrame, cfg: Config | None = None) -> Result:
    cfg = cfg or Config()
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    ts = df.index
    n = len(df)

    le = _col(sig, "long_entry", False).astype(bool)
    se = _col(sig, "short_entry", False).astype(bool) & cfg.allow_short
    lx = _col(sig, "long_exit", False).astype(bool)
    sx = _col(sig, "short_exit", False).astype(bool)
    sd = _col(sig, "stop_dist", np.nan).astype(float)
    td = _col(sig, "target_dist", np.nan).astype(float)
    tr = _col(sig, "trail_dist", np.nan).astype(float)

    day = ts.normalize()
    tod = ts.strftime("%H:%M")
    last_bar_of_day = np.r_[day[1:] != day[:-1], True]
    slip = cfg.slippage_bps / 1e4

    trades = []
    pos = 0                      # +1 long, -1 short, 0 flat
    entry_px = stop = target = trail = np.nan
    entry_i = -1

    def close_trade(i, px, reason):
        nonlocal pos
        fill = px * (1 - slip) if pos == 1 else px * (1 + slip)
        gross_pts = (fill - entry_px) * pos
        notional_in = entry_px * cfg.qty
        notional_out = fill * cfg.qty
        costs = (notional_in + notional_out) * cfg.cost_bps / 1e4 + 2 * cfg.fixed_per_order
        pnl = gross_pts * cfg.qty - costs
        trades.append(dict(entry_time=ts[entry_i], exit_time=ts[i], side="long" if pos == 1 else "short",
                           entry=entry_px, exit=fill, qty=cfg.qty, points=gross_pts,
                           costs=costs, pnl=pnl, ret_pct=100 * pnl / notional_in,
                           bars=i - entry_i + 1, reason=reason))
        pos = 0

    for i in range(1, n):
        p = i - 1  # signal bar

        # 1) exits at this bar's open from previous bar's signal / square-off
        if pos != 0:
            if cfg.intraday and day[i] != day[entry_i]:
                # should not happen (we flatten on last bar), kept as a guard
                close_trade(p, c[p], "eod")
            elif cfg.intraday and tod[i] >= cfg.squareoff:
                close_trade(i, o[i], "squareoff")
            elif (pos == 1 and lx[p]) or (pos == -1 and sx[p]):
                close_trade(i, o[i], "signal")

        # 2) entries at this bar's open
        if pos == 0 and (le[p] or se[p]):
            ok = True
            if cfg.intraday:
                ok = day[i] == day[p] and tod[i] < cfg.last_entry
            if ok:
                pos = 1 if le[p] else -1
                raw = o[i]
                entry_px = raw * (1 + slip) if pos == 1 else raw * (1 - slip)
                entry_i = i
                stop = entry_px - pos * sd[p] if not np.isnan(sd[p]) else np.nan
                target = entry_px + pos * td[p] if not np.isnan(td[p]) else np.nan
                trail = tr[p]

        # 3) intrabar stop / target
        if pos == 1:
            if not np.isnan(stop) and l[i] <= stop:
                close_trade(i, min(o[i], stop) if i != entry_i else stop, "stop")
            elif not np.isnan(target) and h[i] >= target:
                close_trade(i, max(o[i], target) if i != entry_i else target, "target")
        elif pos == -1:
            if not np.isnan(stop) and h[i] >= stop:
                close_trade(i, max(o[i], stop) if i != entry_i else stop, "stop")
            elif not np.isnan(target) and l[i] <= target:
                close_trade(i, min(o[i], target) if i != entry_i else target, "target")

        # 4) trail the stop using this bar's extreme (takes effect next bar)
        if pos != 0 and not np.isnan(trail):
            if pos == 1:
                stop = np.nanmax([stop, h[i] - trail])
            else:
                stop = np.nanmin([stop, l[i] + trail])

        # 5) intraday: never carry overnight
        if pos != 0 and cfg.intraday and last_bar_of_day[i]:
            close_trade(i, c[i], "eod")

    if pos != 0:
        close_trade(n - 1, c[-1], "end")

    tdf = pd.DataFrame(trades)
    if tdf.empty:
        eq = pd.Series([cfg.capital], index=[ts[0]])
        daily = pd.Series(dtype=float)
    else:
        eq = cfg.capital + tdf.set_index("exit_time")["pnl"].cumsum()
        daily = tdf.groupby(tdf["exit_time"].dt.normalize())["pnl"].sum()
    res = Result(tdf, eq, daily, cfg)
    res.stats = stats(res, df)
    return res


def stats(res: Result, df: pd.DataFrame) -> dict:
    t, cfg = res.trades, res.config
    if t.empty:
        return {"trades": 0}
    pnl = t["pnl"].to_numpy()
    wins, losses = pnl[pnl > 0], pnl[pnl <= 0]

    # daily series over every trading day in the data (flat days = 0)
    all_days = pd.Index(df.index.normalize().unique())
    daily = res.daily_pnl.reindex(all_days, fill_value=0.0)
    daily_ret = daily / cfg.capital
    sharpe = np.sqrt(252) * daily_ret.mean() / daily_ret.std() if daily_ret.std() > 0 else np.nan

    eq = cfg.capital + daily.cumsum()
    dd = eq - eq.cummax()
    years = max((df.index[-1] - df.index[0]).days / 365.25, 1e-9)
    final = cfg.capital + pnl.sum()
    if years < 0.25:
        cagr = np.nan
    else:
        cagr = (final / cfg.capital) ** (1 / years) - 1 if final > 0 else -1.0

    mean, sd = pnl.mean(), pnl.std(ddof=1) if len(pnl) > 1 else np.nan
    tstat = mean / (sd / np.sqrt(len(pnl))) if sd and sd > 0 else np.nan
    rng = np.random.default_rng(7)
    boot = rng.choice(pnl, size=(5000, len(pnl)), replace=True).mean(axis=1)

    return {
        "trades": int(len(t)),
        "trades_per_month": round(len(t) / (years * 12), 1),
        "win_rate_%": round(100 * len(wins) / len(pnl), 1),
        "avg_win_inr": round(wins.mean(), 0) if len(wins) else 0,
        "avg_loss_inr": round(losses.mean(), 0) if len(losses) else 0,
        "payoff_ratio": round(wins.mean() / -losses.mean(), 2) if len(wins) and len(losses) and losses.mean() < 0 else np.nan,
        "profit_factor": round(wins.sum() / -losses.sum(), 2) if losses.sum() < 0 else np.inf,
        "expectancy_inr": round(mean, 0),
        "expectancy_pts_gross": round(t["points"].mean(), 2),
        "avg_cost_inr": round(t["costs"].mean(), 0),
        "net_pnl_inr": round(pnl.sum(), 0),
        "return_on_capital_%": round(100 * pnl.sum() / cfg.capital, 1),
        "cagr_%": round(100 * cagr, 1),
        "sharpe_daily_ann": round(sharpe, 2),
        "max_dd_inr": round(dd.min(), 0),
        "max_dd_%_of_capital": round(100 * dd.min() / cfg.capital, 1),
        "t_stat_mean_trade": round(tstat, 2),
        "boot95_mean_trade_inr": (round(np.percentile(boot, 2.5), 0), round(np.percentile(boot, 97.5), 0)),
        "exit_reasons": t["reason"].value_counts().to_dict(),
    }


def by_year(res: Result) -> pd.DataFrame:
    t = res.trades
    if t.empty:
        return pd.DataFrame()
    g = t.groupby(t["exit_time"].dt.year)
    return pd.DataFrame({
        "trades": g.size(),
        "win_rate_%": g["pnl"].apply(lambda x: round(100 * (x > 0).mean(), 1)),
        "net_pnl_inr": g["pnl"].sum().round(0),
        "pf": g["pnl"].apply(lambda x: round(x[x > 0].sum() / -x[x <= 0].sum(), 2) if (x <= 0).any() and x[x <= 0].sum() < 0 else np.inf),
    })


def random_entry_test(df: pd.DataFrame, res: Result, n_sims: int = 1000, seed: int = 11) -> dict:
    """Is the strategy better than random timing?

    Each simulation keeps the strategy's trade count, sides and holding times
    but picks random entry bars (same-day exits when intraday), exiting at the
    close after the same number of bars, with the same costs. Returns the share
    of random runs whose net PnL is at least the strategy's (a p-value).
    """
    t, cfg = res.trades, res.config
    if t.empty:
        return {}
    rng = np.random.default_rng(seed)
    o, c = df["open"].to_numpy(float), df["close"].to_numpy(float)
    day = df.index.normalize()
    day_id = pd.factorize(day)[0]
    tod = df.index.strftime("%H:%M")
    n = len(df)
    eligible = np.flatnonzero(tod < cfg.last_entry) if cfg.intraday else np.arange(n - 1)
    sides = np.where(t["side"].to_numpy() == "long", 1, -1)
    hold = t["bars"].to_numpy()
    slip, cost = cfg.slippage_bps / 1e4, cfg.cost_bps / 1e4

    totals = np.empty(n_sims)
    for s in range(n_sims):
        ent = rng.choice(eligible, size=len(t), replace=True)
        ext = np.minimum(ent + hold - 1, n - 1)
        if cfg.intraday:  # clip to the last bar of the entry day
            same = day_id[ext] == day_id[ent]
            while not same.all():
                ext = np.where(same, ext, ext - 1)
                same = day_id[ext] == day_id[ent]
        e_px = o[ent] * (1 + slip * sides)
        x_px = c[ext] * (1 - slip * sides)
        gross = (x_px - e_px) * sides * cfg.qty
        costs = (e_px + x_px) * cfg.qty * cost + 2 * cfg.fixed_per_order
        totals[s] = (gross - costs).sum()

    actual = t["pnl"].sum()
    return {
        "strategy_net_pnl": round(actual, 0),
        "random_median_pnl": round(float(np.median(totals)), 0),
        "random_95th_pct": round(float(np.percentile(totals, 95)), 0),
        "p_value": round(float((totals >= actual).mean()), 4),
    }
