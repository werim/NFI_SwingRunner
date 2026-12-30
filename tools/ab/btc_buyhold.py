#!/usr/bin/env python3
"""Compute BTC buy-and-hold stats from local 1d futures feathers.

Intended to run inside the Freqtrade Docker image (pandas + pyarrow available).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd


CANDIDATES = (
  "futures/BTC_USDT_USDT-1d-futures.feather",
  "futures/BTC_USDT_USDT-1d.feather",
  "BTC_USDT_USDT-1d-futures.feather",
  "BTC_USDT_USDT-1d.feather",
)


def find_btc_file(datadir: Path) -> Path:
  for rel in CANDIDATES:
    path = datadir / rel
    if path.is_file():
      return path
  matches = list(datadir.rglob("BTC_USDT_USDT-1d*.feather"))
  if matches:
    return matches[0]
  raise FileNotFoundError(f"No BTC 1d feather under {datadir}")


def max_drawdown(closes: pd.Series) -> float:
  peak = closes.cummax()
  dd = (peak - closes) / peak.replace(0, pd.NA)
  return float(dd.max() or 0.0)


def main() -> int:
  parser = argparse.ArgumentParser()
  parser.add_argument("--datadir", required=True, help="Exchange data dir, e.g. .../data/binance")
  parser.add_argument("--timerange", required=True, help="YYYYMMDD-YYYYMMDD")
  parser.add_argument("--wallet", type=float, default=10000.0)
  parser.add_argument("--out", required=True)
  args = parser.parse_args()

  start_s, end_s = args.timerange.split("-")
  start = pd.Timestamp(start_s, tz="UTC")
  end = pd.Timestamp(end_s, tz="UTC")
  path = find_btc_file(Path(args.datadir))
  frame = pd.read_feather(path)
  frame["date"] = pd.to_datetime(frame["date"], utc=True)
  window = frame.loc[(frame["date"] >= start) & (frame["date"] < end)].copy()
  if window.empty:
    raise SystemExit(f"No BTC candles in {args.timerange} from {path}")
  first = float(window.iloc[0]["close"])
  last = float(window.iloc[-1]["close"])
  ratio = (last / first) - 1.0 if first else 0.0
  profit_abs = args.wallet * ratio
  payload = {
    "pair": "BTC/USDT:USDT",
    "timerange": args.timerange,
    "source": str(path),
    "start_close": first,
    "end_close": last,
    "net_profit_pct": ratio * 100.0,
    "max_dd_pct": max_drawdown(window["close"]) * 100.0,
    "worst_trade_pct": min(ratio * 100.0, 0.0),
    "profit_abs": profit_abs,
    "start": args.wallet,
  }
  out = Path(args.out)
  out.parent.mkdir(parents=True, exist_ok=True)
  out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
  print(f"wrote {out} net={payload['net_profit_pct']:.2f}%")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
