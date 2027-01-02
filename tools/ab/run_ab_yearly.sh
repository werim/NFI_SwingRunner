#!/usr/bin/env bash
# Yearly A/B runner for X8 baseline vs NFI_TrendSleeve.
# One calendar year per backtest to stay inside ~9.7 GB Docker memory.
# Does not download data, does not trade, and does not touch running bots.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
# shellcheck source=ab_runtime.sh
. "$SCRIPT_DIR/ab_runtime.sh"

DATA_DIR="${DATA_DIR:-/Users/sencerim/swingrunner-ab/user_data/data/binance}"
DATADIR_PARENT="${DATADIR_PARENT:-$(dirname "$DATA_DIR")}"
RESULTS_DIR="${RESULTS_DIR:-/Users/sencerim/swingrunner-ab/results/trend-sleeve-ab}"
DOCKER_IMAGE="${DOCKER_IMAGE:-freqtradeorg/freqtrade:stable}"
DOCKER_MEMORY="${DOCKER_MEMORY:-8g}"
PAIRLIST="${PAIRLIST:-$SCRIPT_DIR/pairlist-25-binance-futures-usdt.json}"
X8_CONFIG="${X8_CONFIG:-$SCRIPT_DIR/x8.backtest.example.json}"
SLEEVE_CONFIG="${SLEEVE_CONFIG:-$SCRIPT_DIR/sleeve.backtest.example.json}"
X8_REF="${X8_REF:-origin/main}"
X8_STRATEGY_NAME="${X8_STRATEGY_NAME:-NostalgiaForInfinityX8}"
SLEEVE_STRATEGY_NAME="${SLEEVE_STRATEGY_NAME:-NFI_TrendSleeve}"
WALLET="${WALLET:-10000}"
X8_WEIGHT="${X8_WEIGHT:-0.5}"
SLEEVE_WEIGHT="${SLEEVE_WEIGHT:-0.5}"
ABS_DD_CAP="${ABS_DD_CAP:-0.50}"
FORCE="${FORCE:-0}"
SKIP_LOOKAHEAD="${SKIP_LOOKAHEAD:-0}"
SKIP_SLEEVE="${SKIP_SLEEVE:-0}"
DRY_RUN="${DRY_RUN:-0}"
YEARS="${YEARS:-2022 2023 2024 2025 2026}"

timerange_for_year() {
  case "$1" in
    2022) echo "20220101-20230101" ;;
    2023) echo "20230101-20240101" ;;
    2024) echo "20240101-20250101" ;;
    2025) echo "20250101-20260101" ;;
    2026) echo "20260101-20261201" ;;
    *) echo "Unknown year: $1" >&2; return 1 ;;
  esac
}

already_done() {
  marker="$1"
  rc_file="$2"
  if [ "$FORCE" = "1" ]; then
    return 1
  fi
  if [ -f "$marker" ] && [ -f "$rc_file" ] && [ "$(cat "$rc_file")" = "0" ]; then
    return 0
  fi
  return 1
}

write_rc() {
  printf '%s\n' "$2" > "$1"
}

prepare_x8_strategy() {
  dest="$1"
  mkdir -p "$dest"
  if git -C "$REPO_ROOT" rev-parse --verify "$X8_REF" >/dev/null 2>&1; then
    git -C "$REPO_ROOT" show "${X8_REF}:NostalgiaForInfinityX8.py" > "$dest/NostalgiaForInfinityX8.py"
  else
    cp "$REPO_ROOT/NostalgiaForInfinityX8.py" "$dest/NostalgiaForInfinityX8.py"
  fi
}

