from datetime import timedelta
from unittest.mock import patch

import pytest
from freqtrade.persistence import Trade

from NostalgiaForInfinityX8 import NostalgiaForInfinityX8
from tests.runner.helpers import NOW
from tests.runner.helpers import PROFIT_REASON
from tests.runner.helpers import RUNNER_KEYS
from tests.runner.helpers import init_file_db
from tests.runner.helpers import make_strategy
from tests.runner.helpers import make_trade
from tests.runner.helpers import reset_sessions
from tests.runner.helpers import snapshot_custom


def test_runner_custom_data_survives_sqlite_restart_and_cost_stop_continues(tmp_path):
  db = tmp_path / "tradesv3.runner.sqlite"
  init_file_db(db)
  strategy = make_strategy()
  trade = make_trade(amount=10.0, open_rate=100.0)
  Trade.commit()
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON):
    assert strategy.custom_exit(trade.pair, trade, NOW, 104.0, 0.04) is None
  Trade.commit()

  before = snapshot_custom(trade, RUNNER_KEYS)
  assert before["runner"] is True
  assert before["runner_start"] is not None
  stored_cost = float(before["runner_cost_price"])
  assert stored_cost == pytest.approx(strategy.runner_cost_price(trade))
  trade_id = trade.id

  reset_sessions()
  init_file_db(db)
  reloaded = Trade.get_trades([Trade.id == trade_id]).first()
  assert reloaded is not None
  after = snapshot_custom(reloaded, RUNNER_KEYS)
  assert after["runner"] is True
  assert after["runner_start"] == before["runner_start"]
  assert float(after["runner_cost_price"]) == pytest.approx(stored_cost)

  restarted = make_strategy()
  live_cost = restarted.runner_cost_price(reloaded)
  assert live_cost == pytest.approx(stored_cost)
  with patch.object(NostalgiaForInfinityX8, "custom_exit", return_value=PROFIT_REASON):
    # Still a runner after restart: later X8 profit exits stay suppressed.
    assert restarted.custom_exit(reloaded.pair, reloaded, NOW + timedelta(hours=1), 104.0, 0.04) is None
    # Cost stop still uses the recomputed whole-trade break-even, not entry.
    assert live_cost > reloaded.open_rate
    assert (
      restarted.custom_exit(reloaded.pair, reloaded, NOW + timedelta(hours=2), live_cost, -0.01) == "runner_cost_stop"
    )
  reset_sessions()
