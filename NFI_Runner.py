"""Long-only profit runner subclass of NostalgiaForInfinityX8.

X8 entries, grind/DCA, and loss-side exits stay in the parent. When X8 would
close a long in profit, the subclass can keep the trade open as a runner and
manage it with a whole-trade cost stop, a ROE take-profit, and a time limit.
Shorts are identical to X8. NostalgiaForInfinityX8.py is not modified.
"""

from datetime import datetime
from datetime import timedelta
from datetime import timezone
from typing import Optional

from freqtrade.persistence import Trade

from NostalgiaForInfinityX8 import NostalgiaForInfinityX8


class NFI_Runner(NostalgiaForInfinityX8):
  # ---------------------------------------------------------------------------
  # Parameters (overridable from config["runner_parameters"])
  # ---------------------------------------------------------------------------
  runner_enabled = True
  runner_max_slots = 3
  runner_tp_roe = 0.30
  runner_max_hours = 72.0

  runner_flag_key = "runner"
  runner_start_key = "runner_start"
  runner_cost_key = "runner_cost_price"

  _runner_skip_tokens = ("grind", "derisk", "buyback")
  _runner_loss_tokens = ("stoploss", "doom", "abandon", "bad_trade", "_u_e")

  def bot_start(self, **kwargs) -> None:
    parent = getattr(super(), "bot_start", None)
    if callable(parent):
      parent(**kwargs)
    self._runner_load_parameters()

  def custom_exit(
    self, pair: str, trade: "Trade", current_time: "datetime", current_rate: float, current_profit: float, **kwargs
  ):
    self._runner_load_parameters()
    x8_reason = super().custom_exit(pair, trade, current_time, current_rate, current_profit, **kwargs)
    if not self.runner_enabled or trade.is_short:
      return x8_reason

    if self._runner_is_active(trade):
      return self._runner_manage_exit(trade, current_time, current_rate, current_profit, x8_reason)

    if not self._runner_should_convert(trade, current_rate, current_profit, x8_reason):
      return x8_reason
    if self._runner_open_count(exclude_trade=trade) >= int(self.runner_max_slots):
      return x8_reason

    self._runner_mark(trade, current_time, current_rate)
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
    self._runner_load_parameters()
    if self.runner_enabled and not trade.is_short and self._runner_is_active(trade):
      return None
    return super().adjust_trade_position(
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

  # confirm_trade_exit is inherited. X8 only cancels stop_loss / trailing_stop_loss
  # (and hold-trades / exit_profit_only). runner_* reasons from custom_exit pass.

  # ---------------------------------------------------------------------------
  # Parameters / state
  # ---------------------------------------------------------------------------
  def _runner_load_parameters(self) -> None:
    if getattr(self, "_runner_params_loaded", False):
      return
    self._runner_params_loaded = True
    config = getattr(self, "config", None)
    if not isinstance(config, dict):
      return
    params = config.get("runner_parameters")
    if not isinstance(params, dict):
      return
    if "enabled" in params:
      self.runner_enabled = bool(params["enabled"])
    if "max_slots" in params:
      self.runner_max_slots = int(params["max_slots"])
    if "tp_roe" in params:
      self.runner_tp_roe = float(params["tp_roe"])
    if "max_hours" in params:
      self.runner_max_hours = float(params["max_hours"])

  def _runner_is_active(self, trade) -> bool:
    return bool(trade.get_custom_data(key=self.runner_flag_key))

  def _runner_mark(self, trade, current_time: datetime, current_rate: float) -> None:
    trade.set_custom_data(key=self.runner_flag_key, value=True)
    trade.set_custom_data(key=self.runner_start_key, value=self._runner_utc_stamp(current_time))
    cost = self.runner_cost_price(trade)
    if cost is not None:
      trade.set_custom_data(key=self.runner_cost_key, value=float(cost))

  def _runner_utc_stamp(self, current_time: datetime) -> str:
    if current_time.tzinfo is None:
      stamped = current_time.replace(tzinfo=timezone.utc)
    else:
      stamped = current_time.astimezone(timezone.utc)
    return stamped.isoformat()

  def _runner_parse_stamp(self, raw) -> Optional[datetime]:
    if raw is None:
      return None
    try:
      parsed = datetime.fromisoformat(str(raw))
    except ValueError:
      return None
    if parsed.tzinfo is None:
      return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)

  def _runner_open_count(self, exclude_trade=None) -> int:
    try:
      trades = Trade.get_open_trades()
    except Exception:
      return 0
    count = 0
    exclude_id = getattr(exclude_trade, "id", None)
    for other in trades:
      if exclude_id is not None and getattr(other, "id", None) == exclude_id:
        continue
      if other.get_custom_data(key=self.runner_flag_key):
        count += 1
    return count

  # ---------------------------------------------------------------------------
  # Conversion / exits
  # ---------------------------------------------------------------------------
  def _runner_should_convert(self, trade, current_rate: float, current_profit: float, x8_reason) -> bool:
    if x8_reason is None:
      return False
    if self._runner_is_grind_or_derisk(x8_reason) or self._runner_is_loss_exit(x8_reason):
      return False
    total_profit = self._runner_total_profit(trade, current_rate)
    if total_profit is None:
      return current_profit > 0.0
    return total_profit > 0.0

  def _runner_is_grind_or_derisk(self, reason) -> bool:
    text = str(reason).lower()
    return any(token in text for token in self._runner_skip_tokens)

  def _runner_is_loss_exit(self, reason) -> bool:
    text = str(reason).lower()
    return any(token in text for token in self._runner_loss_tokens)

  def _runner_total_profit(self, trade, current_rate: float) -> Optional[float]:
    try:
      return float(trade.calculate_profit(current_rate).total_profit)
    except Exception:
      return None

  def _runner_manage_exit(self, trade, current_time: datetime, current_rate: float, current_profit: float, x8_reason):
    cost = self.runner_cost_price(trade)
    if cost is not None:
      trade.set_custom_data(key=self.runner_cost_key, value=float(cost))
      if current_rate <= cost:
        return "runner_cost_stop"

    roe = current_profit
    try:
      roe = float(trade.calc_profit_ratio(current_rate))
    except Exception:
      pass
    if roe >= float(self.runner_tp_roe):
      return "runner_tp"

    started = self._runner_parse_stamp(trade.get_custom_data(key=self.runner_start_key))
    if started is not None:
      now = current_time if current_time.tzinfo is not None else current_time.replace(tzinfo=timezone.utc)
      if now.astimezone(timezone.utc) - started >= timedelta(hours=float(self.runner_max_hours)):
        return "runner_timeout"

    if x8_reason is not None and self._runner_should_convert(trade, current_rate, current_profit, x8_reason):
      # Already a runner: keep holding through later X8 profit exits.
      return None
    return x8_reason

  def runner_cost_price(self, trade) -> Optional[float]:
    """Break-even exit price where whole-trade net P&L is 0.

    Long futures, Freqtrade Trade fields:

      open_trade_value = amount * open_rate * (1 + fee_open)
      close_trade_value(P) = amount * P * (1 - fee_close) + funding_fees
      total_profit(P) = close_trade_value(P) - open_trade_value + realized_profit

    Set total_profit(P) = 0 and solve for P:

      P = (open_trade_value - funding_fees - realized_profit)
          / (amount * (1 - fee_close))

    `open_rate` / `amount` already reflect DCA and rebuy fills after
    `recalc_trade_from_orders`. `realized_profit` carries partial grind exits.
    Fees are the trade's `fee_open` and `fee_close`. Funding is included because
    Freqtrade `calculate_profit` includes `trade.funding_fees` in close value.
    """
    amount = float(getattr(trade, "amount", 0.0) or 0.0)
    open_rate = float(getattr(trade, "open_rate", 0.0) or 0.0)
    if amount <= 0.0 or open_rate <= 0.0:
      return None
    fee_open = float(getattr(trade, "fee_open", 0.0) or 0.0)
    fee_close = float(getattr(trade, "fee_close", 0.0) or 0.0)
    realized = float(getattr(trade, "realized_profit", 0.0) or 0.0)
    funding = float(getattr(trade, "funding_fees", 0.0) or 0.0)
    denom = amount * (1.0 - fee_close)
    if denom <= 0.0:
      return None
    open_trade_value = getattr(trade, "open_trade_value", None)
    if open_trade_value is None or float(open_trade_value) == 0.0:
      open_trade_value = amount * open_rate * (1.0 + fee_open)
    else:
      open_trade_value = float(open_trade_value)
    return (open_trade_value - funding - realized) / denom
