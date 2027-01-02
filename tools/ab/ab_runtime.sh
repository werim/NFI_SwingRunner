#!/usr/bin/env bash
# Shared MacBook runtime helpers for yearly Docker backtests.
# Sourced by run_ab_yearly.sh and run_runner_yearly.sh.
# Battery guard is a no-op on non-macOS.

AB_RETRY_MAX="${AB_RETRY_MAX:-60}"
AB_RETRY_SLEEP="${AB_RETRY_SLEEP:-120}"
AB_BATTERY_SLEEP="${AB_BATTERY_SLEEP:-60}"
AB_BATTERY_PCT="${AB_BATTERY_PCT:-20}"

ab_is_macos() {
  [ "$(uname -s)" = "Darwin" ]
}

ab_battery_blocked() {
  ab_is_macos || return 1
  command -v pmset >/dev/null 2>&1 || return 1
  local batt pct
  batt="$(pmset -g batt 2>/dev/null || true)"
  printf '%s\n' "$batt" | grep -qi 'discharging' || return 1
  pct="$(printf '%s\n' "$batt" | sed -n 's/.*[[:space:]]\([0-9][0-9]*\)%;.*/\1/p' | head -n 1)"
  [ -n "$pct" ] && [ "$pct" -lt "$AB_BATTERY_PCT" ]
}

ab_wait_for_power() {
  while ab_battery_blocked; do
    echo "[wait] MacBook battery discharging and <${AB_BATTERY_PCT}%; waiting for power" >&2
    sleep "$AB_BATTERY_SLEEP"
  done
}

ab_log_is_network_error() {
  local log="$1"
  [ -f "$log" ] && grep -Eq 'Could not load markets|RequestTimeout|ExchangeNotAvailable|NetworkError' "$log"
}

# Usage: ab_docker_run LOGFILE CONTAINER_NAME -- docker-run-args...
# Retries network errors. On macOS, waits for power before start and
# docker-stops the named container if the battery falls below 20% while
# discharging, then retries the same year after power returns.
ab_docker_run() {
  local log="$1"
  local cname="$2"
  shift 2
  if [ "${1:-}" = "--" ]; then
    shift
  fi

  local attempt=1
  local rc=1
  local battery_flag docker_pid mon_pid
  battery_flag="$(mktemp)"
  rm -f "$battery_flag"

  while true; do
    ab_wait_for_power
    rm -f "$battery_flag"
    docker rm -f "$cname" >/dev/null 2>&1 || true

    docker run --name "$cname" "$@" >"$log" 2>&1 &
    docker_pid=$!

    (
      while kill -0 "$docker_pid" 2>/dev/null; do
        sleep "$AB_BATTERY_SLEEP"
        if ab_battery_blocked; then
          echo "[battery] stopping $cname (discharging and <${AB_BATTERY_PCT}%)" >>"$log"
          docker stop "$cname" >/dev/null 2>&1 || true
          : >"$battery_flag"
          break
        fi
      done
    ) &
    mon_pid=$!

    wait "$docker_pid"
    rc=$?
    kill "$mon_pid" >/dev/null 2>&1 || true
    wait "$mon_pid" 2>/dev/null || true
    docker rm -f "$cname" >/dev/null 2>&1 || true

    if [ -f "$battery_flag" ]; then
      echo "[retry] $cname stopped for low battery; will resume after power returns" >&2
      rm -f "$battery_flag"
      ab_wait_for_power
      continue
    fi

    if [ "$rc" -ne 0 ] && ab_log_is_network_error "$log" && [ "$attempt" -lt "$AB_RETRY_MAX" ]; then
      echo "[retry] network/markets error attempt ${attempt}/${AB_RETRY_MAX}; sleeping ${AB_RETRY_SLEEP}s" >&2
      attempt=$((attempt + 1))
      sleep "$AB_RETRY_SLEEP"
      continue
    fi

    rm -f "$battery_flag"
    return "$rc"
  done
}
