from datetime import datetime
from datetime import timedelta
from datetime import timezone
from unittest.mock import MagicMock

import pandas as pd
from freqtrade.data.dataprovider import DataProvider
from freqtrade.enums import CandleType
from freqtrade.enums import RunMode
from freqtrade.enums import TradingMode
from freqtrade.persistence import init_db
from freqtrade.persistence import Order
from freqtrade.persistence import Trade

from NFI_SwingRunner import NFI_SwingRunner


NOW = datetime(2026, 10, 8, 12, tzinfo=timezone.utc)


def make_strategy():
  strategy = NFI_SwingRunner.__new__(NFI_SwingRunner)
  strategy.config = {
    "stake_currency": "USDT",
    "runmode": RunMode.DRY_RUN,
    "timeframe": "5m",
    "candle_type_def": CandleType.FUTURES,
    "exchange": {"name": "binance"},
    "exit_pricing": {"price_side": "other"},
  }
  strategy.is_futures_mode = True
  strategy.position_adjustment_enable = True
  strategy.dp = DataProvider(strategy.config, None)
  strategy.dp.ticker = MagicMock(return_value={})
  return strategy


def make_trade(enter_tag="1", amount=10.0, stake=1000.0 / 3.0, open_rate=100.0):
  init_db("sqlite://")
  trade = Trade(
    pair="ETH/USDT:USDT",
    exchange="binance",
    is_short=False,
    leverage=3.0,
    trading_mode=TradingMode.FUTURES,
    amount=amount,
    stake_amount=stake,
    open_rate=open_rate,
    open_date=NOW - timedelta(days=1),
    fee_open=0.001,
    fee_close=0.001,
    amount_precision=8,
    price_precision=8,
    precision_mode=2,
    precision_mode_price=2,
    contract_size=1.0,
    enter_tag=enter_tag,
    funding_fees=0.0,
  )
  Trade.session.add(trade)
  Trade.session.flush()
  add_order(trade, trade.entry_side, "initial", amount, amount, price=open_rate)
  trade.set_custom_data("system_version", "system_v4")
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


def favorable_candle(**overrides):
  candle = {
    "sr_close_1d": 120.0,
    "sr_ema_1d": 100.0,
    "sr_ema_prev_1d": 99.0,
    "sr_atr_1d": 2.0,
    "sr_swing_low_1d": 110.0,
    "sr_close_1w": 120.0,
    "sr_ema_1w": 100.0,
    "sr_close_3d": 120.0,
    "sr_ema_3d": 100.0,
  }
  candle.update(overrides)
  return candle


def set_analyzed(strategy, trade, candle):
  frame = pd.DataFrame([candle, candle])
  strategy.dp._set_cached_df(trade.pair, strategy.timeframe, frame, strategy.config["candle_type_def"])


def teardown_trade():
  Trade.session.rollback()
  Trade.session.remove()
