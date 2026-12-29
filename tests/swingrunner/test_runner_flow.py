from unittest.mock import patch

import pytest

from NostalgiaForInfinityX8 import NostalgiaForInfinityX8
from tests.swingrunner.helpers import NOW
from tests.swingrunner.helpers import add_order
from tests.swingrunner.helpers import favorable_candle
from tests.swingrunner.helpers import make_strategy
from tests.swingrunner.helpers import make_trade
from tests.swingrunner.helpers import set_analyzed
from tests.swingrunner.helpers import teardown_trade


PROFIT_REASON = "exit_profit_long_normal_t_3_1 ( 1)"
DOOM_REASON = "exit_long_normal_stoploss_doom ( 1)"
ABANDON_REASON = "exit_abandon_stake ( 1)"
BAD_TRADE_REASON = "exit_bad_trade_abandon_4d ( 1)"


@pytest.fixture
def runner_case():
  strategy = make_strategy()
  trade = make_trade("1")
  set_analyzed(strategy, trade, favorable_candle())
  yield strategy, trade
  teardown_trade()


def run_exit(strategy, trade, profit=0.04, rate=104.0, when=NOW):
  return strategy.custom_exit(trade.pair, trade, when, rate, profit)


def run_adjust(strategy, trade, rate=104.0, min_stake=5.0):
  return strategy.adjust_trade_position(trade, NOW, rate, 0.04, min_stake, 10000.0, rate, rate, 0.04, 0.04)


def test_profit_exit_suppressed_and_partial_issued_when_regime_favorable(runner_case):
  strategy, trade = runner_case
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON):
    assert run_exit(strategy, trade) is None
  assert trade.get_custom_data("sr_pending_tp1") is True

  with patch.object(NostalgiaForInfinityX8, "adjust_trade_position", return_value=None) as grind:
    result = run_adjust(strategy, trade)
  grind.assert_not_called()
  assert result is not None
  stake, tag = result
  assert tag == "sr_tp1"
  assert stake < 0.0
  assert abs(stake) == pytest.approx(trade.stake_amount * strategy.sr_partial_ratio)
  remain = trade.stake_amount + stake
  assert remain > 5.0
  assert trade.get_custom_data("sr_runner") is True


@pytest.mark.parametrize("enter_tag", ["161", "120", "61", "41"])
def test_non_allowlisted_tags_keep_x8_profit_exit(runner_case, enter_tag):
  strategy, trade = runner_case
  trade.enter_tag = enter_tag
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON):
    assert run_exit(strategy, trade) == PROFIT_REASON
  assert not trade.get_custom_data("sr_pending_tp1")


def test_unfavorable_regime_keeps_x8_profit_exit(runner_case):
  strategy, trade = runner_case
  set_analyzed(strategy, trade, favorable_candle(sr_close_1d=90.0, sr_ema_1d=100.0))
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON):
    assert run_exit(strategy, trade) == PROFIT_REASON


@pytest.mark.parametrize("reason", [DOOM_REASON, ABANDON_REASON, BAD_TRADE_REASON, "exit_long_normal_stoploss ( 1)"])
def test_loss_side_exits_pass_through(runner_case, reason):
  strategy, trade = runner_case
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=reason):
    assert run_exit(strategy, trade, profit=-0.08, rate=92.0) == reason
  trade.set_custom_data("sr_runner", True)
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=reason):
    assert run_exit(strategy, trade, profit=-0.08, rate=92.0) == reason


def test_trail_ratchets_up_only(runner_case):
  strategy, trade = runner_case
  trade.set_custom_data("sr_runner", True)
  trade.set_custom_data("sr_highest_close", 120.0)
  trade.set_custom_data("sr_trail", 114.0)
  trade.set_custom_data("sr_progress_key", NOW.isoformat())
  trade.set_custom_data("sr_progress_at", NOW.replace(tzinfo=None).isoformat())
  trade.set_custom_data("sr_last_progress_at", NOW.replace(tzinfo=None).isoformat())
  trade.set_custom_data("sr_activated_at", NOW.replace(tzinfo=None).isoformat())

  set_analyzed(strategy, trade, favorable_candle(sr_close_1d=130.0, sr_atr_1d=2.0, sr_swing_low_1d=118.0))
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=None):
    assert run_exit(strategy, trade, profit=0.20, rate=130.0) is None
  raised = trade.get_custom_data("sr_trail")
  assert raised > 114.0

  set_analyzed(strategy, trade, favorable_candle(sr_close_1d=125.0, sr_atr_1d=4.0, sr_swing_low_1d=100.0))
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=None):
    run_exit(strategy, trade, profit=0.18, rate=125.0)
  assert trade.get_custom_data("sr_trail") == pytest.approx(raised)


def test_time_stop_and_regime_break_exits(runner_case):
  strategy, trade = runner_case
  trade.set_custom_data("sr_runner", True)
  trade.set_custom_data("sr_highest_close", 120.0)
  trade.set_custom_data("sr_trail", 100.0)
  trade.set_custom_data("sr_activated_at", (NOW.replace(tzinfo=None)).isoformat())
  stale = NOW.replace(tzinfo=None).isoformat()
  trade.set_custom_data("sr_last_progress_at", stale)

  from datetime import timedelta

  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=None):
    reason = strategy.custom_exit(trade.pair, trade, NOW + timedelta(days=strategy.sr_time_stop_days), 120.0, 0.15)
  assert reason == "sr_time"

  trade.open_rate = 80.0
  set_analyzed(
    strategy,
    trade,
    favorable_candle(sr_close_1d=95.0, sr_ema_1d=100.0, sr_atr_1d=20.0, sr_swing_low_1d=80.0),
  )
  trade.set_custom_data("sr_trail", 80.0)
  trade.set_custom_data("sr_last_progress_at", NOW.replace(tzinfo=None).isoformat())
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=None):
    assert run_exit(strategy, trade, profit=0.02, rate=95.0) == "sr_regime"


def test_grind_addons_blocked_in_runner_mode(runner_case):
  strategy, trade = runner_case
  trade.set_custom_data("sr_runner", True)
  with patch.object(NostalgiaForInfinityX8, "adjust_trade_position", return_value=(25.0, "grind_1_entry")):
    assert run_adjust(strategy, trade) is None
  with patch.object(NostalgiaForInfinityX8, "adjust_trade_position", return_value=(-10.0, "derisk_level_1")):
    assert run_adjust(strategy, trade) == (-10.0, "derisk_level_1")


def test_sr_tp1_partial_fill_is_retried_by_subclass(runner_case):
  strategy, trade = runner_case
  trade.set_custom_data("sr_runner", True)
  add_order(trade, trade.exit_side, "sr_tp1", 5.5, 2.0, "canceled", price=104.0)
  with patch.object(NostalgiaForInfinityX8, "adjust_trade_position", return_value=None) as grind:
    result = run_adjust(strategy, trade, rate=104.0)
  grind.assert_not_called()
  assert result is not None
  assert result[1] == "sr_tp1"
  assert result[0] < 0.0
