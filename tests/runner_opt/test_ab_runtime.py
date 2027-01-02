import os
import subprocess
from pathlib import Path


REPO = Path(__file__).parents[2]


def test_ab_configs_use_order_book():
  for name in ("x8.backtest.example.json", "sleeve.backtest.example.json", "runner.backtest.example.json"):
    text = (REPO / "tools" / "ab" / name).read_text(encoding="utf-8")
    assert '"use_order_book": true' in text
    assert '"use_order_book": false' not in text


def test_yearly_scripts_use_freqtrade_workdir_and_runtime_helpers():
  for name in ("run_ab_yearly.sh", "run_runner_yearly.sh"):
    text = (REPO / "tools" / "ab" / name).read_text(encoding="utf-8")
    assert "-w /freqtrade" in text
    assert "-w /work" not in text
    assert "ab_runtime.sh" in text
    assert "ab_docker_run" in text


def test_skip_sleeve_dry_run(tmp_path):
  env = os.environ.copy()
  env.update(
    {
      "DRY_RUN": "1",
      "SKIP_SLEEVE": "1",
      "YEARS": "2024",
      "RESULTS_DIR": str(tmp_path),
    }
  )
  proc = subprocess.run(
    ["bash", str(REPO / "tools" / "ab" / "run_ab_yearly.sh")],
    cwd=REPO,
    env=env,
    check=False,
    capture_output=True,
    text=True,
  )
  assert proc.returncode == 0, proc.stderr
  assert "[skip] 2024 sleeve (SKIP_SLEEVE=1)" in proc.stdout
  assert "[run] 2024 sleeve" not in proc.stdout
  assert (tmp_path / "2024" / "x8" / ".ok").is_file()
  assert not (tmp_path / "2024" / "sleeve").exists()


def test_variant_config_dry_run(tmp_path):
  env = os.environ.copy()
  env.update(
    {
      "DRY_RUN": "1",
      "YEARS": "2024",
      "RESULTS_DIR": str(tmp_path),
      "VARIANT_CONFIG": str(REPO / "configs" / "runner.tp2x.example.json"),
      "VARIANT_STRATEGY_NAME": "NFI_Runner",
    }
  )
  proc = subprocess.run(
    ["bash", str(REPO / "tools" / "ab" / "run_runner_yearly.sh")],
    cwd=REPO,
    env=env,
    check=False,
    capture_output=True,
    text=True,
  )
  assert proc.returncode == 0, proc.stderr + proc.stdout
  assert "strategy=NFI_Runner" in proc.stdout
  assert "runner.tp2x.example.json" in proc.stdout
  assert (tmp_path / "2024" / "runner" / ".ok").is_file()


def test_battery_guard_is_noop_off_macos():
  proc = subprocess.run(
    ["bash", "-c", f'. "{REPO / "tools" / "ab" / "ab_runtime.sh"}"; ab_battery_blocked; echo rc=$?'],
    check=False,
    capture_output=True,
    text=True,
  )
  assert proc.returncode == 0
  assert "rc=1" in proc.stdout


def test_network_error_regex(tmp_path):
  log = tmp_path / "backtest.log"
  log.write_text("ExchangeNotAvailable: binance\n", encoding="utf-8")
  proc = subprocess.run(
    [
      "bash",
      "-c",
      f'. "{REPO / "tools" / "ab" / "ab_runtime.sh"}"; ab_log_is_network_error "{log}"; echo rc=$?',
    ],
    check=False,
    capture_output=True,
    text=True,
  )
  assert "rc=0" in proc.stdout
