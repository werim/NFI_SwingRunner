import hashlib
import inspect
from pathlib import Path

from freqtrade.strategy.interface import IStrategy

from NFI_TrendSleeve import NFI_TrendSleeve
from NostalgiaForInfinityX8 import NostalgiaForInfinityX8


ROOT = Path(__file__).parents[2]
X8_SHA256 = "c0345ff88a57187ee96a9f01409f4f5843e4398b5cc721ff8dd1d1293c4b353e"


def test_sleeve_is_standalone_and_does_not_override_confirm_trade_exit():
  assert not issubclass(NFI_TrendSleeve, NostalgiaForInfinityX8)
  assert issubclass(NFI_TrendSleeve, IStrategy)
  assert NFI_TrendSleeve.confirm_trade_exit is IStrategy.confirm_trade_exit
  source = inspect.getsource(NFI_TrendSleeve)
  assert "def confirm_trade_exit" not in source
  assert NFI_TrendSleeve.can_short is False
  assert NFI_TrendSleeve.position_adjustment_enable is False
  assert NFI_TrendSleeve.timeframe == "5m"


def test_x8_file_is_untouched():
  digest = hashlib.sha256((ROOT / "NostalgiaForInfinityX8.py").read_bytes()).hexdigest()
  assert digest == X8_SHA256


def test_adjust_trade_position_is_not_used_for_dca():
  strategy = NFI_TrendSleeve.__new__(NFI_TrendSleeve)
  assert strategy.position_adjustment_enable is False
  # IStrategy default returns None; the sleeve does not add buys.
  assert "def adjust_trade_position" not in inspect.getsource(NFI_TrendSleeve)


def test_default_leverage_is_one():
  strategy = NFI_TrendSleeve.__new__(NFI_TrendSleeve)
  strategy.ts_leverage = 1.0
  strategy.config = {}
  assert strategy.leverage("ETH/USDT:USDT", None, 100.0, 3.0, 20.0, "ts_pullback", "long") == 1.0
  strategy.ts_leverage = 2.0
  assert strategy.leverage("ETH/USDT:USDT", None, 100.0, 3.0, 20.0, "ts_pullback", "long") == 2.0
