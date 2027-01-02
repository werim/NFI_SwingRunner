from datetime import timedelta
from unittest.mock import patch

import pytest

from NostalgiaForInfinityX8 import NostalgiaForInfinityX8
from tests.runner.helpers import DERISK_REASON
from tests.runner.helpers import DOOM_REASON
from tests.runner.helpers import GRIND_REASON
from tests.runner.helpers import NOW
from tests.runner.helpers import PROFIT_REASON
from tests.runner.helpers import init_memory_db
from tests.runner.helpers import make_strategy
from tests.runner.helpers import make_trade
from tests.runner.helpers import reset_sessions


@pytest.fixture
def long_case():
  init_memory_db()
  strategy = make_strategy()
  trade = make_trade("1")
  yield strategy, trade
  reset_sessions()


def run_exit(strategy, trade, profit=0.04, rate=104.0, when=NOW):
  return strategy.custom_exit(trade.pair, trade, when, rate, profit)


def run_adjust(strategy, trade, rate=104.0):
  return strategy.adjust_trade_position(trade, NOW, rate, 0.04, 5.0, 10000.0, rate, rate, 0.04, 0.04)


def test_profit_exit_converts_long_to_runner(long_case):
  strategy, trade = long_case
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON):
    assert run_exit(strategy, trade) is None
  assert trade.get_custom_data("runner") is True
  assert trade.get_custom_data("runner_start") is not None
  assert trade.get_custom_data("runner_cost_price") == pytest.approx(strategy.runner_cost_price(trade))


def test_loss_exit_is_not_converted(long_case):
  strategy, trade = long_case
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=DOOM_REASON):
    assert run_exit(strategy, trade, profit=-0.08, rate=92.0) == DOOM_REASON
  assert not trade.get_custom_data("runner")


@pytest.mark.parametrize("reason", [GRIND_REASON, DERISK_REASON, "exit_long_grind_first ( 201)"])
def test_grind_and_derisk_profit_exits_are_not_converted(long_case, reason):
  strategy, trade = long_case
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=reason):
    assert run_exit(strategy, trade) == reason
  assert not trade.get_custom_data("runner")


def test_short_profit_exit_matches_x8(long_case):
  strategy, trade = long_case
  trade.is_short = True
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON) as parent:
    assert run_exit(strategy, trade) == PROFIT_REASON
  parent.assert_called_once()
  assert not trade.get_custom_data("runner")


def test_runner_cost_stop_tp_and_timeout(long_case):
  strategy, trade = long_case
  trade.set_custom_data("runner", True)
  trade.set_custom_data("runner_start", NOW.isoformat())
  cost = strategy.runner_cost_price(trade)

  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=None):
    assert run_exit(strategy, trade, profit=-0.01, rate=cost) == "runner_cost_stop"
    tp_rate = trade.open_rate * 1.20
    assert trade.calc_profit_ratio(tp_rate) >= strategy.runner_tp_roe
    assert run_exit(strategy, trade, profit=0.30, rate=tp_rate) == "runner_tp"
    later = NOW + timedelta(hours=strategy.runner_max_hours)
    assert run_exit(strategy, trade, profit=0.05, rate=104.0, when=later) == "runner_timeout"
    assert run_exit(strategy, trade, profit=0.05, rate=104.0) is None


def test_runner_suppresses_later_x8_profit_exit(long_case):
  strategy, trade = long_case
  trade.set_custom_data("runner", True)
  trade.set_custom_data("runner_start", NOW.isoformat())
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON):
    assert run_exit(strategy, trade, profit=0.05, rate=104.0) is None


def test_runner_cost_stop_preempts_x8_doom_below_cost(long_case):
  strategy, trade = long_case
  trade.set_custom_data("runner", True)
  trade.set_custom_data("runner_start", NOW.isoformat())
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=DOOM_REASON):
    assert run_exit(strategy, trade, profit=-0.20, rate=80.0) == "runner_cost_stop"


def test_runner_passes_x8_loss_exit_above_cost(long_case):
  strategy, trade = long_case
  trade.set_custom_data("runner", True)
  trade.set_custom_data("runner_start", NOW.isoformat())
  cost = strategy.runner_cost_price(trade)
  rate = cost + 0.5
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=DOOM_REASON):
    assert run_exit(strategy, trade, profit=-0.01, rate=rate) == DOOM_REASON


def test_adjust_returns_none_while_runner(long_case):
  strategy, trade = long_case
  trade.set_custom_data("runner", True)
  with patch.object(NostalgiaForInfinityX8, "adjust_trade_position", return_value=(25.0, "grind_1_entry")) as grind:
    assert run_adjust(strategy, trade) is None
  grind.assert_not_called()


def test_adjust_calls_x8_when_not_runner(long_case):
  strategy, trade = long_case
  with patch.object(NostalgiaForInfinityX8, "adjust_trade_position", return_value=(25.0, "grind_1_entry")):
    assert run_adjust(strategy, trade) == (25.0, "grind_1_entry")


def test_confirm_trade_exit_allows_runner_reasons(long_case):
  strategy, trade = long_case
  kwargs = dict(
    pair=trade.pair,
    trade=trade,
    order_type="limit",
    amount=trade.amount,
    rate=100.0,
    time_in_force="gtc",
    current_time=NOW,
  )
  assert strategy.confirm_trade_exit(exit_reason="runner_cost_stop", **kwargs) is True
  assert strategy.confirm_trade_exit(exit_reason="runner_tp", **kwargs) is True
  assert strategy.confirm_trade_exit(exit_reason="runner_timeout", **kwargs) is True
  assert strategy.confirm_trade_exit(exit_reason="stop_loss", **kwargs) is False
  assert NFI_Runner_confirm_is_inherited()


def NFI_Runner_confirm_is_inherited():
  from NFI_Runner import NFI_Runner

  return NFI_Runner.confirm_trade_exit is NostalgiaForInfinityX8.confirm_trade_exit
