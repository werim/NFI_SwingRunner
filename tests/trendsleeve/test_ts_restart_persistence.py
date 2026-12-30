from datetime import timedelta

import pandas as pd
import pytest
from freqtrade.persistence import Trade

from NFI_SwingRunner import NFI_SwingRunner
from tests.trendsleeve.helpers import NOW
from tests.trendsleeve.helpers import SLEEVE_KEYS
from tests.trendsleeve.helpers import SWINGRUNNER_KEYS
from tests.trendsleeve.helpers import favorable_candle
from tests.trendsleeve.helpers import init_file_db
from tests.trendsleeve.helpers import make_strategy
from tests.trendsleeve.helpers import make_trade
from tests.trendsleeve.helpers import reset_sessions
from tests.trendsleeve.helpers import set_analyzed
from tests.trendsleeve.helpers import snapshot_custom


def test_sleeve_custom_data_survives_sqlite_restart_and_trail_continues(tmp_path):
  db = tmp_path / "tradesv3.sleeve.sqlite"
  init_file_db(db)
  strategy = make_strategy()
  trade = make_trade(open_rate=100.0)
  set_analyzed(strategy, trade, favorable_candle(ts_close_1d=120.0, ts_atr_1d=2.0))
  assert strategy.custom_exit(trade.pair, trade, NOW, 120.0, 0.20) is None
  Trade.commit()

  before = snapshot_custom(trade, SLEEVE_KEYS)
  assert before["ts_highest_close"] == pytest.approx(120.0)
  assert before["ts_trail"] is not None
  assert before["ts_partial_taken"] is False
  stored_trail = float(before["ts_trail"])
  trade_id = trade.id

  reset_sessions()
  init_file_db(db)
  reloaded = Trade.get_trades([Trade.id == trade_id]).first()
  assert reloaded is not None
  after = snapshot_custom(reloaded, SLEEVE_KEYS)
  assert after == before

  restarted = make_strategy()
  # A lower 1d close must not reset the stored high back to the entry price.
  set_analyzed(restarted, reloaded, favorable_candle(ts_close_1d=118.0, ts_atr_1d=2.0))
  restarted.custom_exit(reloaded.pair, reloaded, NOW + timedelta(hours=1), 118.0, 0.18)
  assert reloaded.get_custom_data("ts_highest_close") == pytest.approx(120.0)
  assert float(reloaded.get_custom_data("ts_trail")) == pytest.approx(stored_trail)
  assert float(reloaded.get_custom_data("ts_highest_close")) != pytest.approx(reloaded.open_rate)

  # A new 1d closing high ratchets from the stored trail, not from entry.
  set_analyzed(restarted, reloaded, favorable_candle(ts_close_1d=130.0, ts_atr_1d=2.0))
  restarted.custom_exit(reloaded.pair, reloaded, NOW + timedelta(hours=2), 130.0, 0.30)
  assert reloaded.get_custom_data("ts_highest_close") == pytest.approx(130.0)
  assert float(reloaded.get_custom_data("ts_trail")) > stored_trail
  reset_sessions()


def test_swingrunner_custom_data_keys_survive_sqlite_restart(tmp_path):
  db = tmp_path / "tradesv3.swingrunner.sqlite"
  init_file_db(db)
  trade = make_trade(enter_tag="1", leverage=3.0, stake=1000.0 / 3.0, amount=10.0)
  stamp = NOW.replace(tzinfo=None).isoformat()
  trade.set_custom_data("sr_runner", True)
  trade.set_custom_data("sr_highest_close", 125.0)
  trade.set_custom_data("sr_trail", 114.0)
  trade.set_custom_data("sr_activated_at", stamp)
  trade.set_custom_data("sr_last_progress_at", stamp)
  trade.set_custom_data("sr_pending_tp1", False)
  Trade.commit()
  before = snapshot_custom(trade, SWINGRUNNER_KEYS)
  trade_id = trade.id

  reset_sessions()
  init_file_db(db)
  reloaded = Trade.get_trades([Trade.id == trade_id]).first()
  assert snapshot_custom(reloaded, SWINGRUNNER_KEYS) == before

  runner = NFI_SwingRunner.__new__(NFI_SwingRunner)
  runner.sr_chandelier_k = 3.0
  runner.sr_time_stop_days = 10
  runner.sr_floor_rate = None
  candle = pd.Series(
    {
      "sr_close_1d": 124.0,
      "sr_ema_1d": 100.0,
      "sr_atr_1d": 4.0,
      "sr_swing_low_1d": 100.0,
    }
  )
  runner._sr_update_runner_state(reloaded, candle, NOW)
  assert reloaded.get_custom_data("sr_highest_close") == pytest.approx(125.0)
  assert float(reloaded.get_custom_data("sr_trail")) >= 114.0
  reset_sessions()
