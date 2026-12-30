"""Standalone HTF trend sleeve. Independent of NostalgiaForInfinityX8.

Long-only, no DCA. 5m execution with 1d/1w regime from merge_informative_pair.
Does not override confirm_trade_exit.
"""

from datetime import datetime
from datetime import timedelta
from typing import Optional

import numpy as np
import pandas as pd
import talib.abstract as ta
from freqtrade.persistence import Trade
from freqtrade.strategy import IStrategy
from freqtrade.strategy import merge_informative_pair
from freqtrade.strategy import stoploss_from_absolute
from pandas import DataFrame


class NFI_TrendSleeve(IStrategy):
  INTERFACE_VERSION = 3

  def version(self) -> str:
    return "v0.1.0"

  # Native stoploss is a wide safety net. The hard initial stop is a price
  # distance in custom_stoploss so leverage does not silently tighten it.
  stoploss = -0.99
  use_custom_stoploss = True
  trailing_stop = False
  stoploss_on_exchange = False

  timeframe = "5m"
  process_only_new_candles = True
  use_exit_signal = True
  exit_profit_only = False
  ignore_roi_if_entry_signal = True
  startup_candle_count: int = 800

  can_short = False
  position_adjustment_enable = False

  # ROI disabled: exits come from custom_stoploss / custom_exit.
  minimal_roi = {"0": 100}

  # ---------------------------------------------------------------------------
  # Parameters (single tuning surface)
  # ---------------------------------------------------------------------------
  ts_leverage = 1.0
  ts_ema_1d = 50
  ts_ema_1w = 20
  ts_atr_1d = 14
  ts_chandelier_k = 3.0
  ts_hard_stop = 0.08
  ts_time_stop_days = 21
  ts_max_hold_days = 90
  ts_entry_mode = "pullback"  # "pullback" or "breakout"
  ts_ema_fast_5m = 20
  ts_ema_slow_5m = 50
  ts_rsi_period = 14
  ts_rsi_pullback = 40.0
  ts_breakout_lookback = 48
  ts_htf_timeframes = ("1d", "1w")

  ts_activated_key = "ts_activated_at"
  ts_highest_key = "ts_highest_close"
  ts_trail_key = "ts_trail"
  ts_partial_key = "ts_partial_taken"
  ts_progress_key = "ts_last_progress_at"

  def bot_start(self, **kwargs) -> None:
    override = None
    if isinstance(self.config, dict):
      override = self.config.get("trend_sleeve_leverage")
    if override is not None:
      self.ts_leverage = float(override)

  def leverage(
    self,
    pair: str,
    current_time: datetime,
    current_rate: float,
    proposed_leverage: float,
    max_leverage: float,
    entry_tag: Optional[str],
    side: str,
    **kwargs,
  ) -> float:
    requested = float(self.ts_leverage or 1.0)
    cap = float(max_leverage or requested)
    return max(1.0, min(requested, cap))

  def informative_pairs(self):
    pairs = []
    if self.dp:
      whitelist = self.dp.current_whitelist()
      pairs.extend((pair, tf) for pair in whitelist for tf in self.ts_htf_timeframes)
    return pairs

  def populate_indicators(self, df: DataFrame, metadata: dict) -> DataFrame:
    close = df["close"].to_numpy(dtype=np.float64)
    high = df["high"].to_numpy(dtype=np.float64)
    df["ema_fast"] = ta.EMA(close, timeperiod=self.ts_ema_fast_5m)
    df["ema_slow"] = ta.EMA(close, timeperiod=self.ts_ema_slow_5m)
    df["rsi"] = ta.RSI(close, timeperiod=self.ts_rsi_period)
    lookback = self.ts_breakout_lookback
    df["breakout_high"] = df["high"].rolling(lookback, min_periods=lookback).max().shift(1)
    df["volume_ok"] = df["volume"] > 0
    if self.dp is None:
      return df
    df = self._ts_merge_daily_features(df, metadata)
    df = self._ts_merge_weekly_features(df, metadata)
    return df

  def populate_entry_trend(self, df: DataFrame, metadata: dict) -> DataFrame:
    df["enter_long"] = 0
    df["enter_tag"] = ""
    regime = self._ts_regime_mask(df)
    if self.ts_entry_mode == "breakout":
      signal = regime & self._ts_breakout_mask(df)
      tag = "ts_breakout"
    else:
      signal = regime & self._ts_pullback_mask(df)
      tag = "ts_pullback"
    df.loc[signal, "enter_long"] = 1
    df.loc[signal, "enter_tag"] = tag
    return df

  def populate_exit_trend(self, df: DataFrame, metadata: dict) -> DataFrame:
    df["exit_long"] = 0
    return df

  def order_filled(self, pair: str, trade: Trade, order, current_time: datetime, **kwargs) -> None:
    if getattr(order, "ft_order_side", None) == trade.entry_side:
      self._ts_ensure_state(trade, current_time, self._ts_last_candle(pair))

  def custom_stoploss(
    self,
    pair: str,
    trade: Trade,
    current_time: datetime,
    current_rate: float,
    current_profit: float,
    after_fill: bool,
    **kwargs,
  ) -> Optional[float]:
    if trade.is_short:
      return None
    candle = self._ts_last_candle(pair)
    self._ts_ensure_state(trade, current_time, candle)
    self._ts_update_runner_state(trade, candle, current_time)
    stop_price = self._ts_stop_price(trade)
    if stop_price is None or current_rate <= 0.0:
      return None
    leverage = float(trade.leverage or 1.0)
    return stoploss_from_absolute(stop_price, current_rate, is_short=False, leverage=leverage)

  def custom_exit(
    self, pair: str, trade: Trade, current_time: datetime, current_rate: float, current_profit: float, **kwargs
  ):
    if trade.is_short:
      return None
    candle = self._ts_last_candle(pair)
    self._ts_ensure_state(trade, current_time, candle)
    self._ts_update_runner_state(trade, candle, current_time)
    return self._ts_exit_reason(trade, candle, current_time)

  # ---------------------------------------------------------------------------
  # HTF merge (closed candles only; merge_informative_pair shifts dates)
  # ---------------------------------------------------------------------------
  def _ts_merge_daily_features(self, df: DataFrame, metadata: dict) -> DataFrame:
    informative = self.dp.get_pair_dataframe(pair=metadata["pair"], timeframe="1d")
    if informative is None or informative.empty:
      return df
    feat = informative[["date", "high", "low", "close"]].copy()
    close = feat["close"].to_numpy(dtype=np.float64)
    high = feat["high"].to_numpy(dtype=np.float64)
    low = feat["low"].to_numpy(dtype=np.float64)
    ema = ta.EMA(close, timeperiod=self.ts_ema_1d)
    feat["ts_close"] = close
    feat["ts_ema"] = ema
    feat["ts_ema_prev"] = pd.Series(ema).shift(1).to_numpy()
    feat["ts_atr"] = ta.ATR(high, low, close, timeperiod=self.ts_atr_1d)
    feat = feat.drop(columns=["high", "low", "close"])
    return merge_informative_pair(df, feat, self.timeframe, "1d", ffill=True)

  def _ts_merge_weekly_features(self, df: DataFrame, metadata: dict) -> DataFrame:
    informative = self.dp.get_pair_dataframe(pair=metadata["pair"], timeframe="1w")
    if informative is None or informative.empty:
      return df
    feat = informative[["date", "close"]].copy()
    feat["ts_close"] = feat["close"]
    feat["ts_ema"] = ta.EMA(feat["close"].to_numpy(dtype=np.float64), timeperiod=self.ts_ema_1w)
    feat = feat.drop(columns=["close"])
    return merge_informative_pair(df, feat, self.timeframe, "1w", ffill=True)

  # ---------------------------------------------------------------------------
  # Entry masks
  # ---------------------------------------------------------------------------
  def _ts_regime_mask(self, df: DataFrame):
    needed = ("ts_close_1d", "ts_ema_1d", "ts_ema_prev_1d", "ts_close_1w", "ts_ema_1w")
    if any(col not in df.columns for col in needed):
      return df["close"] < 0.0
    return (
      (df["ts_close_1d"] > df["ts_ema_1d"])
      & (df["ts_ema_1d"] > df["ts_ema_prev_1d"])
      & (df["ts_close_1w"] > df["ts_ema_1w"])
      & df["volume_ok"]
    )

  def _ts_pullback_mask(self, df: DataFrame):
    rsi_prev = df["rsi"].shift(1)
    recovered = (rsi_prev <= self.ts_rsi_pullback) & (df["rsi"] > self.ts_rsi_pullback)
    return (df["close"] > df["ema_slow"]) & recovered

  def _ts_breakout_mask(self, df: DataFrame):
    return df["close"] > df["breakout_high"]

  # ---------------------------------------------------------------------------
  # Runner state in trade.custom_data
  # ---------------------------------------------------------------------------
  def _ts_last_candle(self, pair: str):
    if self.dp is None:
      return None
    df, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
    if df is None or len(df) < 1:
      return None
    return df.iloc[-1]

  def _ts_finite(self, candle, column: str) -> Optional[float]:
    if candle is None or column not in candle.index:
      return None
    value = candle[column]
    try:
      value = float(value)
    except (TypeError, ValueError):
      return None
    if not np.isfinite(value):
      return None
    return value

  def _ts_stamp(self, current_time: datetime) -> str:
    return current_time.replace(tzinfo=None).isoformat()

  def _ts_ensure_state(self, trade: Trade, current_time: datetime, candle) -> None:
    if trade.get_custom_data(key=self.ts_activated_key) is None:
      trade.set_custom_data(key=self.ts_activated_key, value=self._ts_stamp(current_time))
    if trade.get_custom_data(key=self.ts_progress_key) is None:
      trade.set_custom_data(key=self.ts_progress_key, value=self._ts_stamp(current_time))
    if trade.get_custom_data(key=self.ts_partial_key) is None:
      trade.set_custom_data(key=self.ts_partial_key, value=False)
    if trade.get_custom_data(key=self.ts_highest_key) is None:
      close_1d = self._ts_finite(candle, "ts_close_1d")
      seed = close_1d if close_1d is not None else float(trade.open_rate or 0.0)
      trade.set_custom_data(key=self.ts_highest_key, value=float(seed))

  def _ts_update_runner_state(self, trade: Trade, candle, current_time: datetime) -> None:
    close_1d = self._ts_finite(candle, "ts_close_1d")
    if close_1d is None:
      return
    stored_high = trade.get_custom_data(key=self.ts_highest_key)
    highest = float(stored_high) if stored_high is not None else close_1d
    if close_1d > highest:
      highest = close_1d
      trade.set_custom_data(key=self.ts_progress_key, value=self._ts_stamp(current_time))
    trade.set_custom_data(key=self.ts_highest_key, value=highest)

    atr = self._ts_finite(candle, "ts_atr_1d") or 0.0
    candidate = highest - self.ts_chandelier_k * atr
    previous = trade.get_custom_data(key=self.ts_trail_key)
    trail = candidate if previous is None else max(float(previous), candidate)

    floor = self._ts_floor_rate(trade)
    if highest > floor:
      trail = max(trail, floor)
    trade.set_custom_data(key=self.ts_trail_key, value=trail)

  def _ts_floor_rate(self, trade: Trade) -> float:
    open_rate = float(trade.open_rate or 0.0)
    fee_open = float(trade.fee_open or 0.0)
    fee_close = float(trade.fee_close or 0.0)
    # Long breakeven after entry/exit fees. Negative funding_fees raise the
    # floor so financing costs are not given back after the trade has paid them.
    floor = open_rate * (1.0 + fee_open) / max(1.0 - fee_close, 1e-12)
    funding = getattr(trade, "funding_fees", None)
    leverage = float(trade.leverage or 1.0)
    amount = float(trade.amount or 0.0)
    if funding is not None and funding < 0.0 and amount > 0.0:
      floor += (-float(funding) * leverage) / amount
    return floor

  def _ts_stop_price(self, trade: Trade) -> Optional[float]:
    open_rate = float(trade.open_rate or 0.0)
    if open_rate <= 0.0:
      return None
    hard = open_rate * (1.0 - float(self.ts_hard_stop))
    trail = trade.get_custom_data(key=self.ts_trail_key)
    if trail is None:
      return hard
    return max(hard, float(trail))

  def _ts_exit_reason(self, trade: Trade, candle, current_time: datetime) -> Optional[str]:
    close_1d = self._ts_finite(candle, "ts_close_1d")
    ema_1d = self._ts_finite(candle, "ts_ema_1d")
    close_1w = self._ts_finite(candle, "ts_close_1w")
    ema_1w = self._ts_finite(candle, "ts_ema_1w")
    if close_1d is None:
      return None

    floor_rate = self._ts_floor_rate(trade)
    highest = trade.get_custom_data(key=self.ts_highest_key)
    if highest is not None and float(highest) > floor_rate and close_1d <= floor_rate:
      return "ts_floor"

    trail = trade.get_custom_data(key=self.ts_trail_key)
    if trail is not None and close_1d < float(trail):
      return "ts_trail"

    if ema_1d is not None and close_1d < ema_1d:
      return "ts_regime"
    if close_1w is not None and ema_1w is not None and close_1w < ema_1w:
      return "ts_regime"

    if self._ts_time_stop_hit(trade, current_time):
      return "ts_time"
    return None

  def _ts_time_stop_hit(self, trade: Trade, current_time: datetime) -> bool:
    now = current_time.replace(tzinfo=None)
    progress_raw = trade.get_custom_data(key=self.ts_progress_key) or trade.get_custom_data(key=self.ts_activated_key)
    activated_raw = trade.get_custom_data(key=self.ts_activated_key)
    if progress_raw:
      progress_at = self._ts_parse_stamp(progress_raw)
      if progress_at is not None and now - progress_at >= timedelta(days=self.ts_time_stop_days):
        return True
    if activated_raw:
      activated_at = self._ts_parse_stamp(activated_raw)
      if activated_at is not None and now - activated_at >= timedelta(days=self.ts_max_hold_days):
        return True
    return False

  def _ts_parse_stamp(self, raw) -> Optional[datetime]:
    try:
      parsed = datetime.fromisoformat(str(raw))
    except ValueError:
      return None
    return parsed.replace(tzinfo=None)
