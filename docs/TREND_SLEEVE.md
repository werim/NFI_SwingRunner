# NFI Trend Sleeve

`NFI_TrendSleeve` is a standalone Freqtrade strategy. It is not a subclass of `NostalgiaForInfinityX8` and it does not change `NFI_SwingRunner`. The sleeve is meant to run next to unmodified X8 so larger higher-timeframe moves can be tested without fighting X8 grind, partial-exit accounting, or `confirm_trade_exit`.

X8 v18.1.110 stays byte-identical to `main`. This sleeve does **not** override `confirm_trade_exit`. Native `stoploss` and `custom_stoploss` are allowed here because X8's exit confirmation is not in this class.

No live trading, no exchange keys, and no deploy. Do not attach this strategy to the running `nfi-x8-paper` bot.

## Why a separate sleeve

A/B backtests of `NFI_SwingRunner` (X8 subclass that held a remainder after a profit exit) did not beat plain X8 v18.1.110. Profit % by year, X8 vs runner vs loose runner: 2023 200/198/178, 2024 274/243/227, 2025 365/377/341. Holding longer raised funding and worst-trade loss. Partial exits conflicted with X8 grind v4, which reduces `initial_amount` for exits that do not start with `grind_` / `buyback_` / `rebuy_`. X8 `confirm_trade_exit` cancels `stop_loss` / `trailing_stop_loss`. X8 also shows lookahead bias from `target_profit_cache`. A separate long-only sleeve avoids those interactions.

## Design

1. **Execution.** 5m candles, long-only, `position_adjustment_enable = False` (no DCA, no grind, no partial). Low trade frequency is expected.
2. **HTF regime, no lookahead.** 1d and 1w informative candles are merged with `merge_informative_pair`, which shifts informative dates so a 5m bar only sees a closed HTF candle. Regime: 1d close > EMA50_1d, EMA50_1d rising, and 1w close > EMA20_1w.
3. **Entry (parameterized).** Default `pullback`: regime on, 5m close > EMA50_5m, RSI(14) crosses back above 40. Optional `breakout`: regime on and 5m close above the prior 48-bar high.
4. **Hard initial stop.** `ts_hard_stop` (default 8%) is an unleveraged price distance, applied in `custom_stoploss` through `stoploss_from_absolute`. Native `stoploss = -0.99` is only a wide safety net so leverage does not silently tighten the 8% price stop.
5. **Trail.** Chandelier on 1d: `highest 1d close since activation - ts_chandelier_k * ATR(1d)`, ratchet up only. After the trade has cleared fee-and-funding breakeven, the trail is floored at that breakeven.
6. **Other exits (`custom_exit`).** `ts_floor` if 1d close falls back through funding-aware breakeven after a new high; `ts_trail` if 1d close < trail; `ts_regime` if 1d close < EMA50_1d or 1w close < EMA20_1w; `ts_time` if there is no new 1d closing high for `ts_time_stop_days`, or the trade reaches `ts_max_hold_days`.
7. **Funding-aware breakeven.** Floor = fee-adjusted entry, raised when `trade.funding_fees` is negative (Freqtrade sign: negative means the trade paid funding).
8. **Restart state.** Activation time, highest 1d close, trail, last progress time, and `ts_partial_taken` live in `trade.custom_data`. Dry/live persist that in SQLite. Backtesting keeps custom_data in memory only.
9. **Partial take-profit.** Skipped. A clean partial needs `adjust_trade_position`, which needs `position_adjustment_enable = True`. This sleeve keeps adjustments off.

### Leverage

Default is **1x**. 2x is defensible after a clean 1x yearly A/B because the hard stop is a price distance and the sleeve does not DCA. 3x matches X8's default but is more aggressive here: the sleeve holds for days to weeks, so funding and gap risk scale with leverage. Override with class attr `ts_leverage` or config key `trend_sleeve_leverage`.

## Parameters

| Parameter | Default | Role |
| --- | --- | --- |
| `ts_leverage` | `1.0` | Futures leverage |
| `ts_ema_1d` / `ts_ema_1w` | `50` / `20` | Regime EMAs |
| `ts_atr_1d` | `14` | Chandelier ATR |
| `ts_chandelier_k` | `3.0` | ATR multiple |
| `ts_hard_stop` | `0.08` | Unleveraged initial price stop |
| `ts_time_stop_days` | `21` | Days without a new 1d closing high |
| `ts_max_hold_days` | `90` | Absolute hold cap |
| `ts_entry_mode` | `pullback` | `pullback` or `breakout` |
| `ts_rsi_pullback` | `40` | Pullback RSI reclaim |
| `ts_breakout_lookback` | `48` | 5m bars for breakout high |

Example dry-run config: `configs/trendsleeve/dryrun.example.json` (no keys).

## Yearly A/B on the MacBook

