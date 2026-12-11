"""Backtest the NSE morning ORB momentum options strategy and test for an edge.

    python -m sjbot.run_orb                # full study, writes sjbot/reports/
    python -m sjbot.run_orb --quick        # v1 + v2 only, no null model

Edge tests:
  * expectancy in R after modelled option costs, with t-stat and bootstrap CI
  * year-by-year stability
  * random-entry null: random stock, random direction, random time in the
    same entry window, same exits, sizing and costs. p-value = share of
    random samples (same trade count) whose mean R >= the strategy's.
  * cost / IV sensitivity
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .strategies import orb_momentum as orb

OUT = Path(__file__).resolve().parent / "reports"


def summarize(t: pd.DataFrame, p: orb.Params, n_days: int) -> dict:
    if t.empty:
        return {"trades": 0}
    pnl, R = t["pnl"].to_numpy(), t["R"].to_numpy()
    daily = t.groupby("date")["pnl"].sum()
    eq = daily.cumsum()
    dd = (eq - eq.cummax()).min()
    years = n_days / 248
    daily_full = np.r_[daily.to_numpy(), np.zeros(max(n_days - len(daily), 0))]
    sharpe = np.sqrt(248) * daily_full.mean() / daily_full.std() if daily_full.std() > 0 else np.nan
    rng = np.random.default_rng(1)
    boot = rng.choice(R, size=(4000, len(R)), replace=True).mean(axis=1)
    wins, losses = pnl[pnl > 0], pnl[pnl <= 0]
    return {
        "trades": len(t),
        "trades_per_month": round(len(t) / (years * 12), 1),
        "win_rate_%": round(100 * (pnl > 0).mean(), 1),
        "avg_R": round(R.mean(), 3),
        "median_R": round(float(np.median(R)), 3),
        "t_stat": round(R.mean() / (R.std(ddof=1) / np.sqrt(len(R))), 2) if len(R) > 1 else np.nan,
        "boot95_avg_R": [round(float(np.percentile(boot, 2.5)), 3), round(float(np.percentile(boot, 97.5)), 3)],
        "profit_factor": round(wins.sum() / -losses.sum(), 2) if losses.sum() < 0 else None,
        "avg_win_R": round(R[R > 0].mean(), 2) if (R > 0).any() else 0,
        "avg_loss_R": round(R[R <= 0].mean(), 2) if (R <= 0).any() else 0,
        "net_pnl_inr": round(pnl.sum()),
        "return_on_capital_%": round(100 * pnl.sum() / p.capital, 1),
        "annual_return_%": round(100 * pnl.sum() / p.capital / years, 1),
        "max_dd_%": round(100 * dd / p.capital, 1),
        "sharpe": round(sharpe, 2),
        "partial_hit_%": round(100 * t["partial"].mean(), 1),
        "avg_spot_move_%": round(t["spot_move_pct"].mean(), 3),
        "CE_avg_R": round(t.loc[t.side == "CE", "R"].mean(), 3) if (t.side == "CE").any() else None,
        "PE_avg_R": round(t.loc[t.side == "PE", "R"].mean(), 3) if (t.side == "PE").any() else None,
        "exit_reasons_%": (t["reason"].value_counts(normalize=True) * 100).round(1).to_dict(),
    }


def by_year(t: pd.DataFrame, p: orb.Params) -> pd.DataFrame:
    if t.empty:
        return pd.DataFrame()
    y = pd.to_datetime(t["date"]).dt.year
    g = t.groupby(y)
    return pd.DataFrame({
        "trades": g.size(),
        "win_%": g["pnl"].apply(lambda x: round(100 * (x > 0).mean(), 1)),
        "avg_R": g["R"].mean().round(3),
        "net_pnl_inr": g["pnl"].sum().round(0),
        "ret_%": (g["pnl"].sum() / p.capital * 100).round(1),
    })


def null_test(strat: pd.DataFrame, pool: pd.DataFrame, n=5000, seed=3) -> dict:
    if strat.empty or pool.empty:
        return {}
    rng = np.random.default_rng(seed)
    R = pool["R"].to_numpy()
    means = rng.choice(R, size=(n, len(strat)), replace=True).mean(axis=1)
    s = strat["R"].mean()
    return {"strategy_avg_R": round(s, 3), "random_avg_R": round(R.mean(), 3),
            "random_95pct_of_means": round(float(np.percentile(means, 95)), 3),
            "p_value": round(float((means >= s).mean()), 4), "random_trades_pool": len(R)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--null-runs", type=int, default=4)
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)

    t0 = time.time()
    stocks, panel, nifty, sectors, vix = orb.load_all()
    days = sorted(set(panel.index))
    n_days = len(days)
    print(f"loaded {len(stocks)} stocks, {n_days} days in {time.time() - t0:.0f}s", flush=True)

    base = orb.Params()                       # exit_mode="hold"
    SPEC = orb.variant(base, exit_mode="spec")
    PURE = orb.variant(base, exit_mode="hold_pure")
    runs = {
        "v1": orb.variant(base, version="v1"),
        "v2": orb.variant(base, version="v2"),
        "v1_hold_pure": orb.variant(PURE, version="v1"),
        "v2_hold_pure": orb.variant(PURE, version="v2"),
    }
    if not a.quick:
        runs.update({
            "v1_slip1pct": orb.variant(base, version="v1", slippage=0.01),
            "v1_ivcrush5": orb.variant(base, version="v1", iv_crush=0.05),
            "v1_ivcrush10": orb.variant(base, version="v1", iv_crush=0.10),
            "v1_hold_pure_slip1pct": orb.variant(PURE, version="v1", slippage=0.01),
            "v1_hold_pure_ivcrush5": orb.variant(PURE, version="v1", iv_crush=0.05),
            "v1_hold_pure_ivcrush10": orb.variant(PURE, version="v1", iv_crush=0.10),
            "v2_slip1pct": orb.variant(base, version="v2", slippage=0.01),
            "v2_ivcrush10": orb.variant(base, version="v2", iv_crush=0.10),
            # original Gemini exits, for reference
            "v1_spec": orb.variant(SPEC, version="v1"),
            "v2_spec": orb.variant(SPEC, version="v2"),
        })

    results, trades = {}, {}
    for name, p in runs.items():
        t1 = time.time()
        t, log = orb.run(stocks, panel, nifty, sectors, vix, p)
        trades[name] = t
        results[name] = summarize(t, p, n_days)
        t.to_csv(OUT / f"trades_{name}.csv", index=False)
        print(f"{name}: {results[name].get('trades')} trades, avg R {results[name].get('avg_R')}, "
              f"net {results[name].get('net_pnl_inr')} ({time.time() - t1:.0f}s)", flush=True)
        if name in ("v1", "v2", "v1_hold_pure", "v2_hold_pure", "v1_spec"):
            gaps = (log["status"] == "gap_skip").sum() if not log.empty else 0
            results[name]["days_skipped_gap"] = int(gaps)
            results[name]["by_year"] = by_year(t, p).reset_index().to_dict(orient="records")

    if not a.quick:
        for tag, cfg, tests in (("_hold", base, ("v1", "v2")),
                                ("_hold_pure", PURE, ("v1_hold_pure", "v2_hold_pure")),
                                ("_spec", SPEC, ("v1_spec", "v2_spec"))):
            pool = []
            for s in range(a.null_runs):
                p = orb.variant(cfg, version="v1", select="random", confirm="random_time", seed=100 + s)
                t, _ = orb.run(stocks, panel, nifty, sectors, vix, p)
                pool.append(t)
                print(f"null{tag} run {s}: {len(t)} trades, avg R {t['R'].mean():.3f}", flush=True)
            pool = pd.concat(pool)
            results[f"null_random_entry{tag}"] = summarize(pool, cfg, n_days * a.null_runs)
            for name in tests:
                results[f"null_test_{name}"] = null_test(trades[name], pool)

    (OUT / "results.json").write_text(json.dumps(results, indent=2, default=str))
    print(json.dumps(results, indent=2, default=str))


if __name__ == "__main__":
    main()
