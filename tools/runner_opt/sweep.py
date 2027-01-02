#!/usr/bin/env python3
"""Offline NFI_Runner parameter sweep on existing X8 yearly backtest exports.

Does not rerun Freqtrade. For every profitable long X8 exit, the simulator
holds the trade from that exit time on 5m candles and applies a cost stop,
ROE take-profit, timeout, and a slot limit.

Cost approximation
------------------
When the export has amount, fees, funding_fees, and realized_profit, cost is
the NFI_Runner whole-trade break-even:

  P_cost = (amount * open_rate * (1 + fee_open) - funding_fees - realized_profit)
           / (amount * (1 - fee_close))

If realized_profit or funding_fees is missing, they are treated as 0 and cost
falls back to the fee-adjusted entry:

  P_cost = open_rate * (1 + fee_open) / (1 - fee_close)

That fallback is the requested open_rate*(1+fee)+fees approximation. Extra
funding during the runner hold is ignored. Same-candle stop and TP assume
the stop fills first.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path


YEARS = ("2022", "2023", "2024", "2025", "2026")
TRAIN_YEARS = ("2022", "2023", "2024")
OOS_YEARS = ("2025", "2026")
WALLET_DEFAULT = 10000.0

GRID_MAX_SLOTS = (1, 2, 3, 5)
GRID_TP_ROE = (0.15, 0.20, 0.30, 0.45, 0.60)
GRID_MAX_HOURS = (24, 48, 72, 120)
# Trailing trigger X is not specified in the request; search 3/5/10% price moves.
GRID_TRAIL_TRIGGER = (0.03, 0.05, 0.10)
COST_BUFFER = 0.005


@dataclass(frozen=True)
class Candle:
  ts: datetime
  open: float
  high: float
  low: float
  close: float


@dataclass(frozen=True)
class SweepConfig:
  max_slots: int
  tp_roe: float
  max_hours: float
  stop_mode: str
  trail_trigger: float = 0.0

  def label(self) -> str:
    stop = self.stop_mode
    if self.stop_mode == "trail":
      stop = f"trail{self.trail_trigger:.2f}"
    return f"slots={self.max_slots} tp={self.tp_roe:.2f} h={int(self.max_hours)} stop={stop}"


@dataclass
class RunnerResult:
  pair: str
  start: datetime
  end: datetime
  exit_rate: float
  reason: str
  profit_abs: float
  added_abs: float
  hold_hours: float
  x8_profit_abs: float


@dataclass
class YearStats:
  year: str
  x8_profit_abs: float = 0.0
  added_abs: float = 0.0
  runner_count: int = 0
  hits: int = 0
  hold_hours_sum: float = 0.0
  worst_added: float = 0.0
  slot_hours: float = 0.0
  skipped_no_slot: int = 0
  candidates: int = 0

  @property
  def added_pct(self) -> float:
    if abs(self.x8_profit_abs) < 1e-12:
      return 0.0
    return 100.0 * self.added_abs / abs(self.x8_profit_abs)

  @property
  def hit_rate(self) -> float:
    if self.runner_count <= 0:
      return 0.0
    return self.hits / self.runner_count

  @property
  def avg_hold(self) -> float:
    if self.runner_count <= 0:
      return 0.0
    return self.hold_hours_sum / self.runner_count


@dataclass
class ConfigResult:
  config: SweepConfig
  years: dict[str, YearStats] = field(default_factory=dict)

  def subset(self, years: tuple[str, ...]) -> YearStats:
    total = YearStats(year="+".join(years))
    worst = 0.0
    saw = False
    for year in years:
      stats = self.years.get(year)
      if stats is None:
        continue
      total.x8_profit_abs += stats.x8_profit_abs
      total.added_abs += stats.added_abs
      total.runner_count += stats.runner_count
      total.hits += stats.hits
      total.hold_hours_sum += stats.hold_hours_sum
      total.slot_hours += stats.slot_hours
      total.skipped_no_slot += stats.skipped_no_slot
      total.candidates += stats.candidates
      if stats.runner_count:
        if not saw or stats.worst_added < worst:
          worst = stats.worst_added
          saw = True
    total.worst_added = worst if saw else 0.0
    return total


def parse_args(argv=None):
  parser = argparse.ArgumentParser(description="Offline NFI_Runner parameter sweep")
  parser.add_argument(
    "--results-dir",
    default="/Users/sencerim/swingrunner-ab/results/trend-sleeve-ab",
    help="Yearly A/B results root with <year>/x8 exports",
  )
  parser.add_argument(
    "--datadir",
    default="/Users/sencerim/swingrunner-ab/user_data/data/binance/futures",
    help="Directory of *-5m-futures.feather files",
  )
  parser.add_argument("--years", default=",".join(YEARS))
  parser.add_argument("--wallet", type=float, default=WALLET_DEFAULT)
  parser.add_argument("--json-out", default="", help="Optional path for the full grid JSON")
  return parser.parse_args(argv)


def parse_dt(value) -> datetime | None:
  if value is None:
    return None
  if isinstance(value, datetime):
    dt = value
  else:
    text = str(value).replace("Z", "+00:00")
    try:
      dt = datetime.fromisoformat(text)
    except ValueError:
      return None
  if dt.tzinfo is None:
    return dt.replace(tzinfo=timezone.utc)
  return dt.astimezone(timezone.utc)


def as_float(value, default=0.0) -> float:
  try:
    if value is None:
      return default
    return float(value)
  except (TypeError, ValueError):
    return default


def pair_to_stem(pair: str) -> str:
  return pair.replace("/", "_").replace(":", "_")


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
  preferred = [directory / "backtest.json", directory / "backtest-result.json"]
  for path in preferred:
    if path.is_file():
      return path
  zips = sorted(directory.glob("backtest-result-*.zip")) + sorted(directory.glob("*.zip"))
  if zips:
    return zips[-1]
  jsons = sorted(
    path
    for path in directory.glob("*.json")
    if path.name not in {".last_result.json"} and not path.name.endswith(".meta.json")
  )
  return jsons[-1] if jsons else None


def strategy_trades(data: dict) -> list[dict]:
  strategies = data.get("strategy")
  if isinstance(strategies, dict) and strategies:
    if len(strategies) == 1:
      payload = next(iter(strategies.values()))
      return list(payload.get("trades") or [])
    for payload in strategies.values():
      if isinstance(payload, dict) and "trades" in payload:
        return list(payload.get("trades") or [])
  if "trades" in data:
    return list(data.get("trades") or [])
  raise RuntimeError("Could not find strategy trades in backtest result")


def trade_amount(trade: dict) -> float:
  amount = as_float(trade.get("amount"), 0.0)
  if amount > 0.0:
    return amount
  stake = as_float(trade.get("stake_amount"), 0.0)
  leverage = as_float(trade.get("leverage"), 1.0) or 1.0
  open_rate = as_float(trade.get("open_rate"), 0.0)
  if stake > 0.0 and open_rate > 0.0:
    return stake * leverage / open_rate
  return 0.0


def cost_price(trade: dict) -> float | None:
  """Whole-trade cost, with the documented export approximation."""
  open_rate = as_float(trade.get("open_rate"), 0.0)
  fee_open = as_float(trade.get("fee_open"), 0.0)
  fee_close = as_float(trade.get("fee_close"), 0.0)
  if open_rate <= 0.0:
    return None
  amount = trade_amount(trade)
  has_realized = trade.get("realized_profit") is not None
  has_funding = trade.get("funding_fees") is not None
  if amount > 0.0 and has_realized and has_funding:
    realized = as_float(trade.get("realized_profit"), 0.0)
    funding = as_float(trade.get("funding_fees"), 0.0)
    denom = amount * (1.0 - fee_close)
    if denom <= 0.0:
      return None
    open_trade_value = amount * open_rate * (1.0 + fee_open)
    return (open_trade_value - funding - realized) / denom
  denom = 1.0 - fee_close
  if denom <= 0.0:
    return None
  return open_rate * (1.0 + fee_open) / denom


def long_profit_abs(trade: dict, exit_rate: float) -> float:
  amount = trade_amount(trade)
  open_rate = as_float(trade.get("open_rate"), 0.0)
  fee_open = as_float(trade.get("fee_open"), 0.0)
  fee_close = as_float(trade.get("fee_close"), 0.0)
  funding = as_float(trade.get("funding_fees"), 0.0)
  realized = as_float(trade.get("realized_profit"), 0.0)
  if amount <= 0.0 or open_rate <= 0.0:
    stake = as_float(trade.get("stake_amount"), 0.0)
    leverage = as_float(trade.get("leverage"), 1.0) or 1.0
    x8_rate = as_float(trade.get("close_rate"), open_rate)
    if stake <= 0.0 or open_rate <= 0.0:
      return as_float(trade.get("profit_abs"), 0.0)
    # Scale the exported X8 profit by the remaining price move.
    x8_move = (x8_rate / open_rate) - 1.0
    new_move = (exit_rate / open_rate) - 1.0
    if abs(x8_move) < 1e-12:
      return stake * new_move * leverage
    return as_float(trade.get("profit_abs"), 0.0) * (new_move / x8_move)
  return amount * (exit_rate * (1.0 - fee_close) - open_rate * (1.0 + fee_open)) + funding + realized


def long_roe(trade: dict, rate: float) -> float:
  open_rate = as_float(trade.get("open_rate"), 0.0)
  leverage = as_float(trade.get("leverage"), 1.0) or 1.0
  fee_open = as_float(trade.get("fee_open"), 0.0)
  fee_close = as_float(trade.get("fee_close"), 0.0)
  if open_rate <= 0.0:
    return 0.0
  open_val = open_rate * (1.0 + fee_open)
  close_val = rate * (1.0 - fee_close)
  return ((close_val - open_val) / open_val) * leverage


def tp_price(trade: dict, tp_roe: float) -> float:
  open_rate = as_float(trade.get("open_rate"), 0.0)
  leverage = as_float(trade.get("leverage"), 1.0) or 1.0
  fee_open = as_float(trade.get("fee_open"), 0.0)
  fee_close = as_float(trade.get("fee_close"), 0.0)
  # Invert long_roe: rate = open * (1+fee_open) * (1 + tp_roe/leverage) / (1-fee_close)
  denom = max(1.0 - fee_close, 1e-12)
  return open_rate * (1.0 + fee_open) * (1.0 + (tp_roe / leverage)) / denom


def is_profitable_long(trade: dict) -> bool:
  if trade.get("is_short") in (True, "true", "True", 1, "1"):
    return False
  profit = trade.get("profit_abs")
  if profit is None:
    profit = trade.get("profit_ratio")
  return as_float(profit, 0.0) > 0.0


def candles_after(candles: list[Candle], start: datetime) -> list[Candle]:
  return [candle for candle in candles if candle.ts > start]


def stop_price_for(config: SweepConfig, cost: float, start_rate: float, peak: float) -> float:
  if config.stop_mode == "cost_buffer":
    return cost * (1.0 - COST_BUFFER)
  if config.stop_mode == "trail":
    stop = cost
    trigger = start_rate * (1.0 + config.trail_trigger)
    if peak >= trigger and peak > start_rate:
      locked = start_rate + 0.5 * (peak - start_rate)
      stop = max(stop, locked)
    return stop
  return cost


def simulate_runner(
  trade: dict,
  candles: list[Candle],
  config: SweepConfig,
) -> RunnerResult | None:
  """Simulate one runner from the X8 exit. candles must be 5m bars after that exit."""
  start = parse_dt(trade.get("close_date"))
  start_rate = as_float(trade.get("close_rate"), 0.0)
  cost = cost_price(trade)
  if start is None or start_rate <= 0.0 or cost is None:
    return None
  path = candles_after(candles, start)
  if not path:
    return None

  target = tp_price(trade, config.tp_roe)
  deadline = start + timedelta(hours=float(config.max_hours))
  peak = start_rate
  x8_profit = as_float(trade.get("profit_abs"), 0.0)
  pair = str(trade.get("pair") or "")

  for candle in path:
    peak = max(peak, candle.high)
    stop = stop_price_for(config, cost, start_rate, peak)
    timed_out = candle.ts >= deadline
    hit_stop = candle.low <= stop
    hit_tp = candle.high >= target
    if hit_stop:
      exit_rate = stop
      reason = "cost_stop" if config.stop_mode != "trail" else "trail_stop"
      if config.stop_mode == "cost_buffer":
        reason = "cost_buffer_stop"
    elif hit_tp:
      exit_rate = target
      reason = "tp"
    elif timed_out:
      exit_rate = candle.close
      reason = "timeout"
    else:
      continue
    profit = long_profit_abs(trade, exit_rate)
    hold = max((candle.ts - start).total_seconds() / 3600.0, 0.0)
    return RunnerResult(
      pair=pair,
      start=start,
      end=candle.ts,
      exit_rate=exit_rate,
      reason=reason,
      profit_abs=profit,
      added_abs=profit - x8_profit,
      hold_hours=hold,
      x8_profit_abs=x8_profit,
    )

  last = path[-1]
  profit = long_profit_abs(trade, last.close)
  hold = max((last.ts - start).total_seconds() / 3600.0, 0.0)
  return RunnerResult(
    pair=pair,
    start=start,
    end=last.ts,
    exit_rate=last.close,
    reason="eod",
    profit_abs=profit,
    added_abs=profit - x8_profit,
    hold_hours=hold,
    x8_profit_abs=x8_profit,
  )


def apply_slots(
  candidates: list[tuple[dict, list[Candle]]],
  config: SweepConfig,
) -> tuple[list[RunnerResult], int]:
  """Convert profitable X8 exits in time order. No free slot => keep the X8 exit."""
  ordered = sorted(
    candidates, key=lambda item: parse_dt(item[0].get("close_date")) or datetime.min.replace(tzinfo=timezone.utc)
  )
  open_ends: list[datetime] = []
  taken: list[RunnerResult] = []
  skipped = 0
  for trade, candles in ordered:
    start = parse_dt(trade.get("close_date"))
    if start is None:
      skipped += 1
      continue
    open_ends = [end for end in open_ends if end > start]
    if len(open_ends) >= int(config.max_slots):
      skipped += 1
      continue
    result = simulate_runner(trade, candles, config)
    if result is None:
      skipped += 1
      continue
    taken.append(result)
    open_ends.append(result.end)
  return taken, skipped


def year_stats(year: str, trades: list[dict], runners: list[RunnerResult], skipped: int, candidates: int) -> YearStats:
  stats = YearStats(year=year)
  stats.x8_profit_abs = sum(as_float(trade.get("profit_abs"), 0.0) for trade in trades)
  stats.candidates = candidates
  stats.skipped_no_slot = skipped
  stats.runner_count = len(runners)
  if runners:
    stats.added_abs = sum(item.added_abs for item in runners)
    stats.hits = sum(1 for item in runners if item.added_abs > 0.0)
    stats.hold_hours_sum = sum(item.hold_hours for item in runners)
    stats.slot_hours = stats.hold_hours_sum
    stats.worst_added = min(item.added_abs for item in runners)
  return stats


def iter_grid() -> list[SweepConfig]:
  configs = []
  for slots in GRID_MAX_SLOTS:
    for tp in GRID_TP_ROE:
      for hours in GRID_MAX_HOURS:
        configs.append(SweepConfig(slots, tp, hours, "cost"))
        configs.append(SweepConfig(slots, tp, hours, "cost_buffer"))
        for trigger in GRID_TRAIL_TRIGGER:
          configs.append(SweepConfig(slots, tp, hours, "trail", trigger))
  return configs


def load_feather_candles(path: Path) -> list[Candle]:
  import pandas as pd

  frame = pd.read_feather(path)
  candles = []
  for row in frame.itertuples(index=False):
    ts = parse_dt(row.date)
    if ts is None:
      continue
    candles.append(
      Candle(
        ts=ts,
        open=float(row.open),
        high=float(row.high),
        low=float(row.low),
        close=float(row.close),
      )
    )
  candles.sort(key=lambda candle: candle.ts)
  return candles


def find_feather(datadir: Path, pair: str) -> Path | None:
  stem = pair_to_stem(pair)
  candidates = [
    datadir / f"{stem}-5m-futures.feather",
    datadir / f"{stem}-5m.feather",
  ]
  for path in candidates:
    if path.is_file():
      return path
  return None


def load_year_trades(results_dir: Path, year: str) -> list[dict]:
  path = find_result_file(results_dir / year / "x8")
  if path is None:
    return []
  return strategy_trades(load_json(path))


def format_row(label: str, stats: YearStats) -> str:
  return (
    f"{label:<42} {stats.added_abs:10.2f} {stats.added_pct:8.2f} "
    f"{stats.runner_count:7d} {stats.hit_rate:6.2f} {stats.avg_hold:7.2f} "
    f"{stats.worst_added:10.2f} {stats.slot_hours:8.1f}"
  )


def print_header():
  print(
    f"{'slice':<42} {'added$':>10} {'added%':>8} {'runners':>7} {'hit':>6} {'avg_h':>7} {'worst$':>10} {'slot_h':>8}"
  )


def evaluate_config(
  config: SweepConfig,
  year_payloads: dict[str, tuple[list[dict], dict[str, list[Candle]]]],
) -> ConfigResult:
  result = ConfigResult(config=config)
  for year, (trades, candles_by_pair) in year_payloads.items():
    candidates = []
    for trade in trades:
      if not is_profitable_long(trade):
        continue
      pair = str(trade.get("pair") or "")
      candles = candles_by_pair.get(pair) or []
      candidates.append((trade, candles))
    runners, skipped = apply_slots(candidates, config)
    result.years[year] = year_stats(year, trades, runners, skipped, len(candidates))
  return result


def pick_best(results: list[ConfigResult], years: tuple[str, ...]) -> ConfigResult:
  def key(item: ConfigResult):
    stats = item.subset(years)
    return (stats.added_abs, stats.hit_rate, -stats.slot_hours)

  return max(results, key=key)


def nfi_runner_note(config: SweepConfig) -> str:
  if config.stop_mode == "cost":
    return "Best stop mode is pure cost; NFI_Runner already uses that stop."
  if config.stop_mode == "cost_buffer":
    return (
      "Best stop mode is cost+0.5% price buffer. NFI_Runner would need to exit "
      "when price <= cost_price * (1 - 0.005) instead of price <= cost_price."
    )
  return (
    "Best stop mode is trailing. NFI_Runner would need to track the peak price "
    f"after conversion and, once price is {config.trail_trigger:.0%} above the "
    "X8 exit, raise the stop to lock half of that open gain (never below cost)."
  )


def load_payloads(results_dir: Path, datadir: Path, years: list[str]):
  payloads = {}
  candle_cache: dict[str, list[Candle]] = {}
  for year in years:
    trades = load_year_trades(results_dir, year)
    if not trades:
      print(f"[warn] no X8 trades for {year} under {results_dir / year / 'x8'}", file=sys.stderr)
      continue
    pairs = sorted({str(trade.get("pair") or "") for trade in trades if trade.get("pair")})
    candles_by_pair = {}
    for pair in pairs:
      if pair not in candle_cache:
        feather = find_feather(datadir, pair)
        if feather is None:
          print(f"[warn] missing 5m feather for {pair} in {datadir}", file=sys.stderr)
          candle_cache[pair] = []
        else:
          candle_cache[pair] = load_feather_candles(feather)
      candles_by_pair[pair] = candle_cache[pair]
    payloads[year] = (trades, candles_by_pair)
  return payloads


def main(argv=None) -> int:
  args = parse_args(argv)
  results_dir = Path(args.results_dir)
  datadir = Path(args.datadir)
  years = [year.strip() for year in str(args.years).split(",") if year.strip()]
  payloads = load_payloads(results_dir, datadir, years)
  if not payloads:
    print("No X8 yearly exports found.", file=sys.stderr)
    return 1

  grid = iter_grid()
  evaluated = [evaluate_config(config, payloads) for config in grid]
  train_years = tuple(year for year in TRAIN_YEARS if year in payloads)
  oos_years = tuple(year for year in OOS_YEARS if year in payloads)
  present_years = tuple(year for year in years if year in payloads)
  best = pick_best(evaluated, train_years or present_years)
  ranked = sorted(evaluated, key=lambda item: item.subset(train_years or present_years).added_abs, reverse=True)

  print("Runner sweep (offline, X8 profitable longs only)")
  print(f"best_train {best.config.label()}")
  print_header()
  for year in present_years:
    print(format_row(year, best.years[year]))
  print(format_row("total", best.subset(present_years)))
  if train_years:
    print(format_row("train " + "+".join(train_years), best.subset(train_years)))
  if oos_years:
    print(format_row("oos " + "+".join(oos_years), best.subset(oos_years)))
  print("top5")
  print_header()
  for item in ranked[:5]:
    stats = item.subset(train_years or present_years)
    print(format_row(item.config.label(), stats))
  print(nfi_runner_note(best.config))

  if args.json_out:
    payload = {
      "best": best.config.label(),
      "note": nfi_runner_note(best.config),
      "top5": [item.config.label() for item in ranked[:5]],
    }
    Path(args.json_out).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
