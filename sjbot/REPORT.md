# Backtest report: NSE morning ORB momentum (stock options)

Run: Dec 2026. Reproduce with `python -m sjbot.run_orb` then
`python -m sjbot.diagnostics`. Raw numbers are in `reports/results.json` and
the per-trade CSVs.

## Verdict

Exits now hold to 15:15 (the default). That beats Gemini's original exits:
v1 goes from -0.050R to +0.083R per trade. It is still not an edge I would
trade:

- The result is within noise: t = 1.37, and the 95% CI of average R runs from
  -0.036 to +0.201.
- If implied volatility falls 5% while the trade is open, the average drops
  to -0.052R. The option P&L rests on a modelled IV that cannot be checked
  without real option prices.
- Priced as stock futures, with no option model, the same trades earn
  +0.052% each after costs at 2 bp slippage (t = 0.61). At 5 bp slippage
  they earn nothing.
- 2024 lost money. v2 still trades only 13 times in five years.
- The hold exit was chosen after seeing this data, so the p-value against
  random entries (0.026) overstates the case.

## Setup

- Data: Upstox v3 5-min candles, 3 Jan 2022 to 10 Dec 2026 (1,222 sessions),
  68 liquid F&O stocks, Nifty 50, 10 sector indices, India VIX daily open
- Entries: unchanged from the spec (see `STRATEGY.md`)
- Capital Rs 10 lakh fixed, 0.75% risk per trade, 1R = 30% of premium (hard
  option stop), fractional lots
- Option P&L is modelled: Black-Scholes on the real spot path, monthly
  expiry (roll inside 5 trading days), strike 0.5% ITM, IV = 20-day realised
  vol x 1.10, constant unless an IV-drop row says otherwise
- Costs: 0.5% slippage per side on premium, Rs 20 per order + GST, exchange
  0.035%, stamp duty, STT on sell premium by date (0.0625%, 0.1% from Oct
  2024, 0.15% from Apr 2026)

## Exit modes

| Mode | Exits |
|---|---|
| `hold` (default) | hard -30% premium stop; book 50% at +1.5R, stop to cost, runner trails the 5-min 9-EMA; everything else exits at 15:15 |
| `hold_pure` | hard -30% premium stop or 15:15, nothing else |
| `spec` | Gemini's original exits: failed breakout, 20-min time stop, 9-EMA trail, partial at 1.5R |

All modes keep the 2% daily kill switch.

## Results

| Variant | Trades | Win % | Avg R | t | 95% CI avg R | PF | Net Rs | %/yr | Max DD % |
|---|---|---|---|---|---|---|---|---|---|
| **v1 hold** | 163 | 50.9 | +0.083 | +1.37 | -0.036 to +0.201 | 1.34 | +101,107 | +2.1 | -2.7 |
| v1 hold, 1% slippage | 163 | 50.3 | +0.052 | +0.86 | -0.065 to +0.169 | 1.21 | +66,711 | +1.4 | -2.9 |
| v1 hold, IV -5% in trade | 163 | 45.4 | -0.052 | -0.86 | -0.170 to +0.066 | 0.87 | -49,181 | -1.0 | -7.8 |
| v1 hold, IV -10% in trade | 163 | 35.6 | -0.186 | -3.05 | -0.305 to -0.068 | 0.57 | -198,958 | -4.0 | -21.6 |
| v1 hold_pure | 163 | 50.9 | +0.081 | +1.29 | -0.040 to +0.209 | 1.34 | +102,257 | +2.1 | -2.3 |
| v1 hold_pure, 1% slippage | 163 | 50.3 | +0.049 | +0.78 | -0.072 to +0.175 | 1.21 | +65,772 | +1.3 | -2.8 |
| v1 hold_pure, IV -5% | 163 | 45.4 | -0.054 | -0.85 | -0.175 to +0.073 | 0.87 | -48,375 | -1.0 | -7.2 |
| v1 hold_pure, IV -10% | 163 | 35.6 | -0.188 | -2.97 | -0.310 to -0.061 | 0.58 | -198,483 | -4.0 | -21.4 |
| v2 hold | 13 | 46.2 | -0.039 | -0.20 | -0.395 to +0.332 | 0.86 | -3,561 | -0.1 | -1.5 |
| v2 hold_pure | 13 | 46.2 | -0.030 | -0.15 | -0.394 to +0.354 | 0.90 | -2,669 | -0.1 | -1.5 |
| v2 hold, IV -10% | 13 | 23.1 | -0.295 | -1.50 | -0.653 to +0.083 | 0.36 | -28,043 | -0.6 | -2.6 |
| v1 spec (reference) | 163 | 27.0 | -0.050 | -1.85 | -0.099 to +0.005 | 0.63 | -56,159 | -1.1 | -6.7 |
| v2 spec (reference) | 13 | 23.1 | -0.096 | -2.07 | -0.175 to -0.002 | 0.27 | -8,768 | -0.2 | -0.7 |

