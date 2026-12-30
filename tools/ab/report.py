#!/usr/bin/env python3
"""Stdlib-only yearly A/B report for X8 vs NFI_TrendSleeve.

Reads per-year result directories written by run_ab_yearly.sh and prints one
compact table per year plus a total. Combined portfolio metrics are built by
scaling two independent full-wallet backtests and summing PnL.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
import zipfile
from pathlib import Path


YEARS = ("2022", "2023", "2024", "2025", "2026")
OOS_YEAR = "2026"
VARIANTS = ("x8", "sleeve", "combined", "btc")


def parse_args(argv=None):
  parser = argparse.ArgumentParser(description="Yearly A/B report (stdlib only)")
  parser.add_argument("--results-dir", required=True, help="Root directory with per-year results")
  parser.add_argument("--years", default=",".join(YEARS), help="Comma-separated years")
  parser.add_argument("--oos-year", default=OOS_YEAR)
  parser.add_argument("--wallet", type=float, default=10000.0)
  parser.add_argument("--x8-weight", type=float, default=0.5)
  parser.add_argument("--sleeve-weight", type=float, default=0.5)
  parser.add_argument("--dd-mult", type=float, default=1.10, help="Combined DD cap vs baseline")
  parser.add_argument("--abs-dd-cap", type=float, default=0.50, help="Absolute combined max DD cap")
  parser.add_argument("--funding-frac", type=float, default=0.15, help="Max funding paid / gross profit")
  parser.add_argument("--min-win-years", type=int, default=3)
  parser.add_argument("--bootstrap-samples", type=int, default=2000)
  parser.add_argument("--bootstrap-seed", type=int, default=42)
  parser.add_argument("--json-out", default="", help="Optional path to write machine-readable summary")
  return parser.parse_args(argv)


def load_json(path: Path):
  if path.suffix == ".zip":
    with zipfile.ZipFile(path) as zf:
      names = [
        name
        for name in zf.namelist()
        if name.endswith(".json") and not name.endswith("_config.json") and not name.endswith(".meta.json")
      ]
      if not names:
        raise RuntimeError(f"No result json in {path}")
      return json.loads(zf.read(names[0]))
  return json.loads(path.read_text(encoding="utf-8"))


def find_result_file(directory: Path) -> Path | None:
  if not directory.is_dir():
    return None
  preferred = [
    directory / "backtest.json",
    directory / "backtest-result.json",
  ]
  for path in preferred:
    if path.is_file():
      return path
  zips = sorted(directory.glob("backtest-result-*.zip"))
  if zips:
    return zips[-1]
  jsons = sorted(
    path
    for path in directory.glob("*.json")
    if path.name not in {".last_result.json"} and not path.name.endswith(".meta.json")
  )
  return jsons[-1] if jsons else None


def strategy_payload(data: dict) -> dict:
  strategies = data.get("strategy")
  if isinstance(strategies, dict) and strategies:
    if len(strategies) == 1:
      return next(iter(strategies.values()))
    # Prefer the first payload that actually has trades.
    for payload in strategies.values():
      if isinstance(payload, dict) and "trades" in payload:
        return payload
  if "trades" in data:
    return data
  raise RuntimeError("Could not find strategy trades in backtest result")


def as_float(value, default=0.0) -> float:
  try:
    if value is None:
      return default
    return float(value)
  except (TypeError, ValueError):
    return default


def trade_funding(trade: dict) -> float:
  return as_float(trade.get("funding_fees"), 0.0)


def funding_paid(trades: list[dict], weight: float = 1.0) -> float:
  paid = 0.0
  for trade in trades:
    fees = trade_funding(trade) * weight
    if fees < 0.0:
      paid += -fees
  return paid


def gross_profit(trades: list[dict], weight: float = 1.0) -> float:
  total = 0.0
  for trade in trades:
    pnl = as_float(trade.get("profit_abs")) * weight
    if pnl > 0.0:
      total += pnl
  return total


def max_drawdown_from_trades(trades: list[dict], start: float, weight: float = 1.0) -> float:
  equity = start
  peak = start
  max_dd = 0.0
  ordered = sorted(trades, key=lambda trade: str(trade.get("close_date") or trade.get("open_date") or ""))
  for trade in ordered:
    equity += as_float(trade.get("profit_abs")) * weight
    if equity > peak:
      peak = equity
    if peak > 0.0:
      dd = (peak - equity) / peak
      if dd > max_dd:
        max_dd = dd
  return max_dd


def liquidations(trades: list[dict]) -> int:
  count = 0
  for trade in trades:
    reason = str(trade.get("exit_reason") or "").lower()
    if "liquidat" in reason:
      count += 1
  return count


def bootstrap_mean_ci(values: list[float], samples: int, seed: int) -> tuple[float, float]:
  if not values:
    return (0.0, 0.0)
  rng = random.Random(seed)
  n = len(values)
  means = []
  for _ in range(samples):
    draw = [values[rng.randrange(n)] for _ in range(n)]
    means.append(sum(draw) / n)
  means.sort()
  lo = means[int(0.025 * (samples - 1))]
  hi = means[int(0.975 * (samples - 1))]
  return (lo, hi)


def metrics_from_payload(payload: dict, wallet: float) -> dict:
  trades = list(payload.get("trades") or [])
  start = as_float(payload.get("starting_balance"), wallet) or wallet
  profit_abs = as_float(payload.get("profit_total_abs"), sum(as_float(t.get("profit_abs")) for t in trades))
  profit_pct = as_float(payload.get("profit_total"), profit_abs / start if start else 0.0) * 100.0
  if "profit_total_pct" in payload:
    profit_pct = as_float(payload.get("profit_total_pct"), profit_pct)
  dd = as_float(payload.get("max_drawdown_account"), None)
  if dd is None or (dd == 0.0 and trades):
    dd = max_drawdown_from_trades(trades, start)
  worst = min((as_float(t.get("profit_ratio")) for t in trades), default=0.0) * 100.0
  expectancy = (sum(as_float(t.get("profit_abs")) for t in trades) / len(trades)) if trades else 0.0
  ratios = [as_float(t.get("profit_ratio")) for t in trades]
  return {
    "trades_list": trades,
    "start": start,
    "net_profit_pct": profit_pct,
    "max_dd_pct": dd * 100.0,
    "max_dd": dd,
    "trades": len(trades),
    "worst_trade_pct": worst,
    "funding_paid": funding_paid(trades),
    "gross_profit": gross_profit(trades),
    "expectancy": expectancy,
    "liquidations": liquidations(trades),
    "ratios": ratios,
  }


def combined_metrics(x8: dict, sleeve: dict, wallet: float, x8_weight: float, sleeve_weight: float) -> dict:
  start = wallet
  x8_trades = x8["trades_list"]
  sleeve_trades = sleeve["trades_list"]
  scaled = []
  for trade in x8_trades:
    item = dict(trade)
    item["profit_abs"] = as_float(trade.get("profit_abs")) * x8_weight
    item["funding_fees"] = trade_funding(trade) * x8_weight
    scaled.append(item)
  for trade in sleeve_trades:
    item = dict(trade)
    item["profit_abs"] = as_float(trade.get("profit_abs")) * sleeve_weight
    item["funding_fees"] = trade_funding(trade) * sleeve_weight
    scaled.append(item)
  profit_abs = sum(as_float(t.get("profit_abs")) for t in scaled)
  dd = max_drawdown_from_trades(scaled, start, weight=1.0)
  ratios = [as_float(t.get("profit_ratio")) for t in x8_trades] + [
    as_float(t.get("profit_ratio")) for t in sleeve_trades
  ]
  worst_src = x8_trades + sleeve_trades
  worst = min((as_float(t.get("profit_ratio")) for t in worst_src), default=0.0) * 100.0
  expectancy = (profit_abs / len(scaled)) if scaled else 0.0
  return {
    "trades_list": scaled,
    "start": start,
    "net_profit_pct": (profit_abs / start) * 100.0 if start else 0.0,
    "max_dd_pct": dd * 100.0,
    "max_dd": dd,
    "trades": len(x8_trades) + len(sleeve_trades),
    "worst_trade_pct": worst,
    "funding_paid": funding_paid(x8_trades, x8_weight) + funding_paid(sleeve_trades, sleeve_weight),
    "gross_profit": gross_profit(x8_trades, x8_weight) + gross_profit(sleeve_trades, sleeve_weight),
    "expectancy": expectancy,
    "liquidations": liquidations(x8_trades) + liquidations(sleeve_trades),
    "ratios": ratios,
  }


def load_btc(year_dir: Path) -> dict | None:
  path = year_dir / "btc_buyhold.json"
  if not path.is_file():
    return None
  data = json.loads(path.read_text(encoding="utf-8"))
  pct = as_float(data.get("net_profit_pct"))
  dd = as_float(data.get("max_dd_pct"))
  return {
    "trades_list": [],
    "start": as_float(data.get("start"), 10000.0),
    "net_profit_pct": pct,
    "max_dd_pct": dd,
    "max_dd": dd / 100.0,
    "trades": 1,
    "worst_trade_pct": as_float(data.get("worst_trade_pct"), pct if pct < 0 else 0.0),
    "funding_paid": 0.0,
    "gross_profit": max(as_float(data.get("profit_abs")), 0.0),
    "expectancy": as_float(data.get("profit_abs")),
    "liquidations": 0,
    "ratios": [pct / 100.0],
  }


def lookahead_clean(year_dir: Path) -> bool | None:
  csv_path = year_dir / "lookahead" / "lookahead.csv"
  json_path = year_dir / "lookahead" / "lookahead.json"
  if csv_path.is_file():
    with csv_path.open(encoding="utf-8") as handle:
      rows = list(csv.DictReader(handle))
    if not rows:
      return False
    for row in rows:
      flag = str(row.get("has_bias", "")).strip().lower()
      if flag in {"1", "true", "yes"}:
        return False
    return True
  if json_path.is_file():
    data = json.loads(json_path.read_text(encoding="utf-8"))
    return not bool(data.get("has_bias"))
  marker = year_dir / "lookahead" / "rc"
  if marker.is_file() and marker.read_text(encoding="utf-8").strip() not in {"0", ""}:
    return False
  return None


def fmt_row(year, variant, metrics, passed) -> str:
  flag = "n/a" if passed is None else ("PASS" if passed else "FAIL")
  return (
    f"{year:<6} {variant:<9} {metrics['net_profit_pct']:8.2f} {metrics['max_dd_pct']:8.2f} "
    f"{metrics['trades']:7d} {metrics['worst_trade_pct']:9.2f} {metrics['funding_paid']:9.2f} "
    f"{metrics['expectancy']:10.2f} {flag:>6}"
  )


def header() -> str:
  return (
    f"{'year':<6} {'variant':<9} {'net%':>8} {'maxDD%':>8} {'trades':>7} {'worst%':>9} "
    f"{'funding':>9} {'expect':>10} {'pass':>6}"
  )


def funding_ok(metrics: dict, frac: float) -> bool:
  if metrics["funding_paid"] <= 0.0:
    return True
  if metrics["gross_profit"] <= 0.0:
    return False
  return metrics["funding_paid"] <= frac * metrics["gross_profit"]


def evaluate_year(year, rows, args, lookahead) -> dict:
  x8 = rows["x8"]
  sleeve = rows["sleeve"]
  combined = rows["combined"]
  sleeve_beats = sleeve["net_profit_pct"] > x8["net_profit_pct"]
  combined_beats = combined["net_profit_pct"] > x8["net_profit_pct"]
  dd_ok = combined["max_dd"] <= (x8["max_dd"] * args.dd_mult) and combined["max_dd"] <= args.abs_dd_cap
  sleeve_ci = bootstrap_mean_ci(sleeve["ratios"], args.bootstrap_samples, args.bootstrap_seed)
  combined_ci = bootstrap_mean_ci(combined["ratios"], args.bootstrap_samples, args.bootstrap_seed)
  sleeve_pass = (
    sleeve["liquidations"] == 0
    and funding_ok(sleeve, args.funding_frac)
    and sleeve_ci[1] > 0.0
    and (lookahead is True)
  )
  combined_pass = (
    combined["liquidations"] == 0
    and funding_ok(combined, args.funding_frac)
    and combined_ci[1] > 0.0
    and dd_ok
    and (lookahead is True)
  )
  x8_pass = x8["liquidations"] == 0
  return {
    "year": year,
    "sleeve_beats": sleeve_beats,
    "combined_beats": combined_beats,
    "dd_ok": dd_ok,
    "lookahead": lookahead,
    "sleeve_ci": sleeve_ci,
    "combined_ci": combined_ci,
    "pass": {"x8": x8_pass, "sleeve": sleeve_pass, "combined": combined_pass, "btc": None},
  }


def load_year(results_dir: Path, year: str, args) -> dict:
  year_dir = results_dir / year
  loaded = {}
  for variant in ("x8", "sleeve"):
    result_file = find_result_file(year_dir / variant)
    if result_file is None:
      raise FileNotFoundError(f"Missing {variant} result for {year} in {year_dir / variant}")
    loaded[variant] = metrics_from_payload(strategy_payload(load_json(result_file)), args.wallet)
  loaded["combined"] = combined_metrics(
    loaded["x8"], loaded["sleeve"], args.wallet, args.x8_weight, args.sleeve_weight
  )
  btc = load_btc(year_dir)
  if btc is not None:
    loaded["btc"] = btc
  loaded["lookahead"] = lookahead_clean(year_dir)
  loaded["eval"] = evaluate_year(year, loaded, args, loaded["lookahead"])
  return loaded


def print_year(year: str, loaded: dict) -> None:
  print(f"=== {year} ===")
  print(header())
  ev = loaded["eval"]["pass"]
  for variant in VARIANTS:
    if variant not in loaded:
      continue
    print(fmt_row(year, variant, loaded[variant], ev.get(variant)))
  look = loaded["lookahead"]
  look_txt = "missing" if look is None else ("clean" if look else "BIAS")
  print(
    f"stake split x8/sleeve applied in combined; lookahead={look_txt}; "
    f"sleeve_beats={loaded['eval']['sleeve_beats']} combined_beats={loaded['eval']['combined_beats']}"
  )
  print()


def overall_decision(by_year: dict, args) -> dict:
  years = list(by_year)
  sleeve_wins = sum(1 for year in years if by_year[year]["eval"]["sleeve_beats"])
  combined_wins = sum(1 for year in years if by_year[year]["eval"]["combined_beats"])
  oos = by_year.get(args.oos_year)
  oos_ok = False
  if oos is not None:
    oos_ok = oos["eval"]["sleeve_beats"] or oos["eval"]["combined_beats"]
  candidate_ok = (sleeve_wins >= args.min_win_years or combined_wins >= args.min_win_years) and oos_ok
  yearly_ok = True
  for year in years:
    ev = by_year[year]["eval"]
    if not (ev["pass"]["sleeve"] or ev["pass"]["combined"]):
      yearly_ok = False
    if ev["lookahead"] is not True:
      yearly_ok = False
  return {
    "sleeve_wins": sleeve_wins,
    "combined_wins": combined_wins,
    "oos_ok": oos_ok,
    "pass": bool(candidate_ok and yearly_ok),
  }


def totals(by_year: dict, variant: str) -> dict | None:
  rows = [by_year[year][variant] for year in by_year if variant in by_year[year]]
  if not rows:
    return None
  trades = sum(row["trades"] for row in rows)
  profit_pct = sum(row["net_profit_pct"] for row in rows)
  return {
    "net_profit_pct": profit_pct,
    "max_dd_pct": max(row["max_dd_pct"] for row in rows),
    "trades": trades,
    "worst_trade_pct": min(row["worst_trade_pct"] for row in rows),
    "funding_paid": sum(row["funding_paid"] for row in rows),
    "expectancy": (sum(row["expectancy"] * row["trades"] for row in rows) / trades if trades else 0.0),
    "liquidations": sum(row["liquidations"] for row in rows),
    "gross_profit": sum(row["gross_profit"] for row in rows),
    "max_dd": max(row["max_dd"] for row in rows),
    "ratios": [ratio for row in rows for ratio in row["ratios"]],
    "start": rows[0]["start"],
    "trades_list": [],
  }


def main(argv=None) -> int:
  args = parse_args(argv)
  weight_sum = args.x8_weight + args.sleeve_weight
  if not math.isclose(weight_sum, 1.0, rel_tol=0.0, abs_tol=1e-9):
    print(f"x8-weight + sleeve-weight must sum to 1.0, got {weight_sum}", file=sys.stderr)
    return 2
  results_dir = Path(args.results_dir)
  years = [year.strip() for year in args.years.split(",") if year.strip()]
  by_year = {}
  print(
    f"A/B report  wallet={args.wallet:.0f}  split x8={args.x8_weight:.2f} "
    f"sleeve={args.sleeve_weight:.2f}  dd_mult={args.dd_mult:.2f}  abs_dd_cap={args.abs_dd_cap:.2f}"
  )
  print()
  for year in years:
    loaded = load_year(results_dir, year, args)
    by_year[year] = loaded
    print_year(year, loaded)

  print("=== total ===")
  print(header())
  decision = overall_decision(by_year, args)
  for variant in VARIANTS:
    total = totals(by_year, variant)
    if total is None:
      continue
    passed = decision["pass"] if variant in {"sleeve", "combined"} else None
    print(fmt_row("total", variant, total, passed))
  print()
  print(
    f"wins sleeve={decision['sleeve_wins']}/{len(years)} "
    f"combined={decision['combined_wins']}/{len(years)} "
    f"oos({args.oos_year})={'yes' if decision['oos_ok'] else 'no'} "
    f"OVERALL={'PASS' if decision['pass'] else 'FAIL'}"
  )
  if args.json_out:
    serial = {
      "decision": decision,
      "years": {
        year: {
          variant: {k: v for k, v in loaded[variant].items() if k != "trades_list"}
          for variant in VARIANTS
          if variant in loaded
        }
        | {"eval": loaded["eval"], "lookahead": loaded["lookahead"]}
        for year, loaded in by_year.items()
      },
    }
    Path(args.json_out).write_text(json.dumps(serial, indent=2, default=str), encoding="utf-8")
  return 0 if decision["pass"] else 1


if __name__ == "__main__":
  sys.exit(main())
