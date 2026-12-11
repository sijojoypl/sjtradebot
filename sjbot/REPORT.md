# Backtest report: NSE morning ORB momentum (stock options)

Run: Dec 2026. Reproduce with `python -m sjbot.run_orb` and
`python -m sjbot.diagnostics`. Raw numbers are in `reports/results.json` and
the per-trade CSVs.

## Verdict

As specified, the strategy has no edge. Version 1 loses a little every year
and does no better than random entries that use the same exits, sizing and
costs (p = 0.64). Version 2 (the "institutional" filters that can be
tested) took 13 trades in five years, which is too few to judge, and those
13 lost money too. Do not run either version live.

The entries do pick a slight direction (+0.15% in the trade's favour two
hours later, t = 2.2), but the exit rules close most trades within 20
minutes. Holding to 15:15 instead turns the result slightly positive. That
result is weak (t = 1.4), it came from looking at this same data, and it
turns negative if implied volatility drops 10% during the trade. It needs
real option prices before anyone believes it.

## Setup

- Data: Upstox v3 5-min candles, 3 Jan 2022 to 10 Dec 2026 (1,222 sessions),
  68 liquid F&O stocks, Nifty 50, 10 sector indices, India VIX (daily open)
- Capital Rs 10 lakh fixed (no compounding), 0.75% risk per trade, 1R = 30%
  of premium (the hard option stop), fractional lots
- Option P&L is modelled. Premiums come from Black-Scholes on the real spot
  path: monthly expiry (roll inside 5 trading days), strike 0.5% ITM,
  IV = 20-day realised vol x 1.10, no IV change unless stated
- Costs: 0.5% slippage per side on premium, Rs 20 brokerage per order + GST,
  exchange 0.035%, stamp duty, STT on sell premium by date (0.0625%, 0.1% from
  Oct 2024, 0.15% from Apr 2026)
- 117 of 1,222 days were skipped by the 0.8% Nifty gap filter

## Results

| Variant | Trades | Win % | Avg R | t | 95% CI avg R | PF | Net Rs | %/yr | Max DD % |
|---|---|---|---|---|---|---|---|---|---|
| v1 (spec) | 163 | 27.0 | -0.050 | -1.85 | -0.099 to +0.005 | 0.63 | -56,159 | -1.1 | -6.7 |
| v1, OR-midpoint stop | 163 | 30.1 | -0.056 | -1.95 | -0.107 to +0.002 | 0.61 | -61,440 | -1.2 | -7.2 |
| v1, 1% slippage | 163 | 23.3 | -0.083 | -3.15 | -0.133 to -0.030 | 0.47 | -94,068 | -1.9 | -10.4 |
| v1, IV -10% in trade | 163 | 16.6 | -0.142 | -5.86 | -0.186 to -0.092 | 0.26 | -156,348 | -3.2 | -16.4 |
| v2 (spec, testable parts) | 13 | 23.1 | -0.096 | -2.07 | -0.175 to -0.002 | 0.27 | -8,768 | -0.2 | -0.7 |
| v2, 1% slippage | 13 | 7.7 | -0.158 | -5.17 | -0.212 to -0.098 | 0.02 | -14,743 | -0.3 | -1.3 |
| v1_hold (exploratory) | 163 | 50.9 | +0.083 | +1.37 | -0.036 to +0.201 | 1.34 | +101,107 | +2.1 | -2.7 |
| v1_hold, 1% slippage | 163 | 50.3 | +0.052 | +0.86 | -0.065 to +0.169 | 1.21 | +66,711 | +1.4 | -2.9 |
| v1_hold, IV -10% in trade | 163 | 35.6 | -0.186 | -3.05 | -0.305 to -0.068 | 0.57 | -198,958 | -4.0 | -21.6 |

v1 by year (avg R): 2022 -0.086, 2023 -0.069, 2024 -0.098, 2025 +0.016,
2026 -0.010. Net P&L was negative in every year.

v1_hold by year (avg R): 2022 +0.121, 2023 +0.024, 2024 -0.020, 2025 +0.152,
2026 +0.137.

### Random-entry null

The null picks random stocks, a random side and a random bar in the same
09:30 to 11:30 window. It uses the same exits, sizing and costs, with four
runs of 4,356 trades each. The p-value is the share of random 163-trade
samples whose average R is at least the strategy's.

| Test | Strategy avg R | Random avg R | p-value |
|---|---|---|---|
| v1 | -0.050 | -0.043 | 0.64 |
| v2 | -0.096 | -0.043 | 0.84 |
| v1_hold | +0.083 | -0.021 | 0.026 |

### Do the entries predict direction? (spot only, before costs)

Return in the trade's direction, measured from the v1 entry price (n = 163):

| Horizon | Mean | Median | Hit % | t |
|---|---|---|---|---|
| 15 min | -0.008% | -0.038% | 44 | -0.28 |
| 30 min | +0.024% | +0.032% | 53 | +0.65 |
| 60 min | +0.063% | 0.000% | 50 | +1.41 |
| 120 min | +0.154% | +0.090% | 56 | +2.21 |
| 15:10 close | +0.126% | +0.120% | 54 | +1.32 |

A plain ORB (first 5-min close outside the opening range on the right side
of VWAP, all 68 stocks, held to 15:15) averaged +0.028% over 67,430 trades.
That is statistically real (t = 5.6) but smaller than the round-trip cost
of trading it: roughly 4 bp in futures before Oct 2024 and about 8 bp after
the 2026 STT rise, before any option spread.

## Why v1 loses

- The first 15 minutes after entry go nowhere on average. The failed-breakout
  exit (49% of trades) and the 20-minute time stop (39%) cut trades before
  the drift shows up.
- The +1.5R partial target means +45% on the premium, which needs a spot move
  of about 2%. Only 2.5% of trades reached it, so the scale-out rule almost
  never fires.
- The win rate is 27%, with an average win of 0.32R and an average loss of
  0.19R. That payoff can't cover the losers.
- The filters are so strict that the bot trades 2.8 times a month, not up to
  4 times a day. v2 trades about twice a year.

## Limits of this test

- Option premiums are modelled. Real ATM stock option spreads, IV moves after
  the open and skew are not in the data. The IV -10% rows show how much this
  matters: one assumption flips the exploratory variant from profit to loss.
- These spec items have no free history and were left out: futures OI
  confirmation, option-chain walls and writer unwinding, futures CVD, NSE
  delivery %, FII/Pro participant OI. v2 used total volume as a stand-in for
  delivery. Most of the claimed "institutional" filtering is therefore
  untested.
- The universe is today's liquid names (some survivorship bias) and lots are
  fractional. With real lot sizes, Rs 10 lakh cannot take some trades.
- v1_hold was chosen after looking at this data. Its p = 0.026 does not
  correct for that, or for the other variants tried.

## What would settle it

1. Replay the trades on real option candles. Upstox's
   `expired_instrument_api` (in this repo, needs an access token) serves
   expired option and futures candles. That replaces the Black-Scholes model
   and also gives futures OI for the missing confirmation rule.
2. If real premiums still show a positive v1_hold expectancy, paper trade it
   for 4 to 6 weeks before risking money.
