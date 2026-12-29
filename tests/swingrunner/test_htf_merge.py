from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pandas as pd
from freqtrade.strategy import merge_informative_pair

from NFI_SwingRunner import NFI_SwingRunner


def _ohlcv(dates, closes):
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


def test_htf_merge_does_not_use_unclosed_daily_candle():
  start = datetime(2026, 10, 1, tzinfo=timezone.utc)
  daily_dates = [start + timedelta(days=i) for i in range(3)]
  daily = _ohlcv(daily_dates, [100.0, 110.0, 999.0])
  daily["sr_close"] = daily["close"]

  base_dates = [start + timedelta(days=1, minutes=5 * i) for i in range(0, 288)]
  # 5m candles covering 2026-10-02, while the 10-02 daily candle is still open
  # until 2026-10-03 00:00. The unclosed 999 close must not appear.
  base = pd.DataFrame({"date": base_dates, "close": [110.0] * len(base_dates)})

  merged = merge_informative_pair(base, daily[["date", "sr_close"]], "5m", "1d", ffill=True)
  midday = merged.loc[merged["date"] == datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)].iloc[0]
  # Freqtrade exposes a daily candle on the last 5m bar of that day (23:55), not earlier.
  assert midday["sr_close_1d"] == 100.0
  before_close = merged.loc[merged["date"] < datetime(2026, 10, 2, 23, 55, tzinfo=timezone.utc)]
  visible_before_close = set(before_close["sr_close_1d"].dropna().tolist())
  assert 110.0 not in visible_before_close
  assert 999.0 not in set(merged["sr_close_1d"].dropna().tolist())

  last_bar = merged.loc[merged["date"] == datetime(2026, 10, 2, 23, 55, tzinfo=timezone.utc)].iloc[0]
  assert last_bar["sr_close_1d"] == 110.0


def test_weekly_merge_waits_for_week_close():
  # Binance 1w candles open Monday 00:00 UTC.
  week_open = datetime(2026, 10, 5, tzinfo=timezone.utc)  # Monday
  weekly = _ohlcv([week_open, week_open + timedelta(days=7)], [100.0, 888.0])
  weekly["sr_close"] = weekly["close"]
  during_week = pd.DataFrame({"date": [datetime(2026, 10, 8, 12, 0, tzinfo=timezone.utc)], "close": [101.0]})
  merged = merge_informative_pair(during_week, weekly[["date", "sr_close"]], "5m", "1w", ffill=True)
  # The week that opened on 10-05 is still open on 10-08, so its close is unavailable.
  assert pd.isna(merged.iloc[0]["sr_close_1w"]) or merged.iloc[0]["sr_close_1w"] != 100.0
  # Freqtrade exposes the weekly candle on the last 5m bar of the week (Sunday 23:55).
  last_bar = pd.DataFrame({"date": [datetime(2026, 10, 11, 23, 55, tzinfo=timezone.utc)], "close": [102.0]})
  merged_after = merge_informative_pair(last_bar, weekly[["date", "sr_close"]], "5m", "1w", ffill=True)
  assert merged_after.iloc[0]["sr_close_1w"] == 100.0
  assert merged_after.iloc[0]["sr_close_1w"] != 888.0


def test_strategy_merge_helpers_use_merge_informative_pair(mocker):
  strategy = NFI_SwingRunner.__new__(NFI_SwingRunner)
  strategy.timeframe = "5m"
  strategy.sr_ema_1d = 50
  strategy.sr_atr_1d = 14
  strategy.sr_swing_lookback_1d = 5
  strategy.sr_ema_1w = 20
  strategy.sr_ema_3d = 20
  start = datetime(2026, 1, 1, tzinfo=timezone.utc)
  informative = _ohlcv([start + timedelta(days=i) for i in range(60)], [100.0 + i for i in range(60)])
  strategy.dp = mocker.Mock()
  strategy.dp.get_pair_dataframe.return_value = informative
  base = pd.DataFrame({"date": [start + timedelta(days=59, hours=1)], "close": [160.0]})
  spy = mocker.spy(__import__("NFI_SwingRunner"), "merge_informative_pair")
  strategy._sr_merge_daily_features(base.copy(), {"pair": "ETH/USDT:USDT"})
  strategy._sr_merge_htf(base.copy(), {"pair": "ETH/USDT:USDT"}, "1w")
  assert spy.call_count == 2
