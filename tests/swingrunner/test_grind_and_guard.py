import ast
import inspect
from pathlib import Path

from NFI_SwingRunner import NFI_SwingRunner
from NostalgiaForInfinityX8 import NostalgiaForInfinityX8
from tests.swingrunner.helpers import add_order
from tests.swingrunner.helpers import make_strategy
from tests.swingrunner.helpers import make_trade
from tests.swingrunner.helpers import teardown_trade
from tests.swingrunner.test_runner_flow import run_adjust


X8_PATH = Path(__file__).parents[2] / "NostalgiaForInfinityX8.py"


def test_x8_grind_v4_does_not_retry_sr_tp1_partial_fill():
  """X8 grind v4 retries only a known tag list; sr_tp1 is intentionally absent."""
  source = X8_PATH.read_text()
  assert '"partial_exit"' in source
  retry_block_start = source.index("if partial_tag in (")
  retry_block = source[retry_block_start : retry_block_start + 800]
  assert "sr_tp1" not in retry_block
  assert "derisk_level_1" in retry_block
  # Unattributed exits reduce grind-first initial_amount because they do not
  # start with grind_/buyback_/rebuy_. sr_tp1 is in that unattributed class.
  assert 'elif not order_tag.startswith(("grind_", "buyback_", "rebuy_")):' in source


def test_upstream_signatures_and_reason_names_are_stable():
  x8 = NostalgiaForInfinityX8
  runner = NFI_SwingRunner
  for name in (
    "informative_pairs",
    "populate_indicators",
    "custom_exit",
    "adjust_trade_position",
    "confirm_trade_exit",
  ):
    assert inspect.signature(getattr(x8, name)) == inspect.signature(getattr(x8, name))
    assert hasattr(runner, name)

  assert inspect.signature(x8.custom_exit) == inspect.signature(runner.custom_exit)
  assert inspect.signature(x8.adjust_trade_position) == inspect.signature(runner.adjust_trade_position)
  assert inspect.signature(x8.informative_pairs) == inspect.signature(runner.informative_pairs)
  assert inspect.signature(x8.populate_indicators) == inspect.signature(runner.populate_indicators)

  assert x8.long_normal_mode_tags == ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13"]
  assert x8.long_rapid_mode_tags == ["101", "102", "103", "104", "105", "106", "107", "108", "109", "110"]
  assert x8.info_timeframes == ["15m", "1h", "4h", "1d"]
  assert x8.long_scalp_mode_tags[0] == "161"
  assert x8.long_grind_mode_tags == ["120"]

  confirm_src = inspect.getsource(x8.confirm_trade_exit)
  assert "stop_loss" in confirm_src
  assert "trailing_stop_loss" in confirm_src
  # Subclass must leave confirm_trade_exit untouched.
  assert runner.confirm_trade_exit is x8.confirm_trade_exit

  switch_src = inspect.getsource(x8.info_switcher)
  assert 'info_timeframe == "1d"' in switch_src
  assert "not supported as informative timeframe" in switch_src

  tree = ast.parse(X8_PATH.read_text())
  names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
  for required in (
    "custom_exit",
    "adjust_trade_position",
    "confirm_trade_exit",
    "informative_pairs",
    "populate_indicators",
    "info_switcher",
    "long_grind_adjust_trade_position_v4",
  ):
    assert required in names


def test_subclass_retries_sr_tp1_remainder_that_x8_ignores():
  strategy = make_strategy()
  trade = make_trade("1")
  try:
    add_order(trade, trade.exit_side, "sr_tp1", 4.0, 1.0, "canceled")
    trade.set_custom_data("sr_runner", True)
    result = run_adjust(strategy, trade)
    assert result is not None and result[1] == "sr_tp1"
    assert result[0] < 0.0
  finally:
    teardown_trade()
