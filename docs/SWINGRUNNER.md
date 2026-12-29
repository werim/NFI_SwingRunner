# NFI SwingRunner

`NFI_SwingRunner` is a subclass of `NostalgiaForInfinityX8` (v18.1.110). It keeps X8 oversold-pullback entries, the 5m core, grind/derisk, and every loss-side exit. The change is on the profit side: allowlisted long trades in a favorable higher-timeframe regime take a partial profit and let the remainder run for a larger move.

X8 itself is not modified. `confirm_trade_exit` is inherited unchanged. That method still cancels Freqtrade `stop_loss` / `trailing_stop_loss` exits, so runner protection lives in `custom_exit`.

## Design

1. **HTF regime.** 1d is already an X8 informative timeframe. 3d and 1w are added through a separate `informative_pairs` + `merge_informative_pair` path. They are not appended to `info_timeframes`, because X8 `info_switcher` only accepts 15m/1h/4h/1d. Merges use only closed HTF candles (Freqtrade shifts informative dates forward by the informative timeframe).
2. **Starting regime (untested defaults).** 1d close > EMA50_1d, EMA50_1d rising, and 1w close > EMA20_1w. 3d is merged and available; it is not required unless `sr_regime_require_3d` is set.
3. **Activation.** Longs only. Entry tags must be normal `1`-`13` or rapid `101`-`110`. When X8 `custom_exit` returns a profit exit and the regime is favorable, the full exit is suppressed and `adjust_trade_position` sells `sr_partial_ratio` of stake with order tag `sr_tp1`. The remainder must stay above min stake; otherwise the original X8 profit exit is kept.
4. **Remainder exits** (judged on the last closed 1d values, not 5m wicks):
   - `sr_floor`: 1d close at or below fee-adjusted breakeven, raised if funding fees are negative
   - `sr_trail`: chandelier (`highest 1d close since activation - k * ATR(1d)`) or the last 1d swing low, ratcheting up only
   - `sr_time`: no new 1d closing high for `sr_time_stop_days`
   - `sr_regime`: 1d close < EMA50_1d
5. **Loss side.** Doom, derisk, abandon, bad-trade, and stop exits from X8 pass through unchanged, including while a runner is open.
6. **Grind.** While runner mode is active, positive `adjust_trade_position` results (grind/rebuy add-on buys) are blocked. Negative results (derisk and similar reductions) still pass through.

### Grind v4 interaction

On this X8 base, grind v4 partial-fill retry keys on a fixed tag list (`derisk_level_*`, `grind_*_exit/derisk`, `buyback_1_derisk`, `partial_exit`, and grind-first tags). `sr_tp1` is not on that list, so X8 will not retry a partial `sr_tp1` fill. The subclass retries that remainder itself.

When grind-first mode tracks `initial_amount`, any exit tag that does not start with `grind_` / `buyback_` / `rebuy_` reduces that initial amount. `sr_tp1` is in that unattributed class. Runner mode is not offered on grind-first tag `201`, and add-on buys are blocked after `sr_tp1`, so the reduced runner is not rebuilt by grind.

### 3d / 1w availability

Binance USDT-M futures publishes `3d` and `1w` klines (`/fapi/v1/klines`). ccxt `binanceusdm` and Freqtrade 2026.11 list both timeframes. Weekly candles open Monday 00:00 UTC. The subclass downloads native 3d/1w candles; it does not resample them from 1d.

## Parameters

All tunables live on `NFI_SwingRunner`:

| Parameter | Default | Role |
| --- | --- | --- |
| `sr_enable` | `True` | Master switch |
| `sr_partial_ratio` | `0.55` | Fraction sold at `sr_tp1` |
| `sr_entry_tags` | `1`-`13`, `101`-`110` | Opt-in entry tags |
| `sr_ema_1d` / `sr_ema_1w` | `50` / `20` | Regime EMAs |
| `sr_atr_1d` | `14` | Chandelier ATR period |
| `sr_chandelier_k` | `3.0` | ATR multiple |
| `sr_swing_lookback_1d` | `5` | 1d swing-low window |
| `sr_time_stop_days` | `10` | Days without a new 1d closing high |
| `sr_regime_require_3d` | `False` | Optional 3d close > EMA20_3d filter |

Example dry-run config: `configs/swingrunner/dryrun.example.json` (futures, isolated, strategy default 3x, no keys).

## Upstream sync

`main` stays a pure upstream mirror of `iterativv/NostalgiaForInfinity`.

```bash
git checkout main
git fetch upstream
git merge --ff-only upstream/main
git push origin main

git checkout swingrunner
git rebase main
git push --force-with-lease origin swingrunner
```

Rebase feature branches onto the updated `swingrunner`. If X8 renames `custom_exit` / `adjust_trade_position`, grind retry tags, or the normal/rapid entry tags, `tests/swingrunner/test_grind_and_guard.py` fails.

## Planned A/B validation

Not run in this change. When data is available:

- Baselines: X8 v18.0.116 and X8 v18.1.110 versus SwingRunner
- Same pairlist, timerange, and config
- Binance USDT-M futures candles including mark and funding_rate
- Bull, bear, and chop sub-periods
- Walk-forward out-of-sample windows
- `freqtrade lookahead-analysis` on the subclass informative merges

Do not deploy or attach exchange keys for that comparison; keep it in backtest/dry-run.