run_x8() {
  year="$1"
  out_dir="$RESULTS_DIR/$year/x8"
  timerange="$(timerange_for_year "$year")"
  mkdir -p "$out_dir"
  if already_done "$out_dir/.ok" "$out_dir/rc"; then
    echo "[skip] $year x8 already completed"
    return 0
  fi
  echo "[run] $year x8 timerange=$timerange"
  if [ "$DRY_RUN" = "1" ]; then
    write_rc "$out_dir/rc" 0
    : > "$out_dir/.ok"
    return 0
  fi
  set +e
  ab_docker_run "$out_dir/backtest.log" "nfi-ab-${year}-x8-$$" -- \
    --rm \
    --memory="$DOCKER_MEMORY" \
    --memory-swap="$DOCKER_MEMORY" \
    -v "$DATADIR_PARENT:/freqtrade/user_data/data:ro" \
    -v "$out_dir:/work" \
    -v "$X8_DIR:/x8:ro" \
    -v "$PAIRLIST:/pairlist.json:ro" \
    -v "$X8_CONFIG:/x8-config.json:ro" \
    -w /freqtrade \
    "$DOCKER_IMAGE" \
    backtesting \
    --config /x8-config.json \
    --config /pairlist.json \
    --strategy "$X8_STRATEGY_NAME" \
    --strategy-path /x8 \
    --datadir /freqtrade/user_data/data/binance \
    --timerange "$timerange" \
    --timeframe 5m \
    --export trades \
    --export-filename /work/backtest.json \
    --backtest-directory /work \
    --cache none \
    --dry-run-wallet "$WALLET"
  rc=$?
  set -e
  write_rc "$out_dir/rc" "$rc"
  if [ "$rc" -eq 0 ]; then
    : > "$out_dir/.ok"
  else
    echo "[fail] $year x8 rc=$rc (see $out_dir/backtest.log)" >&2
    if [ "$rc" -eq 137 ]; then
      echo "OOM-killed. Keep one calendar year per run." >&2
    fi
  fi
}

run_sleeve() {
  year="$1"
  out_dir="$RESULTS_DIR/$year/sleeve"
  timerange="$(timerange_for_year "$year")"
  if [ "$SKIP_SLEEVE" = "1" ]; then
    echo "[skip] $year sleeve (SKIP_SLEEVE=1)"
    return 0
  fi
  mkdir -p "$out_dir"
  if already_done "$out_dir/.ok" "$out_dir/rc"; then
    echo "[skip] $year sleeve already completed"
    return 0
  fi
  echo "[run] $year sleeve timerange=$timerange"
  if [ "$DRY_RUN" = "1" ]; then
    write_rc "$out_dir/rc" 0
    : > "$out_dir/.ok"
    return 0
  fi
  set +e
  ab_docker_run "$out_dir/backtest.log" "nfi-ab-${year}-sleeve-$$" -- \
    --rm \
    --memory="$DOCKER_MEMORY" \
    --memory-swap="$DOCKER_MEMORY" \
    -v "$REPO_ROOT:/repo:ro" \
    -v "$DATADIR_PARENT:/freqtrade/user_data/data:ro" \
    -v "$out_dir:/work" \
    -v "$PAIRLIST:/pairlist.json:ro" \
    -v "$SLEEVE_CONFIG:/sleeve-config.json:ro" \
    -w /freqtrade \
    "$DOCKER_IMAGE" \
    backtesting \
    --config /sleeve-config.json \
    --config /pairlist.json \
    --strategy "$SLEEVE_STRATEGY_NAME" \
    --strategy-path /repo \
    --datadir /freqtrade/user_data/data/binance \
    --timerange "$timerange" \
    --timeframe 5m \
    --export trades \
    --export-filename /work/backtest.json \
    --backtest-directory /work \
    --cache none \
    --dry-run-wallet "$WALLET"
  rc=$?
  set -e
  write_rc "$out_dir/rc" "$rc"
  if [ "$rc" -eq 0 ]; then
    : > "$out_dir/.ok"
  else
    echo "[fail] $year sleeve rc=$rc (see $out_dir/backtest.log)" >&2
    if [ "$rc" -eq 137 ]; then
      echo "OOM-killed. Keep one calendar year per run." >&2
    fi
  fi
}

