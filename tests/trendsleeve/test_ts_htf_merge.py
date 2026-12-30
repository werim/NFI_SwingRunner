from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pandas as pd
from freqtrade.strategy import merge_informative_pair

from NFI_TrendSleeve import NFI_TrendSleeve
from tests.trendsleeve.helpers import ohlcv


def test_htf_merge_does_not_use_unclosed_daily_candle():
  start = datetime(2026, 10, 1, tzinfo=timezone.utc)
  daily_dates = [start + timedelta(days=i) for i in range(3)]
  daily = ohlcv(daily_dates, [100.0, 110.0, 999.0])
  daily["ts_close"] = daily["close"]

  base_dates = [start + timedelta(days=1, minutes=5 * i) for i in range(0, 288)]
  base = pd.DataFrame({"date": base_dates, "close": [110.0] * len(base_dates)})

  merged = merge_informative_pair(base, daily[["date", "ts_close"]], "5m", "1d", ffill=True)
  midday = merged.loc[merged["date"] == datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)].iloc[0]
  assert midday["ts_close_1d"] == 100.0
  before_close = merged.loc[merged["date"] < datetime(2026, 10, 2, 23, 55, tzinfo=timezone.utc)]
  visible_before_close = set(before_close["ts_close_1d"].dropna().tolist())
  assert 110.0 not in visible_before_close
  assert 999.0 not in set(merged["ts_close_1d"].dropna().tolist())

  last_bar = merged.loc[merged["date"] == datetime(2026, 10, 2, 23, 55, tzinfo=timezone.utc)].iloc[0]
  assert last_bar["ts_close_1d"] == 110.0


def test_weekly_merge_waits_for_week_close():
  week_open = datetime(2026, 10, 5, tzinfo=timezone.utc)
  weekly = ohlcv([week_open, week_open + timedelta(days=7)], [100.0, 888.0])
  weekly["ts_close"] = weekly["close"]
  during_week = pd.DataFrame({"date": [datetime(2026, 10, 8, 12, 0, tzinfo=timezone.utc)], "close": [101.0]})
  merged = merge_informative_pair(during_week, weekly[["date", "ts_close"]], "5m", "1w", ffill=True)
  assert pd.isna(merged.iloc[0]["ts_close_1w"]) or merged.iloc[0]["ts_close_1w"] != 100.0
  last_bar = pd.DataFrame({"date": [datetime(2026, 10, 11, 23, 55, tzinfo=timezone.utc)], "close": [102.0]})
  merged_after = merge_informative_pair(last_bar, weekly[["date", "ts_close"]], "5m", "1w", ffill=True)
  assert merged_after.iloc[0]["ts_close_1w"] == 100.0
  assert merged_after.iloc[0]["ts_close_1w"] != 888.0


def test_strategy_merge_helpers_use_merge_informative_pair(mocker):
  strategy = NFI_TrendSleeve.__new__(NFI_TrendSleeve)
  strategy.timeframe = "5m"
  strategy.ts_ema_1d = 50
  strategy.ts_atr_1d = 14
  strategy.ts_ema_1w = 20
  start = datetime(2026, 1, 1, tzinfo=timezone.utc)
  daily = ohlcv([start + timedelta(days=i) for i in range(60)], [100.0 + i for i in range(60)])
  weekly = ohlcv([start + timedelta(days=7 * i) for i in range(30)], [100.0 + i for i in range(30)])
  strategy.dp = mocker.Mock()

  def _informative(pair, timeframe):
    return daily if timeframe == "1d" else weekly

  strategy.dp.get_pair_dataframe.side_effect = _informative
  base = pd.DataFrame(
    {
      "date": [start + timedelta(days=59, hours=1)],
      "open": [160.0],
      "high": [161.0],
      "low": [159.0],
      "close": [160.0],
      "volume": [1.0],
    }
  )
  spy = mocker.spy(__import__("NFI_TrendSleeve"), "merge_informative_pair")
  strategy._ts_merge_daily_features(base.copy(), {"pair": "ETH/USDT:USDT"})
  strategy._ts_merge_weekly_features(base.copy(), {"pair": "ETH/USDT:USDT"})
  assert spy.call_count == 2
  assert spy.call_args_list[0].kwargs.get("ffill", True) is True or spy.call_args_list[0][1].get("ffill", True)


def test_populate_indicators_does_not_see_unclosed_daily_close(mocker):
  strategy = NFI_TrendSleeve.__new__(NFI_TrendSleeve)
  strategy.timeframe = "5m"
  strategy.ts_ema_fast_5m = 20
  strategy.ts_ema_slow_5m = 50
  strategy.ts_rsi_period = 14
  strategy.ts_breakout_lookback = 48
  strategy.ts_ema_1d = 50
  strategy.ts_atr_1d = 14
  strategy.ts_ema_1w = 20
  start = datetime(2026, 10, 1, tzinfo=timezone.utc)
  daily = ohlcv([start + timedelta(days=i) for i in range(60)], [100.0 + i for i in range(59)] + [999.0])
  weekly = ohlcv([start + timedelta(days=7 * i) for i in range(12)], [90.0 + i for i in range(12)])
  strategy.dp = mocker.Mock()
  strategy.dp.get_pair_dataframe.side_effect = lambda pair, timeframe: daily if timeframe == "1d" else weekly

  # Last daily candle opens 2026-11-29 and is still open during 2026-11-29 12:00.
  base_dates = [datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc) - timedelta(minutes=5 * i) for i in range(80)]
  base_dates = list(reversed(base_dates))
  base = ohlcv(base_dates, [150.0] * len(base_dates))
  out = strategy.populate_indicators(base, {"pair": "ETH/USDT:USDT"})
  midday = out.iloc[-1]
  assert midday["ts_close_1d"] != 999.0
