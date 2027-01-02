from datetime import datetime
from datetime import timedelta
from datetime import timezone
from unittest.mock import MagicMock

from freqtrade.enums import CandleType
from freqtrade.enums import RunMode
from freqtrade.enums import TradingMode
from freqtrade.persistence import Order
from freqtrade.persistence import Trade
from freqtrade.persistence.custom_data import CustomDataWrapper
from freqtrade.persistence.custom_data import _CustomData
from freqtrade.persistence.models import init_db

from NFI_Runner import NFI_Runner


NOW = datetime(2026, 10, 8, 12, tzinfo=timezone.utc)

RUNNER_KEYS = ("runner", "runner_start", "runner_cost_price")

PROFIT_REASON = "exit_profit_long_normal_t_3_1 ( 1)"
GRIND_REASON = "exit_profit_long_grind_t_1_1 ( 120)"
DERISK_REASON = "derisk_level_1"
DOOM_REASON = "exit_long_normal_stoploss_doom ( 1)"


def enable_db():
  Trade.use_db = True
  CustomDataWrapper.use_db = True


def init_memory_db():
  enable_db()
  init_db("sqlite://")


def init_file_db(path):
  enable_db()
  init_db(f"sqlite:///{path}")


def reset_sessions():
  if getattr(Trade, "session", None) is not None:
    Trade.session.remove()
  if getattr(_CustomData, "session", None) is not None:
    _CustomData.session.remove()


def make_strategy(config_extra=None):
  strategy = NFI_Runner.__new__(NFI_Runner)
  strategy.config = {
    "stake_currency": "USDT",
    "runmode": RunMode.DRY_RUN,
    "timeframe": "5m",
    "candle_type_def": CandleType.FUTURES,
    "exchange": {"name": "binance"},
    "exit_pricing": {"price_side": "other"},
  }
  if config_extra:
    strategy.config.update(config_extra)
  strategy.is_futures_mode = True
  strategy.position_adjustment_enable = True
  strategy.hold_support_enabled = False
  strategy.exit_profit_only = False
  strategy.dp = MagicMock()
  strategy.dp.ticker = MagicMock(return_value={})
  strategy.is_backtest_mode = lambda: False
  strategy.runner_enabled = True
  strategy.runner_max_slots = 3
  strategy.runner_tp_roe = 0.30
  strategy.runner_max_hours = 72.0
  return strategy


def make_trade(
  enter_tag="1",
  amount=10.0,
  stake=1000.0 / 3.0,
  open_rate=100.0,
  leverage=3.0,
  is_short=False,
  fee=0.001,
  funding_fees=0.0,
  pair="ETH/USDT:USDT",
):
  trade = Trade(
    pair=pair,
    exchange="binance",
    is_short=is_short,
    leverage=leverage,
    trading_mode=TradingMode.FUTURES,
    amount=amount,
    stake_amount=stake,
    open_rate=open_rate,
    open_date=NOW - timedelta(days=1),
    fee_open=fee,
    fee_close=fee,
    amount_precision=8,
    price_precision=8,
    precision_mode=2,
    precision_mode_price=2,
    contract_size=1.0,
    enter_tag=enter_tag,
    funding_fees=funding_fees,
    is_open=True,
  )
  Trade.session.add(trade)
  Trade.commit()
  add_order(trade, trade.entry_side, "initial", amount, amount, price=open_rate)
  trade.funding_fees = funding_fees
  trade.recalc_open_trade_value()
  Trade.commit()
  return trade


def add_order(trade, side, tag, amount, filled, status="closed", price=100.0):
  order = Order(
    order_id=str(len(trade.orders) + 1),
    ft_order_side=side,
    ft_pair=trade.pair,
    ft_is_open=status == "open",
    ft_amount=amount,
    ft_price=price,
    ft_order_tag=tag,
    status=status,
    side=side,
    order_type="limit",
    amount=amount,
    filled=filled,
    remaining=amount - filled,
    price=price,
    average=price,
    cost=filled * price,
    order_date=NOW - timedelta(minutes=10),
    order_filled_date=NOW - timedelta(minutes=9),
  )
  trade.orders.append(order)
  Trade.session.flush()
  trade.recalc_trade_from_orders()
  return order


def snapshot_custom(trade, keys=RUNNER_KEYS):
  return {key: trade.get_custom_data(key) for key in keys}


def expected_cost(trade):
  amount = float(trade.amount)
  fee_close = float(trade.fee_close or 0.0)
  open_trade_value = float(trade.open_trade_value)
  realized = float(trade.realized_profit or 0.0)
  funding = float(trade.funding_fees or 0.0)
  return (open_trade_value - funding - realized) / (amount * (1.0 - fee_close))
