#!/usr/bin/env bash
# Yearly backtest runner for NFI_Runner (and other strategy/config variants).
# One calendar year per backtest to stay inside ~9.7 GB Docker memory.
# Does not download data, does not trade, and does not touch running bots.
#
# VARIANT_CONFIG / VARIANT_STRATEGY_NAME select the config and strategy.
# RUNNER_CONFIG / RUNNER_STRATEGY_NAME remain as aliases.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
# shellcheck source=ab_runtime.sh
. "$SCRIPT_DIR/ab_runtime.sh"

DATA_DIR="${DATA_DIR:-/Users/sencerim/swingrunner-ab/user_data/data/binance}"
DATADIR_PARENT="${DATADIR_PARENT:-$(dirname "$DATA_DIR")}"
RESULTS_DIR="${RESULTS_DIR:-/Users/sencerim/swingrunner-ab/results/runner-ab}"
DOCKER_IMAGE="${DOCKER_IMAGE:-freqtradeorg/freqtrade:stable}"
DOCKER_MEMORY="${DOCKER_MEMORY:-8g}"
PAIRLIST="${PAIRLIST:-$SCRIPT_DIR/pairlist-25-binance-futures-usdt.json}"
VARIANT_CONFIG="${VARIANT_CONFIG:-${RUNNER_CONFIG:-$SCRIPT_DIR/runner.backtest.example.json}}"
VARIANT_STRATEGY_NAME="${VARIANT_STRATEGY_NAME:-${RUNNER_STRATEGY_NAME:-NFI_Runner}}"
WALLET="${WALLET:-10000}"
FORCE="${FORCE:-0}"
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

run_variant() {
  year="$1"
  out_dir="$RESULTS_DIR/$year/runner"
  timerange="$(timerange_for_year "$year")"
  mkdir -p "$out_dir"
  if already_done "$out_dir/.ok" "$out_dir/rc"; then
    echo "[skip] $year runner already completed"
    return 0
  fi
  echo "[run] $year runner timerange=$timerange strategy=$VARIANT_STRATEGY_NAME config=$VARIANT_CONFIG"
  if [ "$DRY_RUN" = "1" ]; then
    write_rc "$out_dir/rc" 0
    : > "$out_dir/.ok"
    return 0
  fi
  set +e
  ab_docker_run "$out_dir/backtest.log" "nfi-ab-${year}-runner-$$" -- \
    --rm \
    --memory="$DOCKER_MEMORY" \
    --memory-swap="$DOCKER_MEMORY" \
    -v "$REPO_ROOT:/repo:ro" \
    -v "$DATADIR_PARENT:/freqtrade/user_data/data:ro" \
    -v "$out_dir:/work" \
    -v "$PAIRLIST:/pairlist.json:ro" \
    -v "$VARIANT_CONFIG:/runner-config.json:ro" \
    -w /freqtrade \
    "$DOCKER_IMAGE" \
    backtesting \
    --config /runner-config.json \
    --config /pairlist.json \
    --strategy "$VARIANT_STRATEGY_NAME" \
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
    echo "[fail] $year runner rc=$rc (see $out_dir/backtest.log)" >&2
    if [ "$rc" -eq 137 ]; then
      echo "OOM-killed. Keep one calendar year per run." >&2
    fi
  fi
}

if [ "$DRY_RUN" != "1" ]; then
  command -v docker >/dev/null 2>&1 || {
    echo "Missing command: docker" >&2
    exit 1
  }
fi

mkdir -p "$RESULTS_DIR"

if [ "$DRY_RUN" != "1" ] && [ ! -d "$DATA_DIR" ]; then
  echo "DATA_DIR not found: $DATA_DIR" >&2
  echo "Set DATA_DIR to the Binance futures data directory." >&2
  exit 1
fi

if [ ! -f "$VARIANT_CONFIG" ]; then
  echo "VARIANT_CONFIG not found: $VARIANT_CONFIG" >&2
  exit 1
fi

for year in $YEARS; do
  mkdir -p "$RESULTS_DIR/$year"
  run_variant "$year"
done
