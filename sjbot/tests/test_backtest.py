"""Accounting checks for the backtest engine on hand-made candles."""

import numpy as np
import pandas as pd
import pytest

from sjbot import backtest as bt


def frame(rows, start="2025-01-06 09:15", freq="5min"):
    idx = pd.date_range(start, periods=len(rows), freq=freq)
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)


def zero_cost(**kw):
    return bt.Config(capital=100_000, qty=1, slippage_bps=0, cost_bps=0, fixed_per_order=0, **kw)


def test_target_hit_long_fills_next_open():
    df = frame([(100, 101, 99, 100), (100, 101, 99, 100.5), (101, 106, 100, 105), (105, 106, 104, 105)])
    sig = pd.DataFrame(index=df.index)
    sig["long_entry"] = [True, False, False, False]
    sig["stop_dist"] = 3.0
    sig["target_dist"] = 4.0
    t = bt.run(df, sig, zero_cost()).trades
    assert len(t) == 1
    assert t.loc[0, "entry"] == 100          # bar 1 open
    assert t.loc[0, "exit"] == 104           # target 100 + 4, hit in bar 2
    assert t.loc[0, "reason"] == "target"
    assert t.loc[0, "pnl"] == pytest.approx(4)


def test_stop_wins_when_both_levels_touched():
    df = frame([(100, 100, 100, 100), (100, 105, 96, 100), (100, 100, 100, 100)])
    sig = pd.DataFrame(index=df.index)
    sig["long_entry"] = [True, False, False]
    sig["stop_dist"] = 2.0
    sig["target_dist"] = 2.0
    t = bt.run(df, sig, zero_cost()).trades
    assert t.loc[0, "reason"] == "stop" and t.loc[0, "pnl"] == pytest.approx(-2)


def test_gap_through_stop_fills_at_open():
    df = frame([(100, 100, 100, 100), (100, 101, 99.5, 100), (95, 96, 94, 95)])
    sig = pd.DataFrame(index=df.index)
    sig["long_entry"] = [True, False, False]
    sig["stop_dist"] = 2.0
    t = bt.run(df, sig, zero_cost()).trades
    assert t.loc[0, "exit"] == 95 and t.loc[0, "reason"] == "stop"


def test_short_and_costs():
    df = frame([(100, 100, 100, 100), (100, 100, 100, 100), (90, 90, 90, 90), (90, 90, 90, 90)])
    sig = pd.DataFrame(index=df.index)
    sig["short_entry"] = [True, False, False, False]
    sig["short_exit"] = [False, True, False, False]
    cfg = bt.Config(capital=100_000, qty=10, slippage_bps=0, cost_bps=10, fixed_per_order=20)
    t = bt.run(df, sig, cfg).trades
    # entered at 100 (bar1 open), exit at bar2 open 90 -> +10 pts * 10
    costs = (100 * 10 + 90 * 10) * 10 / 1e4 + 40
    assert t.loc[0, "pnl"] == pytest.approx(100 - costs)


def test_intraday_squareoff_and_no_overnight():
    rows = [(100, 100, 100, 100)] * 5
    df1 = frame(rows, start="2025-01-06 15:00")   # 15:00..15:20
    df2 = frame(rows, start="2025-01-07 09:15")
    df = pd.concat([df1, df2])
    sig = pd.DataFrame(index=df.index)
    sig["long_entry"] = False
    sig.iloc[0, 0] = True       # signal at 15:00 -> but entry 15:05 >= last_entry 14:45, rejected
    res = bt.run(df, sig, zero_cost())
    assert res.trades.empty

    sig2 = pd.DataFrame(index=df.index)
    sig2["long_entry"] = False
    df3 = frame([(100, 100, 100, 100)] * 80, start="2025-01-08 09:15")  # full day of 5m bars
    sig3 = pd.DataFrame({"long_entry": [True] + [False] * 79}, index=df3.index)
    t = bt.run(df3, sig3, zero_cost()).trades
    assert len(t) == 1 and t.loc[0, "reason"] == "squareoff"
    assert t.loc[0, "exit_time"].strftime("%H:%M") == "15:15"


def test_trailing_stop_locks_profit():
    df = frame([(100, 100, 100, 100), (100, 110, 100, 110), (110, 111, 104, 105), (105, 105, 105, 105)])
    sig = pd.DataFrame(index=df.index)
    sig["long_entry"] = [True, False, False, False]
    sig["stop_dist"] = 5.0
    sig["trail_dist"] = 5.0
    t = bt.run(df, sig, zero_cost()).trades
    # after bar1 high 110, stop trails to 105; bar2 low 104 -> exit 105
    assert t.loc[0, "exit"] == 105 and t.loc[0, "pnl"] == pytest.approx(5)


def test_random_entry_test_runs():
    rng = np.random.default_rng(0)
    p = 100 + np.cumsum(rng.normal(0, 0.2, 75 * 20))
    idx = pd.DatetimeIndex(np.concatenate([
        pd.date_range(f"2025-02-{d:02d} 09:15", periods=75, freq="5min") for d in range(3, 23)]))
    df = pd.DataFrame({"open": p, "high": p + 0.1, "low": p - 0.1, "close": p}, index=idx)
    sig = pd.DataFrame({"long_entry": idx.strftime("%H:%M") == "10:00"}, index=idx)
    sig["stop_dist"] = 1.0
    res = bt.run(df, sig, zero_cost())
    out = bt.random_entry_test(df, res, n_sims=50)
    assert 0 <= out["p_value"] <= 1
