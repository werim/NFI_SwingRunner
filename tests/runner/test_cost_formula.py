import pytest

from tests.runner.helpers import add_order
from tests.runner.helpers import expected_cost
from tests.runner.helpers import init_memory_db
from tests.runner.helpers import make_strategy
from tests.runner.helpers import make_trade
from tests.runner.helpers import reset_sessions


@pytest.fixture
def strategy():
  init_memory_db()
  yield make_strategy()
  reset_sessions()


def test_cost_is_above_entry_because_of_fees(strategy):
  trade = make_trade(amount=10.0, open_rate=100.0, fee=0.001)
  cost = strategy.runner_cost_price(trade)
  assert cost > trade.open_rate
  assert cost == pytest.approx(expected_cost(trade))
  assert trade.calculate_profit(cost).total_profit == pytest.approx(0.0, abs=1e-8)


def test_cost_uses_dca_average_not_first_entry(strategy):
  trade = make_trade(amount=10.0, open_rate=100.0, fee=0.001)
  add_order(trade, trade.entry_side, "dca", 10.0, 10.0, price=90.0)
  assert trade.amount == pytest.approx(20.0)
  assert trade.open_rate == pytest.approx(95.0)
  cost = strategy.runner_cost_price(trade)
  first_entry_fee_be = 100.0 * (1.0 + trade.fee_open) / (1.0 - trade.fee_close)
  assert cost < first_entry_fee_be
  assert cost == pytest.approx(expected_cost(trade))
  assert trade.calculate_profit(cost).total_profit == pytest.approx(0.0, abs=1e-8)


def test_cost_includes_partial_exit_realized_profit_and_fees(strategy):
  trade = make_trade(amount=10.0, open_rate=100.0, fee=0.001)
  add_order(trade, trade.entry_side, "rebuy_1", 10.0, 10.0, price=90.0)
  add_order(trade, trade.exit_side, "grind_1_exit", 5.0, 5.0, price=110.0)
  assert trade.amount == pytest.approx(15.0)
  assert trade.realized_profit != 0.0
  cost = strategy.runner_cost_price(trade)
  no_partial = make_trade(amount=15.0, open_rate=trade.open_rate, fee=0.001, pair="BTC/USDT:USDT")
  assert cost < strategy.runner_cost_price(no_partial)
  assert cost == pytest.approx(expected_cost(trade))
  profit = trade.calculate_profit(cost)
  assert profit.total_profit == pytest.approx(0.0, abs=1e-6)
  # Stopping at the first entry price would ignore DCA, fees, and the grind fill.
  assert cost != pytest.approx(100.0)


def test_negative_funding_raises_cost(strategy):
  trade = make_trade(amount=10.0, open_rate=100.0, fee=0.001, funding_fees=-2.0)
  trade.funding_fees = -2.0
  cost = strategy.runner_cost_price(trade)
  plain = make_trade(amount=10.0, open_rate=100.0, fee=0.001, pair="BTC/USDT:USDT")
  assert cost > strategy.runner_cost_price(plain)
  assert trade.calculate_profit(cost).total_profit == pytest.approx(0.0, abs=1e-6)