Data already on disk: `/Users/sencerim/swingrunner-ab/user_data/data/binance` (futures feather, 25 pairs, 5m/15m/1h/4h/1d/3d/1w plus mark and funding_rate, 2021-06-01 to 2026-12-02). Docker image `freqtradeorg/freqtrade:stable`. Docker memory is about 9.7 GB; multi-year runs were OOM-killed (`rc=137`), so each backtest covers **one calendar year**.

Default pairlist in `tools/ab/pairlist-25-binance-futures-usdt.json` is 25 liquid USDT-M pairs that existed by mid-2021. Override `PAIRLIST` if the local 25-pair set differs. Backtest configs: `tools/ab/x8.backtest.example.json` and `tools/ab/sleeve.backtest.example.json` (no keys).

Variants:

- **X8 baseline:** `NostalgiaForInfinityX8.py` extracted from `origin/main` (v18.1.110)
- **Sleeve alone:** `NFI_TrendSleeve` at 1x
- **X8 + sleeve portfolio:** two separate full-wallet backtests, combined in the report by scaling PnL with the stake split (default 50/50) and rebuilding equity / drawdown from the merged trade list
- **BTC buy-and-hold:** 1d close-to-close on the same timerange

Copy-paste:

```bash
cd /path/to/NFI_SwingRunner
git fetch origin swingrunner main
git checkout swingrunner

export DATA_DIR=/Users/sencerim/swingrunner-ab/user_data/data/binance
export RESULTS_DIR=/Users/sencerim/swingrunner-ab/results/trend-sleeve-ab
export DOCKER_IMAGE=freqtradeorg/freqtrade:stable
export DOCKER_MEMORY=8g
export X8_WEIGHT=0.5
export SLEEVE_WEIGHT=0.5
export ABS_DD_CAP=0.50

bash tools/ab/run_ab_yearly.sh
```

The runner is idempotent: a year/variant with `rc=0` and a `.ok` marker is skipped. Re-run one year with:

```bash
YEARS=2024 FORCE=1 bash tools/ab/run_ab_yearly.sh
```

Report only, after results exist:

```bash
python3 tools/ab/report.py \
  --results-dir /Users/sencerim/swingrunner-ab/results/trend-sleeve-ab \
  --wallet 10000 \
  --x8-weight 0.5 \
  --sleeve-weight 0.5 \
  --abs-dd-cap 0.50
```

Each year directory contains `x8/`, `sleeve/`, `lookahead/`, `btc_buyhold.json`, logs, and `rc` files. The report prints one compact table per year plus a total: net profit %, max DD %, trades, worst trade %, funding paid, net expectancy, and pass/fail.

## Acceptance criteria

These gates are encoded in `tools/ab/report.py`.

1. **Beat X8 after fees and funding in at least 3 of 5 years and in OOS.** Sleeve or combined net profit % must exceed the X8 baseline. Years are 2022, 2023, 2024, 2025, and 2026-01-01..2026-12-01. 2026 is treated as out-of-sample. Reason: the earlier runner failed to beat X8 on the years that matter, so a sleeve has to win on a majority of yearly windows and on the latest year.
2. **Combined max DD ≤ baseline DD × 1.10 and ≤ an absolute cap** (`ABS_DD_CAP`, default 50%). Reason: a second book must not buy extra return with a large drawdown increase. The absolute cap stops a quiet X8 year from licensing an arbitrarily deep combined hole.
3. **Funding paid ≤ 15% of gross profit** for the sleeve and for the combined book. Reason: longer holds already showed up as funding drag in the SwingRunner A/B.
4. **No liquidations.** Any `exit_reason` containing `liquidat` fails the variant.
5. **Bootstrap CI on per-trade return is not entirely ≤ 0.** 95% interval of the mean trade `profit_ratio`, 2000 resamples. Reason: a handful of lucky trades should not pass a sleeve whose typical trade is non-positive.
6. **Lookahead-analysis clean** for the sleeve (`has_bias` false). Reason: HTF merges are the main lookahead risk; X8's `target_profit_cache` bias is a separate baseline issue and is not "fixed" by this sleeve.

## Known limits

- Backtesting calls `custom_stoploss` / `custom_exit` / `adjust_trade_position` once per candle. Live/dry can call them on every throttle loop. Trail updates here are driven by closed 1d values, which reduces that gap, but fill timing can still differ.
- `trade.custom_data` persists in SQLite for dry/live. During backtesting Freqtrade keeps custom_data in memory only (`CustomDataWrapper.use_db = False`). The restart test covers the SQLite path.
- Combined portfolio DD is reconstructed from closed-trade PnL, not from overlapping intra-trade mark-to-market of two live bots sharing one wallet.
- The default 25-pair list is a liquid long-history set. Point `PAIRLIST` at the exact 25 pairs used in the earlier A/B if they differ.
- This change does not run the yearly backtests. Binance futures download is unavailable from the build VM.

## Tests

```bash
python -m pytest tests/trendsleeve tests/swingrunner -q
```

`tests/trendsleeve/test_restart_persistence.py` writes a real SQLite file, stores sleeve (and SwingRunner) custom_data, re-inits Freqtrade from the same file, and checks that the trail continues from the stored level.
