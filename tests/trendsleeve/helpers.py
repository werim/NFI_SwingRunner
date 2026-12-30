from datetime import datetime
from datetime import timedelta
from datetime import timezone
from unittest.mock import MagicMock

import pandas as pd
from freqtrade.data.dataprovider import DataProvider
from freqtrade.enums import CandleType
from freqtrade.enums import RunMode
from freqtrade.enums import TradingMode
from freqtrade.persistence import Trade
from freqtrade.persistence.custom_data import CustomDataWrapper
from freqtrade.persistence.custom_data import _CustomData
from freqtrade.persistence.models import init_db

from NFI_TrendSleeve import NFI_TrendSleeve


NOW = datetime(2026, 10, 8, 12, tzinfo=timezone.utc)

SLEEVE_KEYS = (
  "ts_activated_at",
  "ts_highest_close",
  "ts_trail",
  "ts_partial_taken",
  "ts_last_progress_at",
)

SWINGRUNNER_KEYS = (
  "sr_runner",
  "sr_highest_close",
  "sr_trail",
  "sr_activated_at",
  "sr_last_progress_at",
  "sr_pending_tp1",
)


def enable_db():
  Trade.use_db = True
  CustomDataWrapper.use_db = True


def init_file_db(path):
  enable_db()
  init_db(f"sqlite:///{path}")


def reset_sessions():
  if getattr(Trade, "session", None) is not None:
    Trade.session.remove()
  if getattr(_CustomData, "session", None) is not None:
    _CustomData.session.remove()


def make_strategy():
  strategy = NFI_TrendSleeve.__new__(NFI_TrendSleeve)
  strategy.config = {
    "stake_currency": "USDT",
    "runmode": RunMode.DRY_RUN,
    "timeframe": "5m",
    "candle_type_def": CandleType.FUTURES,
    "exchange": {"name": "binance"},
    "exit_pricing": {"price_side": "other"},
  }
  strategy.is_futures_mode = True
  strategy.dp = DataProvider(strategy.config, None)
  strategy.dp.ticker = MagicMock(return_value={})
  return strategy


def make_trade(amount=1.0, stake=100.0, open_rate=100.0, leverage=1.0, funding_fees=0.0, enter_tag="ts_pullback"):
  trade = Trade(
    pair="ETH/USDT:USDT",
    exchange="binance",
    is_short=False,
    leverage=leverage,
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
    funding_fees=funding_fees,
    is_open=True,
  )
  Trade.session.add(trade)
  Trade.commit()
  return trade


def favorable_candle(**overrides):
  candle = {
    "ts_close_1d": 120.0,
    "ts_ema_1d": 100.0,
    "ts_ema_prev_1d": 99.0,
    "ts_atr_1d": 2.0,
    "ts_close_1w": 120.0,
    "ts_ema_1w": 100.0,
    "close": 120.0,
    "ema_slow": 110.0,
    "rsi": 45.0,
  }
  candle.update(overrides)
  return candle


def set_analyzed(strategy, trade, candle):
  frame = pd.DataFrame([candle, candle])
  strategy.dp._set_cached_df(trade.pair, strategy.timeframe, frame, strategy.config["candle_type_def"])


def snapshot_custom(trade, keys):
  return {key: trade.get_custom_data(key) for key in keys}


def ohlcv(dates, closes):
  return pd.DataFrame(
    {
      "date": dates,
      "open": closes,
      "high": [c + 1.0 for c in closes],
      "low": [c - 1.0 for c in closes],
      "close": closes,
      "volume": [1.0] * len(closes),
    }
  )