Exit mix, v1 hold: 15:15 square-off 77%, hard stop 13%, runner trail 10%.
The +1.5R partial fired on 12% of trades.

### By year (avg R)

| Year | Trades | v1 hold | v1 hold_pure | v1 spec |
|---|---|---|---|---|
| 2022 | 34 | +0.121 | +0.163 | -0.086 |
| 2023 | 38 | +0.024 | +0.062 | -0.069 |
| 2024 | 29 | -0.020 | -0.042 | -0.098 |
| 2025 | 38 | +0.152 | +0.091 | +0.016 |
| 2026 | 24 | +0.137 | +0.131 | -0.010 |

### Random-entry null

The null picks random stocks, a random side and a random bar between 09:30
and 11:30. It uses the same exit mode, sizing and costs, with four runs of
4,356 trades each. The p-value is the share of random 163-trade samples whose
average R is at least the strategy's.

| Test | Strategy avg R | Random avg R | p-value |
|---|---|---|---|
| v1 hold | +0.083 | -0.021 | 0.026 |
| v1 hold_pure | +0.081 | -0.015 | 0.046 |
| v2 hold | -0.039 | -0.021 | 0.53 |
| v1 spec | -0.050 | -0.043 | 0.64 |

### Same trades as stock futures (no option model)

These are the v1 hold_pure entries and exits, priced on the underlying. Costs
are STT on the sell leg by date (0.0125%, 0.02% from Oct 2024, 0.05% from Apr
2026), exchange, GST and stamp duty, plus slippage.

| Slippage per side | Net per trade | Median | Hit % | t | 5-yr total (1x notional) |
|---|---|---|---|---|---|
| 2 bp | +0.052% | +0.041% | 51 | +0.61 | +8.4% |
| 5 bp | -0.008% | -0.019% | 49 | -0.10 | -1.4% |

By year at 2 bp: 2022 +0.195%, 2023 +0.035%, 2024 -0.145%, 2025 +0.052%,
2026 +0.111%.

### Do the entries predict direction? (spot only, before costs)

| Horizon after entry | Mean | Median | Hit % | t |
|---|---|---|---|---|
| 15 min | -0.008% | -0.038% | 44 | -0.28 |
| 30 min | +0.024% | +0.032% | 53 | +0.65 |
| 60 min | +0.063% | 0.000% | 50 | +1.41 |
| 120 min | +0.154% | +0.090% | 56 | +2.21 |
| 15:10 close | +0.126% | +0.120% | 54 | +1.32 |

A plain ORB (first 5-min close outside the opening range on the right side
of VWAP, all 68 stocks, held to 15:15) averaged +0.028% over 67,430 trades.
That is real (t = 5.6) but smaller than the round-trip cost of trading it.

## Why holding helps, and why it is still not enough

The original exits closed 88% of trades within about 20 minutes. The first
15 minutes after a breakout go nowhere on average, while the small drift in
the trade's favour builds over the next two hours. Holding captures that
drift.

The drift is about 0.12% of spot before costs. Through an ATM option that
is roughly +2.5% of premium per trade after costs (+0.083R). A 5% relative
drop in IV takes about 4 to 5% off an ATM premium, which is more than the
whole gain. In futures the drift is about 5 bp after costs, and slightly
worse execution erases it.

## Limits of this test

- Option premiums are modelled. Real spreads, IV changes after the open and
  skew are not in the data, and the IV rows show they decide the outcome.
- Futures OI, option-chain walls and writer unwinding, futures CVD, delivery
  % and FII/Pro participant OI have no free history and are untested. v2 uses
  total volume in place of delivery.
- The universe is today's liquid names (some survivorship bias). Lots are
  fractional, so with real lot sizes Rs 10 lakh cannot take some trades.
- The hold exits were picked after looking at this data, and the p-values
  are not corrected for that or for the number of variants tried.

## What would settle it

1. Replay these 163 trades on real option candles. Upstox's
   `expired_instrument_api` (in this repo, needs an access token) serves
   expired option and futures candles. That removes the IV assumption and
   adds futures OI for the missing confirmation rule.
2. Collect fresh data: paper trade the hold version from today. Any result
   from 2027 onward is out of sample.