run_lookahead() {
  year="$1"
  out_dir="$RESULTS_DIR/$year/lookahead"
  timerange="$(timerange_for_year "$year")"
  if [ "$SKIP_SLEEVE" = "1" ]; then
    echo "[skip] lookahead $year (SKIP_SLEEVE=1)"
    return 0
  fi
  mkdir -p "$out_dir"
  if [ "$SKIP_LOOKAHEAD" = "1" ]; then
    echo "[skip] lookahead $year (SKIP_LOOKAHEAD=1)"
    return 0
  fi
  if already_done "$out_dir/.ok" "$out_dir/rc"; then
    echo "[skip] $year lookahead already completed"
    return 0
  fi
  echo "[run] $year sleeve lookahead-analysis"
  if [ "$DRY_RUN" = "1" ]; then
    write_rc "$out_dir/rc" 0
    printf 'filename,strategy,has_bias,total_signals,biased_entry_signals,biased_exit_signals,biased_indicators\n' > "$out_dir/lookahead.csv"
    printf 'NFI_TrendSleeve.py,NFI_TrendSleeve,False,0,0,0,\n' >> "$out_dir/lookahead.csv"
    : > "$out_dir/.ok"
    return 0
  fi
  set +e
  ab_docker_run "$out_dir/lookahead.log" "nfi-ab-${year}-lookahead-$$" -- \
    --rm \
    --memory="$DOCKER_MEMORY" \
    --memory-swap="$DOCKER_MEMORY" \
    -v "$REPO_ROOT:/repo:ro" \
    -v "$DATADIR_PARENT:/freqtrade/user_data/data:ro" \
    -v "$out_dir:/work" \
    -v "$PAIRLIST:/pairlist.json:ro" \
    -v "$SLEEVE_CONFIG:/sleeve-config.json:ro" \
    -w /freqtrade \
    "$DOCKER_IMAGE" \
    lookahead-analysis \
    --config /sleeve-config.json \
    --config /pairlist.json \
    --strategy "$SLEEVE_STRATEGY_NAME" \
    --strategy-path /repo \
    --datadir /freqtrade/user_data/data/binance \
    --timerange "$timerange" \
    --timeframe 5m \
    --lookahead-analysis-exportfilename /work/lookahead.csv
  rc=$?
  set -e
  write_rc "$out_dir/rc" "$rc"
  if [ "$rc" -eq 0 ]; then
    : > "$out_dir/.ok"
  else
    echo "[fail] $year lookahead rc=$rc (see $out_dir/lookahead.log)" >&2
  fi
}

run_btc() {
  year="$1"
  year_dir="$RESULTS_DIR/$year"
  out_file="$year_dir/btc_buyhold.json"
  timerange="$(timerange_for_year "$year")"
  mkdir -p "$year_dir"
  if [ "$FORCE" != "1" ] && [ -f "$out_file" ]; then
    echo "[skip] $year BTC buy-and-hold already written"
    return 0
  fi
  echo "[run] $year BTC buy-and-hold"
  if [ "$DRY_RUN" = "1" ]; then
    printf '{"net_profit_pct": 0, "max_dd_pct": 0, "profit_abs": 0, "start": %s}\n' "$WALLET" > "$out_file"
    return 0
  fi
  set +e
  ab_docker_run "$year_dir/btc_buyhold.log" "nfi-ab-${year}-btc-$$" -- \
    --rm \
    --memory="$DOCKER_MEMORY" \
    --entrypoint python \
    -v "$REPO_ROOT:/repo:ro" \
    -v "$DATA_DIR:/data:ro" \
    -v "$year_dir:/work" \
    -w /freqtrade \
    "$DOCKER_IMAGE" \
    /repo/tools/ab/btc_buyhold.py \
    --datadir /data \
    --timerange "$timerange" \
    --wallet "$WALLET" \
    --out /work/btc_buyhold.json
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    echo "[fail] $year BTC buy-and-hold rc=$rc (see $year_dir/btc_buyhold.log)" >&2
    return "$rc"
  fi
}

if [ "$DRY_RUN" != "1" ]; then
  command -v docker >/dev/null 2>&1 || {
    echo "Missing command: docker" >&2
    exit 1
  }
fi
command -v python3 >/dev/null 2>&1 || {
  echo "Missing command: python3" >&2
  exit 1
}

mkdir -p "$RESULTS_DIR"
X8_DIR="$RESULTS_DIR/_x8_strategy"
prepare_x8_strategy "$X8_DIR"

if [ "$DRY_RUN" != "1" ] && [ ! -d "$DATA_DIR" ]; then
  echo "DATA_DIR not found: $DATA_DIR" >&2
  echo "Set DATA_DIR to the Binance futures data directory." >&2
  exit 1
fi

for year in $YEARS; do
  mkdir -p "$RESULTS_DIR/$year"
  run_x8 "$year"
  run_sleeve "$year"
  run_lookahead "$year"
  run_btc "$year"
done

if [ "$DRY_RUN" = "1" ]; then
  echo "[skip] report during DRY_RUN (no backtest exports)"
  exit 0
fi

if [ "$SKIP_SLEEVE" = "1" ]; then
  echo "[skip] report (SKIP_SLEEVE=1; X8 exports only)"
  exit 0
fi

echo "[report]"
set +e
python3 "$SCRIPT_DIR/report.py" \
  --results-dir "$RESULTS_DIR" \
  --wallet "$WALLET" \
  --x8-weight "$X8_WEIGHT" \
  --sleeve-weight "$SLEEVE_WEIGHT" \
  --abs-dd-cap "$ABS_DD_CAP" \
  --json-out "$RESULTS_DIR/summary.json" \
  | tee "$RESULTS_DIR/report.txt"
report_rc=$?
set -e
exit "$report_rc"
