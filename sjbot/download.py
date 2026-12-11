"""Download and cache every series the ORB momentum backtest needs.

    python -m sjbot.download --start 2022-01-01 --end 2026-12-10 --workers 3
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed

from .data import fetch
from .universe import SECTOR_INDEX, resolve_keys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--end", default="2026-12-10")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()

    jobs = {"NIFTY": "NIFTY", "VIX_D": None}
    jobs.update({f"SECTOR_{k}": v for k, v in SECTOR_INDEX.items()})
    jobs.update({s: v["key"] for s, v in resolve_keys().items()})

    fetch("NSE_INDEX|India VIX", "days", 1, a.start, a.end)
    jobs.pop("VIX_D")

    def one(name, key):
        df = fetch(key, "minutes", 5, a.start, a.end)
        return name, len(df)

    with ThreadPoolExecutor(a.workers) as ex:
        futs = [ex.submit(one, n, k) for n, k in jobs.items()]
        for i, f in enumerate(as_completed(futs), 1):
            try:
                n, rows = f.result()
                print(f"[{i}/{len(futs)}] {n}: {rows} bars", flush=True)
            except Exception as e:  # keep going, report at the end
                print(f"[{i}/{len(futs)}] FAILED: {e}", flush=True)


if __name__ == "__main__":
    main()
