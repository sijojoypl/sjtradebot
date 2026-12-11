# NSE morning ORB momentum (stock options): spec and backtest coverage

Source: a Gemini conversation the user shared (Dec 2026). This file restates
its rules and records which ones the backtest implements, approximates or
cannot test.

## Rules

**Universe.** About 60 liquid NSE F&O stocks (`sjbot/universe.py`, 68 names,
each with a sector). F&O ban list exclusion is not modelled.

**Regime (09:15).** India VIX < 16: full size. 16 to 20: 70% size. Above 20:
half size. If Nifty 50 gaps more than 0.8% either way, skip the day.

**09:30 scan** on the 15-minute opening range (first three 5-min bars):
- OR height 0.5% to 2.5% of price
- first-15-min volume >= 1.8x its 20-day average (RVOL)
- long: above VWAP, close in the top 30% of the OR, RS vs Nifty > +0.4%
- short: below VWAP, close in the bottom 30%, RS < -0.4%
- score = 0.40 RS rank + 0.30 RVOL rank + 0.20 range position (+0.10 OI rank in the spec)
- top 4, at most 1 per sector

**Entry (09:35 to 11:30)**, on a completed 5-min candle:
- close above ORH (CE) or below ORL (PE), on the right side of VWAP
- close in the top 30% of the candle (bottom 30% for PE)
- volume >= 1.35x the average of the prior 3 candles
- VWAP sloping the trade's way, close within 1.5x ATR(5m) of VWAP
- 15-min RSI 55 to 75 (CE) or 25 to 45 (PE)
- futures OI rising (spec)
- fill: ATM to 1-strike ITM monthly option (roll if < 5 trading days to expiry)

**Exits.** The code now defaults to holding until 15:15 (`exit_mode="hold"`:
hard stop, 50% at +1.5R with the stop moved to cost and a 9-EMA trail on the
runner, everything else out at 15:15). `exit_mode="hold_pure"` keeps only the
hard stop and 15:15. `exit_mode="spec"` runs the original exits below. See
`REPORT.md` for all three.

Original spec exits, checked on every 5-min close unless noted:
- hard option stop at -30% of premium (intrabar). This is 1R.
- failed breakout: close back inside the OR or across VWAP
- time stop: after 4 bars, exit if the premium never reached +8%
- book 50% at +1.5R (+45% premium) and move the stop to cost; the runner
  trails the 5-min 9-EMA
- once the premium has been up 15%, a close through the 9-EMA exits
- square off at 15:15; kill switch at -2% of capital for the day

**Sizing.** Risk 0.5% to 1% of capital per trade (0.75% used), from the
distance to the option stop.

**"Institutional" upgrade (v2)** adds: daily 21-EMA posture, break of the
prior-day value area (VAH/VAL), sector index in the top 2 (CE) or bottom 2
(PE), VWAP z-score 0.1 to 1.5 SD, prior-day delivery accumulation, option
chain OI walls and writer unwinding, futures CVD, FII/Pro participant OI
slot caps, conviction score >= 72.

## What the backtest covers

| Rule | Status |
|---|---|
| VIX sizing, Nifty gap skip | implemented (VIX daily open) |
| OR height, RVOL, VWAP side, range position, RS vs Nifty | implemented |
| Score, top 4, 1 per sector | implemented; the 10% OI term is dropped and weights renormalised |
| Breakout close, body, volume, VWAP slope, ATR cap, 15-min RSI | implemented (RSI from completed 15-min bars) |
| Futures OI confirmation | **not testable**: no free history of expired futures |
| Option prices, spread filter | **modelled**: Black-Scholes, IV = 20-day realised vol x 1.10, strike 0.5% ITM, 0.5% slippage per side |
| Hard stop, partial at 1.5R, breakeven, 9-EMA trail, time stop, failed breakout | implemented (`exit_mode="spec"`); default is the hold-to-15:15 exit |
| 15:15 square-off, 2% kill switch | implemented |
| Costs | brokerage Rs 20/order + GST, exchange 0.035%, stamp, STT on sell premium (0.0625% to Sep 2024, 0.1% to Mar 2026, 0.15% after) |
| v2: 21-EMA, prior-day value area, sector top/bottom 2, VWAP SD band | implemented |
| v2: delivery accumulation | **proxy**: prior-day move >= 1% on >= 1.5x average volume (total volume, not delivery) |
| v2: option walls, writer unwinding, futures CVD, participant OI | **not testable**: no history; FII bias set to neutral (2 CE + 2 PE slots) |
| v2: score >= 72 | applied to the score built from the testable parts, renormalised |

Data: Upstox v3 history API, 5-min candles, Jan 2022 to Dec 2026.
