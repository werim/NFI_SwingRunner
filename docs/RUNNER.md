# NFI Runner

`NFI_Runner` is a subclass of `NostalgiaForInfinityX8` (v18.1.110). It keeps X8 entries, grind/DCA/rebuy, and loss-side exits. On a long profit exit it can keep the trade open as a runner, then manage that runner with a whole-trade cost stop, a ROE take-profit, and a time limit.

`NostalgiaForInfinityX8.py` is not modified. Shorts follow X8 unchanged. `confirm_trade_exit` is inherited: X8 cancels `stop_loss` / `trailing_stop_loss`, and `runner_*` reasons from `custom_exit` pass through.

This is a separate strategy from `NFI_SwingRunner` and `NFI_TrendSleeve`. Run it as its own dry-run bot next to `nfi-x8`. Do not attach it to the live X8 bot and do not put exchange keys in the example config.

## Behaviour

1. **Conversion.** Long only. When X8 `custom_exit` returns a profit exit, whole-trade net P&L after fees is `> 0`, the reason is not a grind/derisk/buyback exit, and fewer than `runner_max_slots` trades are already runners, the exit is suppressed. The trade is marked in `trade.custom_data`: `runner=true`, `runner_start` (UTC), `runner_cost_price`.
2. **Cost stop.** Exit `runner_cost_stop` when price `<=` the recomputed cost. Cost is the break-even price of the **whole** trade, not the first entry price.
3. **Take profit.** Exit `runner_tp` when Freqtrade `profit_ratio` (ROE at leverage) `>= runner_tp_roe` (default `0.30`).
4. **Time limit.** Exit `runner_timeout` after `runner_max_hours` (default `72`) from `runner_start`.
5. **No adjustments while runner.** `adjust_trade_position` returns `None` for runner trades, so DCA, grind, and rebuy stop.
6. **Slots.** Default `runner_max_slots = 3`. Extra profit exits stay on X8.
7. **Restart.** Runner flags live in `trade.custom_data` and persist in SQLite for dry/live. Backtesting keeps custom_data in memory only.
8. **Disable.** `runner_parameters.enabled = false` makes the subclass identical to X8.

X8 loss-side exits (`doom`, abandon, bad trade, and similar) still pass through, including while a runner is open.

## Cost formula

Freqtrade long futures P&L, from Trade fields after `recalc_trade_from_orders`:

```
open_trade_value = amount * open_rate * (1 + fee_open)
close_trade_value(P) = amount * P * (1 - fee_close) + funding_fees
total_profit(P) = close_trade_value(P) - open_trade_value + realized_profit
```

Set `total_profit(P) = 0`:

```
P_cost = (open_trade_value - funding_fees - realized_profit) / (amount * (1 - fee_close))
```

- `amount` / `open_rate` already include DCA and rebuy fills.
- `realized_profit` includes partial grind exits.
- `fee_open` and `fee_close` are the trade fees.
- `funding_fees` is included because Freqtrade `calculate_profit` adds it to close value. Negative funding (paid) raises the cost.

The stop is recomputed from live Trade fields on every `custom_exit`. `runner_cost_price` in custom_data is the last stored snapshot.

A first-entry stop at `open_rate` of the original fill ignores later DCA, fees, and grind PnL. That is the bug this cost stop replaces.

## Parameters

Override from config key `runner_parameters`:

| Key | Attribute | Default | Role |
| --- | --- | --- | --- |
| `enabled` | `runner_enabled` | `true` | Master switch |
| `max_slots` | `runner_max_slots` | `3` | Concurrent runners |
| `tp_roe` | `runner_tp_roe` | `0.30` | Take-profit ROE |
| `max_hours` | `runner_max_hours` | `72` | Hours since `runner_start` |

Example dry-run config: `configs/runner.dryrun.example.json` (futures, X8 default 3x, `dry_run` true, no keys, API server on `0.0.0.0:8080` with placeholder credentials).

## Dry-run next to X8

Use a separate container, database, and bot name from `nfi-x8`. Fill the API username, password, and JWT in the copied config. Keep `dry_run` true.

```bash
freqtrade trade \
  --config configs/runner.dryrun.example.json \
  --strategy NFI_Runner \
  --strategy-path .
```

## Yearly backtest example

One calendar year per run, same memory constraint as the other `tools/ab` jobs. Data is not downloaded by this script.

```bash
export DATA_DIR=/Users/sencerim/swingrunner-ab/user_data/data/binance
export RESULTS_DIR=/Users/sencerim/swingrunner-ab/results/runner-ab
bash tools/ab/run_runner_yearly.sh
```

The strategy invoked is `NFI_Runner`. Config: `tools/ab/runner.backtest.example.json`.

## Tests

```bash
python -m pytest tests/runner -q -o addopts=
```

`tests/runner/test_restart_persistence.py` writes a real SQLite file, stores runner custom_data, re-inits Freqtrade from the same file, and checks that the cost stop still uses the restored runner state.
