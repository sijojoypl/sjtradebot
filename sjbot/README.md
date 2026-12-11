# sjbot: NSE ORB momentum backtester

Backtests the morning ORB + relative strength + RVOL stock-options strategy
described in `STRATEGY.md`, on 5-minute NSE candles from the Upstox v3
history API (no access token needed).

```
pip install pandas numpy requests pytest
python -m sjbot.download            # ~70 series of 5-min candles, 2022-2026, cached in data_cache/
python -m sjbot.run_orb             # full study -> sjbot/reports/results.json + trade CSVs
python -m sjbot.run_orb --quick     # v1 and v2 only
python -m pytest sjbot/tests
```

Files:

- `data.py`: Upstox history loader with month chunking, retries and a CSV cache
- `universe.py`: 68 liquid F&O stocks with sectors, ISIN keys from the Upstox instrument master
- `strategies/orb_momentum.py`: portfolio intraday simulator, option model, costs
- `backtest.py`: generic single-instrument bar backtester (signals -> trades, stats)
- `run_orb.py`: runs variants, null model and sensitivity, writes `reports/`
- `diagnostics.py`: forward spot returns after v1 entries, plain-ORB baseline
- `REPORT.md`: results of the last full run

Premiums are modelled with Black-Scholes (no free option price history), so
treat the option P&L as an estimate. Read the coverage table in
`STRATEGY.md` before trusting any number.
