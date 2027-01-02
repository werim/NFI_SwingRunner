from datetime import timedelta
from unittest.mock import patch

from NostalgiaForInfinityX8 import NostalgiaForInfinityX8
from tests.runner.helpers import NOW
from tests.runner.helpers import PROFIT_REASON
from tests.runner.helpers import init_memory_db
from tests.runner.helpers import make_strategy
from tests.runner.helpers import make_trade
from tests.runner.helpers import reset_sessions


def run_exit(strategy, trade, profit=0.04, rate=104.0, when=NOW):
  return strategy.custom_exit(trade.pair, trade, when, rate, profit)


def test_slot_limit_keeps_x8_profit_exit_when_full():
  init_memory_db()
  strategy = make_strategy()
  strategy.runner_max_slots = 3
  runners = []
  for idx in range(3):
    trade = make_trade(pair=f"P{idx}/USDT:USDT")
    trade.set_custom_data("runner", True)
    trade.set_custom_data("runner_start", NOW.isoformat())
    runners.append(trade)
  from freqtrade.persistence import Trade

  Trade.commit()
  candidate = make_trade(pair="NEW/USDT:USDT")
  Trade.commit()
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON):
    assert run_exit(strategy, candidate) == PROFIT_REASON
  assert not candidate.get_custom_data("runner")
  reset_sessions()


def test_slot_limit_allows_convert_when_one_slot_free():
  init_memory_db()
  strategy = make_strategy()
  strategy.runner_max_slots = 3
  for idx in range(2):
    trade = make_trade(pair=f"P{idx}/USDT:USDT")
    trade.set_custom_data("runner", True)
  from freqtrade.persistence import Trade

  Trade.commit()
  candidate = make_trade(pair="NEW/USDT:USDT")
  Trade.commit()
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON):
    assert run_exit(strategy, candidate) is None
  assert candidate.get_custom_data("runner") is True
  reset_sessions()


def test_timeout_uses_runner_start_not_trade_open():
  init_memory_db()
  strategy = make_strategy()
  trade = make_trade()
  trade.set_custom_data("runner", True)
  trade.set_custom_data("runner_start", NOW.isoformat())
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=None):
    still_open = NOW + timedelta(hours=71)
    assert run_exit(strategy, trade, profit=0.05, rate=104.0, when=still_open) is None
    timed_out = NOW + timedelta(hours=72)
    assert run_exit(strategy, trade, profit=0.05, rate=104.0, when=timed_out) == "runner_timeout"
  reset_sessions()


def test_config_overrides_and_enabled_false_parity():
  init_memory_db()
  strategy = make_strategy(
    {
      "runner_parameters": {
        "enabled": False,
        "max_slots": 1,
        "tp_roe": 0.50,
        "max_hours": 12,
      }
    }
  )
  trade = make_trade()
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON) as parent_exit:
    assert run_exit(strategy, trade) == PROFIT_REASON
  parent_exit.assert_called_once()
  assert not trade.get_custom_data("runner")
  assert strategy.runner_enabled is False
  assert strategy.runner_max_slots == 1
  assert strategy.runner_tp_roe == 0.50
  assert strategy.runner_max_hours == 12.0

  trade.set_custom_data("runner", True)
  with patch.object(NostalgiaForInfinityX8, "adjust_trade_position", return_value=(10.0, "grind_1_entry")) as grind:
    result = strategy.adjust_trade_position(trade, NOW, 104.0, 0.04, 5.0, 10000.0, 104.0, 104.0, 0.04, 0.04)
  grind.assert_called_once()
  assert result == (10.0, "grind_1_entry")
  reset_sessions()


def test_enabled_false_custom_exit_matches_x8_for_short_and_long():
  init_memory_db()
  strategy = make_strategy({"runner_parameters": {"enabled": False}})
  long_trade = make_trade("1")
  short_trade = make_trade("501", is_short=True, pair="BTC/USDT:USDT")
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON):
    assert run_exit(strategy, long_trade) == PROFIT_REASON
    assert run_exit(strategy, short_trade) == PROFIT_REASON
  reset_sessions()
