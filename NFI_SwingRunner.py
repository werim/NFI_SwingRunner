"""Swing/Runner subclass of NostalgiaForInfinityX8.

Keeps X8 entries, 5m core, and loss-side exits. On allowlisted long profit exits
in a favorable higher-timeframe regime, takes a partial profit and lets the
remainder run under HTF-close exits.
"""

from datetime import datetime
from datetime import timedelta
from typing import Optional

import numpy as np
import pandas as pd
import talib.abstract as ta
from freqtrade.persistence import Trade
from freqtrade.strategy import merge_informative_pair
from pandas import DataFrame

from NostalgiaForInfinityX8 import NostalgiaForInfinityX8


class NFI_SwingRunner(NostalgiaForInfinityX8):
  # ---------------------------------------------------------------------------
  # Parameters (keep this block as the single tuning surface)
  # ---------------------------------------------------------------------------
  sr_enable = True
  sr_partial_ratio = 0.55
  sr_entry_tags = frozenset(
    (
      "1",
      "2",
      "3",
      "4",
      "5",
      "6",
      "7",
      "8",
      "9",
      "10",
      "11",
      "12",
      "13",
      "101",
      "102",
      "103",
      "104",
      "105",
      "106",
      "107",
      "108",
      "109",
      "110",
    )
  )
  sr_tp1_tag = "sr_tp1"
  sr_ema_1d = 50
  sr_ema_1w = 20
  sr_ema_3d = 20
  sr_atr_1d = 14
  sr_chandelier_k = 3.0
  sr_swing_lookback_1d = 5
  sr_time_stop_days = 10
  sr_regime_require_3d = False
  sr_htf_timeframes = ("3d", "1w")

  sr_pending_key = "sr_pending_tp1"
  sr_runner_key = "sr_runner"
  sr_activated_key = "sr_activated_at"
  sr_highest_key = "sr_highest_close"
  sr_trail_key = "sr_trail"
  sr_progress_key = "sr_last_progress_at"

  _sr_loss_tokens = ("stoploss", "doom", "abandon", "bad_trade", "_u_e")

  def informative_pairs(self):
    pairs = list(super().informative_pairs())
    if self.dp:
      whitelist = self.dp.current_whitelist()
      pairs.extend((pair, tf) for pair in whitelist for tf in self.sr_htf_timeframes)
    # Preserve order while dropping duplicates.
    return list(dict.fromkeys(pairs))

  def populate_indicators(self, df: DataFrame, metadata: dict) -> DataFrame:
    df = super().populate_indicators(df, metadata)
    if not self.sr_enable or self.dp is None:
      return df
    df = self._sr_merge_daily_features(df, metadata)
    for timeframe in self.sr_htf_timeframes:
      df = self._sr_merge_htf(df, metadata, timeframe)
    return df.ffill()

  def custom_exit(
    self, pair: str, trade: "Trade", current_time: "datetime", current_rate: float, current_profit: float, **kwargs
  ):
    x8_reason = super().custom_exit(pair, trade, current_time, current_rate, current_profit, **kwargs)
    if not self.sr_enable or trade.is_short:
      return x8_reason

    if self._sr_is_loss_exit(x8_reason, current_profit):
      if trade.get_custom_data(key=self.sr_pending_key):
        trade.set_custom_data(key=self.sr_pending_key, value=False)
      return x8_reason

    candle = self._sr_last_candle(pair)
    in_runner = self._sr_in_runner(trade)

    if in_runner:
      self._sr_update_runner_state(trade, candle, current_time)
      runner_reason = self._sr_runner_exit_reason(trade, candle, current_time)
      if runner_reason is not None:
        return runner_reason
      # Remainder stays open: suppress later X8 profit exits.
      return None

    if not self._sr_is_profit_exit(x8_reason, current_profit):
      return x8_reason
    if not self._sr_tag_allowed(trade):
      return x8_reason
    if not self.position_adjustment_enable:
      return x8_reason
    if not self._sr_regime_favorable(candle):
      return x8_reason
    if not self._sr_partial_feasible(trade, current_rate, None):
      return x8_reason

    trade.set_custom_data(key=self.sr_pending_key, value=True)
    return None

  def adjust_trade_position(
    self,
    trade: Trade,
    current_time: datetime,
    current_rate: float,
    current_profit: float,
    min_stake: Optional[float],
    max_stake: float,
    current_entry_rate: float,
    current_exit_rate: float,
    current_entry_profit: float,
    current_exit_profit: float,
    **kwargs,
  ):
    if self.sr_enable and not trade.is_short and self.position_adjustment_enable:
      if trade.has_open_orders:
        return None
      tp1 = self._sr_tp1_adjustment(trade, current_time, current_rate, min_stake)
      if tp1 is not None:
        return tp1

    result = super().adjust_trade_position(
      trade,
      current_time,
      current_rate,
      current_profit,
      min_stake,
      max_stake,
      current_entry_rate,
      current_exit_rate,
      current_entry_profit,
      current_exit_profit,
      **kwargs,
    )
    if self.sr_enable and self._sr_in_runner(trade) and self._sr_is_addon_buy(result):
      return None
    return result

  # ---------------------------------------------------------------------------
  # HTF merge
  # ---------------------------------------------------------------------------
  def _sr_merge_daily_features(self, df: DataFrame, metadata: dict) -> DataFrame:
    informative = self.dp.get_pair_dataframe(pair=metadata["pair"], timeframe="1d")
    if informative is None or informative.empty:
      return df
    feat = informative[["date", "high", "low", "close"]].copy()
    close = feat["close"].to_numpy(dtype=np.float64)
    high = feat["high"].to_numpy(dtype=np.float64)
    low = feat["low"].to_numpy(dtype=np.float64)
    ema = ta.EMA(close, timeperiod=self.sr_ema_1d)
    feat["sr_close"] = close
    feat["sr_ema"] = ema
    feat["sr_ema_prev"] = pd.Series(ema).shift(1).to_numpy()
    feat["sr_atr"] = ta.ATR(high, low, close, timeperiod=self.sr_atr_1d)
    feat["sr_swing_low"] = pd.Series(low).rolling(self.sr_swing_lookback_1d, min_periods=1).min().to_numpy()
    feat = feat.drop(columns=["high", "low", "close"])
    return merge_informative_pair(df, feat, self.timeframe, "1d", ffill=False)

  def _sr_merge_htf(self, df: DataFrame, metadata: dict, timeframe: str) -> DataFrame:
    informative = self.dp.get_pair_dataframe(pair=metadata["pair"], timeframe=timeframe)
    if informative is None or informative.empty:
      return df
    feat = informative[["date", "close"]].copy()
    period = self.sr_ema_1w if timeframe == "1w" else self.sr_ema_3d
    feat["sr_close"] = feat["close"]
    feat["sr_ema"] = ta.EMA(feat["close"].to_numpy(dtype=np.float64), timeperiod=period)
    feat = feat.drop(columns=["close"])
    return merge_informative_pair(df, feat, self.timeframe, timeframe, ffill=False)

  # ---------------------------------------------------------------------------
  # Regime / tags / exits
  # ---------------------------------------------------------------------------
  def _sr_last_candle(self, pair: str):
    if self.dp is None:
      return None
    df, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
    if df is None or len(df) < 1:
      return None
    return df.iloc[-1]

  def _sr_finite(self, candle, column: str) -> Optional[float]:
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

  def _sr_regime_favorable(self, candle) -> bool:
    close_1d = self._sr_finite(candle, "sr_close_1d")
    ema_1d = self._sr_finite(candle, "sr_ema_1d")
    ema_prev = self._sr_finite(candle, "sr_ema_prev_1d")
    close_1w = self._sr_finite(candle, "sr_close_1w")
    ema_1w = self._sr_finite(candle, "sr_ema_1w")
    if None in (close_1d, ema_1d, ema_prev, close_1w, ema_1w):
      return False
    favorable = close_1d > ema_1d and ema_1d > ema_prev and close_1w > ema_1w
    if not favorable:
      return False
    if self.sr_regime_require_3d:
      close_3d = self._sr_finite(candle, "sr_close_3d")
      ema_3d = self._sr_finite(candle, "sr_ema_3d")
      if close_3d is None or ema_3d is None or close_3d <= ema_3d:
        return False
    return True

  def _sr_tag_allowed(self, trade) -> bool:
    enter_tag = getattr(trade, "enter_tag", None) or ""
    tags = [tag for tag in str(enter_tag).split() if tag]
    if not tags:
      return False
    mode_tags = [tag for tag in tags if tag.isdigit()]
    if not mode_tags:
      return False
    return all(tag in self.sr_entry_tags for tag in mode_tags)

  def _sr_is_loss_exit(self, reason, current_profit: float) -> bool:
    if reason is None:
      return False
    text = str(reason)
    if any(token in text for token in self._sr_loss_tokens):
      return True
    return current_profit <= 0.0

  def _sr_is_profit_exit(self, reason, current_profit: float) -> bool:
    return reason is not None and current_profit > 0.0 and not self._sr_is_loss_exit(reason, current_profit)

  def _sr_in_runner(self, trade) -> bool:
    if trade.get_custom_data(key=self.sr_runner_key):
      return True
    return self._sr_tp1_filled_amount(trade) > 0.0

  def _sr_tp1_orders(self, trade):
    orders = []
    for order in trade.orders:
      tag = (order.ft_order_tag or "").partition(" ")[0]
      if tag == self.sr_tp1_tag:
        orders.append(order)
    return orders

  def _sr_tp1_filled_amount(self, trade) -> float:
    filled = 0.0
    for order in self._sr_tp1_orders(trade):
      filled += float(order.safe_filled or 0.0)
    return filled

  def _sr_partial_feasible(self, trade, current_rate: float, min_stake: Optional[float]) -> bool:
    ratio = min(max(self.sr_partial_ratio, 0.01), 0.99)
    stake = float(trade.stake_amount or 0.0)
    exit_stake = stake * ratio
    remain_stake = stake - exit_stake
    floor = self.correct_min_stake(min_stake, getattr(trade, "leverage", None))
    if floor is None:
      floor = 0.0
    if exit_stake <= floor or remain_stake <= floor:
      return False
    if current_rate <= 0.0:
      return False
    return True

  def _sr_tp1_adjustment(self, trade, current_time: datetime, current_rate: float, min_stake: Optional[float]):
    pending = bool(trade.get_custom_data(key=self.sr_pending_key))
    retry_stake = self._sr_tp1_retry_stake(trade, current_rate, min_stake)
    if retry_stake is not None:
      self._sr_mark_runner(trade, current_time, current_rate)
      return (-retry_stake, self.sr_tp1_tag)
    if not pending:
      return None
    if not self._sr_partial_feasible(trade, current_rate, min_stake):
      trade.set_custom_data(key=self.sr_pending_key, value=False)
      return None
    ratio = min(max(self.sr_partial_ratio, 0.01), 0.99)
    stake = float(trade.stake_amount) * ratio
    self._sr_mark_runner(trade, current_time, current_rate)
    trade.set_custom_data(key=self.sr_pending_key, value=False)
    return (-stake, self.sr_tp1_tag)

  def _sr_tp1_retry_stake(self, trade, current_rate: float, min_stake: Optional[float]) -> Optional[float]:
    orders = self._sr_tp1_orders(trade)
    if not orders:
      return None
    last = orders[-1]
    remaining = float(getattr(last, "safe_remaining", 0.0) or 0.0)
    filled = float(getattr(last, "safe_filled", 0.0) or 0.0)
    status = getattr(last, "status", "")
    if remaining <= 0.0 or filled <= 0.0 or status == "open" or last.ft_is_open:
      return None
    remain_amount = max(float(trade.amount) - remaining, 0.0)
    leverage = float(trade.leverage or 1.0)
    exit_stake = remaining * current_rate / leverage
    remain_stake = remain_amount * current_rate / leverage
    floor = self.correct_min_stake(min_stake, leverage) or 0.0
    if exit_stake <= floor or (remain_stake > 0.0 and remain_stake <= floor):
      return None
    return exit_stake

  def _sr_mark_runner(self, trade, current_time: datetime, current_rate: float) -> None:
    trade.set_custom_data(key=self.sr_runner_key, value=True)
    stamp = current_time.replace(tzinfo=None).isoformat()
    if not trade.get_custom_data(key=self.sr_activated_key):
      trade.set_custom_data(key=self.sr_activated_key, value=stamp)
      trade.set_custom_data(key=self.sr_progress_key, value=stamp)
    highest = trade.get_custom_data(key=self.sr_highest_key)
    if highest is None:
      trade.set_custom_data(key=self.sr_highest_key, value=float(current_rate))

  def _sr_is_addon_buy(self, result) -> bool:
    if result is None:
      return False
    stake = result[0] if isinstance(result, tuple) else result
    try:
      return float(stake) > 0.0
    except (TypeError, ValueError):
      return False

  def _sr_update_runner_state(self, trade, candle, current_time: datetime) -> None:
    close_1d = self._sr_finite(candle, "sr_close_1d")
    if close_1d is None:
      return
    highest = trade.get_custom_data(key=self.sr_highest_key)
    highest = float(highest) if highest is not None else close_1d
    if close_1d > highest:
      highest = close_1d
      trade.set_custom_data(key=self.sr_progress_key, value=current_time.replace(tzinfo=None).isoformat())
    trade.set_custom_data(key=self.sr_highest_key, value=highest)

    atr = self._sr_finite(candle, "sr_atr_1d") or 0.0
    swing = self._sr_finite(candle, "sr_swing_low_1d")
    chandelier = highest - self.sr_chandelier_k * atr
    candidate = chandelier if swing is None else max(chandelier, swing)
    previous = trade.get_custom_data(key=self.sr_trail_key)
    trail = candidate if previous is None else max(float(previous), candidate)
    trade.set_custom_data(key=self.sr_trail_key, value=trail)

    if not trade.get_custom_data(key=self.sr_activated_key):
      trade.set_custom_data(key=self.sr_activated_key, value=current_time.replace(tzinfo=None).isoformat())
    if not trade.get_custom_data(key=self.sr_progress_key):
      trade.set_custom_data(key=self.sr_progress_key, value=current_time.replace(tzinfo=None).isoformat())

  def _sr_runner_exit_reason(self, trade, candle, current_time: datetime) -> Optional[str]:
    close_1d = self._sr_finite(candle, "sr_close_1d")
    ema_1d = self._sr_finite(candle, "sr_ema_1d")
    if close_1d is None:
      return None

    floor_rate = self._sr_floor_rate(trade)
    if close_1d <= floor_rate:
      return "sr_floor"

    trail = trade.get_custom_data(key=self.sr_trail_key)
    if trail is not None and close_1d < float(trail):
      return "sr_trail"

    if ema_1d is not None and close_1d < ema_1d:
      return "sr_regime"

    progress_raw = trade.get_custom_data(key=self.sr_progress_key) or trade.get_custom_data(key=self.sr_activated_key)
    if progress_raw:
      try:
        progress_at = datetime.fromisoformat(str(progress_raw))
      except ValueError:
        progress_at = None
      if progress_at is not None:
        now = current_time.replace(tzinfo=None)
        if now - progress_at.replace(tzinfo=None) >= timedelta(days=self.sr_time_stop_days):
          return "sr_time"
    return None

  def _sr_floor_rate(self, trade) -> float:
    open_rate = float(trade.open_rate or 0.0)
    fee_open = float(trade.fee_open or 0.0)
    fee_close = float(trade.fee_close or 0.0)
    # Long breakeven after entry/exit fees. Funding is applied on the trade PnL;
    # a negative funding_fees total raises the floor so the remainder does not
    # give back the runner's locked profit to financing costs.
    floor = open_rate * (1.0 + fee_open) / max(1.0 - fee_close, 1e-12)
    funding = getattr(trade, "funding_fees", None)
    leverage = float(trade.leverage or 1.0)
    amount = float(trade.amount or 0.0)
    if funding is not None and funding < 0.0 and amount > 0.0:
      floor += (-float(funding) * leverage) / amount
    return floor
