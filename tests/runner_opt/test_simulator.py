from datetime import datetime
from datetime import timedelta
from datetime import timezone

from tools.runner_opt.sweep import Candle
from tools.runner_opt.sweep import SweepConfig
from tools.runner_opt.sweep import apply_slots
from tools.runner_opt.sweep import cost_price
from tools.runner_opt.sweep import simulate_runner
from tools.runner_opt.sweep import tp_price


START = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)


def _trade(**overrides):
  trade = {
    "pair": "ETH/USDT:USDT",
    "is_short": False,
    "open_rate": 100.0,
    "close_rate": 103.0,
    "open_date": (START - timedelta(hours=6)).isoformat(),
    "close_date": START.isoformat(),
    "fee_open": 0.001,
    "fee_close": 0.001,
    "amount": 10.0,
    "stake_amount": 1000.0 / 3.0,
    "leverage": 3.0,
    "profit_abs": 28.0,
    "profit_ratio": 0.084,
    "funding_fees": 0.0,
    "realized_profit": 0.0,
  }
  trade.update(overrides)
  return trade


def _candle(minutes, open_, high, low, close):
  return Candle(
    ts=START + timedelta(minutes=minutes),
    open=open_,
    high=high,
    low=low,
    close=close,
  )


def test_cost_uses_full_formula_when_export_has_funding_and_realized():
  trade = _trade(funding_fees=-2.0, realized_profit=1.0)
  # P = (10*100*1.001 - (-2) - 1) / (10*0.999) = 1002.0 / 9.99
  assert cost_price(trade) == (10.0 * 100.0 * 1.001 + 2.0 - 1.0) / (10.0 * 0.999)


def test_cost_falls_back_when_realized_or_funding_missing():
  trade = _trade()
  del trade["realized_profit"]
  del trade["funding_fees"]
  assert cost_price(trade) == 100.0 * 1.001 / 0.999


def test_take_profit_hits_on_high():
  trade = _trade()
  config = SweepConfig(max_slots=1, tp_roe=0.15, max_hours=24, stop_mode="cost")
  target = tp_price(trade, 0.15)
  candles = [
    _candle(5, 103.0, 103.2, 102.8, 103.1),
    _candle(10, 103.1, target + 0.1, 103.0, target),
  ]
  result = simulate_runner(trade, candles, config)
  assert result is not None
  assert result.reason == "tp"
  assert result.exit_rate == target
  assert result.added_abs > 0.0


def test_cost_stop_hits_on_low_and_beats_tp_on_same_candle():
  trade = _trade()
  config = SweepConfig(max_slots=1, tp_roe=0.15, max_hours=24, stop_mode="cost")
  cost = cost_price(trade)
  target = tp_price(trade, 0.15)
  candles = [_candle(5, 103.0, target + 1.0, cost - 0.1, 102.0)]
  result = simulate_runner(trade, candles, config)
  assert result is not None
  assert result.reason == "cost_stop"
  assert result.exit_rate == cost
  assert result.added_abs < 0.0


def test_timeout_exits_at_close_after_max_hours():
  trade = _trade()
  config = SweepConfig(max_slots=1, tp_roe=0.60, max_hours=1, stop_mode="cost")
  candles = [
    _candle(5, 103.0, 103.4, 102.9, 103.2),
    _candle(60, 103.2, 103.5, 103.0, 103.3),
  ]
  result = simulate_runner(trade, candles, config)
  assert result is not None
  assert result.reason == "timeout"
  assert result.exit_rate == 103.3
  assert result.hold_hours == 1.0


def test_cost_buffer_stop_is_half_percent_below_cost():
  trade = _trade()
  config = SweepConfig(max_slots=1, tp_roe=0.60, max_hours=24, stop_mode="cost_buffer")
  cost = cost_price(trade)
  buffer_stop = cost * (1.0 - 0.005)
  candles = [_candle(5, 103.0, 103.1, buffer_stop - 0.01, 102.0)]
  result = simulate_runner(trade, candles, config)
  assert result is not None
  assert result.reason == "cost_buffer_stop"
  assert result.exit_rate == buffer_stop


def test_trailing_locks_half_open_gain_after_trigger():
  trade = _trade()
  config = SweepConfig(max_slots=1, tp_roe=0.90, max_hours=24, stop_mode="trail", trail_trigger=0.05)
  # Start 103; +5% trigger = 108.15. Peak 110 locks 103 + 0.5*(110-103) = 106.5
  candles = [
    _candle(5, 103.0, 110.0, 107.0, 109.0),
    _candle(10, 109.0, 109.2, 106.4, 106.5),
  ]
  result = simulate_runner(trade, candles, config)
  assert result is not None
  assert result.reason == "trail_stop"
  assert abs(result.exit_rate - 106.5) < 1e-9


def test_slot_limit_keeps_x8_exit_when_full():
  first = _trade(pair="ETH/USDT:USDT", close_date=START.isoformat())
  second = _trade(
    pair="BTC/USDT:USDT",
    close_date=(START + timedelta(minutes=10)).isoformat(),
    close_rate=103.0,
  )
  config = SweepConfig(max_slots=1, tp_roe=0.60, max_hours=24, stop_mode="cost")
  hold = [
    _candle(5, 103.0, 103.2, 102.9, 103.1),
    _candle(60, 103.1, 103.3, 103.0, 103.2),
    Candle(ts=START + timedelta(hours=24), open=103.2, high=103.3, low=103.0, close=103.1),
  ]
  later = [
    Candle(ts=START + timedelta(minutes=15), open=103.0, high=103.2, low=102.9, close=103.1),
    Candle(ts=START + timedelta(hours=24, minutes=10), open=103.1, high=103.2, low=103.0, close=103.0),
  ]
  runners, skipped = apply_slots([(first, hold), (second, later)], config)
  assert len(runners) == 1
  assert runners[0].pair == "ETH/USDT:USDT"
  assert skipped == 1
