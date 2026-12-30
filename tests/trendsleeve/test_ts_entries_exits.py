from datetime import timedelta

import pandas as pd
import pytest

from tests.trendsleeve.helpers import NOW
from tests.trendsleeve.helpers import favorable_candle
from tests.trendsleeve.helpers import init_file_db
from tests.trendsleeve.helpers import make_strategy
from tests.trendsleeve.helpers import make_trade
from tests.trendsleeve.helpers import reset_sessions
from tests.trendsleeve.helpers import set_analyzed


def _entry_frame(**overrides):
  row = {
    "close": 120.0,
    "ema_slow": 110.0,
    "rsi": 41.0,
    "breakout_high": 119.0,
    "volume_ok": True,
    "ts_close_1d": 120.0,
    "ts_ema_1d": 100.0,
    "ts_ema_prev_1d": 99.0,
    "ts_close_1w": 120.0,
    "ts_ema_1w": 100.0,
  }
  row.update(overrides)
  prev = dict(row)
  prev["rsi"] = 39.0
  return pd.DataFrame([prev, row])


@pytest.fixture
def file_db(tmp_path):
  db = tmp_path / "sleeve.sqlite"
  init_file_db(db)
  yield db
  reset_sessions()


def test_pullback_entry_requires_htf_regime(file_db):
  strategy = make_strategy()
  strategy.ts_entry_mode = "pullback"
  entered = strategy.populate_entry_trend(_entry_frame(), {"pair": "ETH/USDT:USDT"})
  assert int(entered.iloc[-1]["enter_long"]) == 1
  assert entered.iloc[-1]["enter_tag"] == "ts_pullback"

  blocked = strategy.populate_entry_trend(_entry_frame(ts_close_1d=90.0), {"pair": "ETH/USDT:USDT"})
  assert int(blocked.iloc[-1]["enter_long"]) == 0


def test_breakout_entry_requires_htf_regime(file_db):
  strategy = make_strategy()
  strategy.ts_entry_mode = "breakout"
  entered = strategy.populate_entry_trend(_entry_frame(rsi=55.0), {"pair": "ETH/USDT:USDT"})
  assert int(entered.iloc[-1]["enter_long"]) == 1
  assert entered.iloc[-1]["enter_tag"] == "ts_breakout"

  blocked = strategy.populate_entry_trend(
    _entry_frame(rsi=55.0, ts_close_1w=90.0, ts_ema_1w=100.0), {"pair": "ETH/USDT:USDT"}
  )
  assert int(blocked.iloc[-1]["enter_long"]) == 0


def test_ema_not_rising_blocks_entry(file_db):
  strategy = make_strategy()
  blocked = strategy.populate_entry_trend(_entry_frame(ts_ema_prev_1d=101.0), {"pair": "ETH/USDT:USDT"})
  assert int(blocked.iloc[-1]["enter_long"]) == 0


def test_trail_ratchets_up_only(file_db):
  strategy = make_strategy()
  trade = make_trade()
  set_analyzed(strategy, trade, favorable_candle(ts_close_1d=120.0, ts_atr_1d=2.0))
  assert strategy.custom_exit(trade.pair, trade, NOW, 120.0, 0.20) is None
  first_trail = trade.get_custom_data("ts_trail")
  first_high = trade.get_custom_data("ts_highest_close")
  assert first_high == pytest.approx(120.0)

  set_analyzed(strategy, trade, favorable_candle(ts_close_1d=130.0, ts_atr_1d=2.0))
  strategy.custom_exit(trade.pair, trade, NOW, 130.0, 0.30)
  raised = trade.get_custom_data("ts_trail")
  assert raised > first_trail
  assert trade.get_custom_data("ts_highest_close") == pytest.approx(130.0)

  set_analyzed(strategy, trade, favorable_candle(ts_close_1d=125.0, ts_atr_1d=4.0))
  strategy.custom_exit(trade.pair, trade, NOW, 125.0, 0.25)
  assert trade.get_custom_data("ts_trail") == pytest.approx(raised)
  assert trade.get_custom_data("ts_highest_close") == pytest.approx(130.0)


def test_regime_break_and_time_stop(file_db):
  strategy = make_strategy()
  trade = make_trade()
  set_analyzed(strategy, trade, favorable_candle())
  strategy.custom_exit(trade.pair, trade, NOW, 120.0, 0.20)

  # Close stays above the fee floor (~100.2) and below EMA50, so regime fires
  # instead of the funding-aware floor.
  set_analyzed(strategy, trade, favorable_candle(ts_close_1d=105.0, ts_ema_1d=110.0, ts_atr_1d=20.0))
  trade.set_custom_data("ts_trail", 80.0)
  trade.set_custom_data("ts_highest_close", 120.0)
  assert strategy.custom_exit(trade.pair, trade, NOW, 105.0, 0.05) == "ts_regime"

  trade.set_custom_data("ts_last_progress_at", NOW.replace(tzinfo=None).isoformat())
  trade.set_custom_data("ts_activated_at", NOW.replace(tzinfo=None).isoformat())
  set_analyzed(strategy, trade, favorable_candle())
  trade.set_custom_data("ts_trail", 100.0)
  reason = strategy.custom_exit(trade.pair, trade, NOW + timedelta(days=strategy.ts_time_stop_days), 120.0, 0.15)
  assert reason == "ts_time"


def test_funding_raises_breakeven_floor(file_db):
  strategy = make_strategy()
  plain = make_trade(funding_fees=0.0, amount=1.0, leverage=1.0)
  funded = make_trade(funding_fees=-2.0, amount=1.0, leverage=1.0)
  assert strategy._ts_floor_rate(funded) > strategy._ts_floor_rate(plain)

  set_analyzed(strategy, funded, favorable_candle(ts_close_1d=101.0, ts_atr_1d=0.1))
  funded.set_custom_data("ts_highest_close", 130.0)
  funded.set_custom_data("ts_trail", 90.0)
  funded.set_custom_data("ts_activated_at", NOW.replace(tzinfo=None).isoformat())
  funded.set_custom_data("ts_last_progress_at", NOW.replace(tzinfo=None).isoformat())
  funded.set_custom_data("ts_partial_taken", False)
  # 1d close is above fee-only breakeven but at/under the funding-aware floor.
  floor = strategy._ts_floor_rate(funded)
  set_analyzed(strategy, funded, favorable_candle(ts_close_1d=floor, ts_atr_1d=0.1, ts_ema_1d=90.0))
  assert strategy.custom_exit(funded.pair, funded, NOW, floor, 0.01) == "ts_floor"


def test_hard_stop_is_unleveraged_price_distance(file_db):
  strategy = make_strategy()
  trade = make_trade(open_rate=100.0, leverage=1.0)
  set_analyzed(strategy, trade, favorable_candle(ts_close_1d=100.0, ts_atr_1d=10.0))
  strategy.custom_stoploss(trade.pair, trade, NOW, 100.0, 0.0, False)
  stop_price = strategy._ts_stop_price(trade)
  assert stop_price == pytest.approx(100.0 * (1.0 - strategy.ts_hard_stop))
