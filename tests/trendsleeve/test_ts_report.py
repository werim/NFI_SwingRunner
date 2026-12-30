import json
from pathlib import Path

from tools.ab.report import main


def _trade(profit_abs, profit_ratio, close_date, funding=0.0, reason="roi"):
  return {
    "pair": "ETH/USDT:USDT",
    "profit_abs": profit_abs,
    "profit_ratio": profit_ratio,
    "close_date": close_date,
    "open_date": close_date,
    "funding_fees": funding,
    "exit_reason": reason,
  }


def _write_result(directory: Path, trades, profit_total, max_dd, start=10000.0):
  directory.mkdir(parents=True, exist_ok=True)
  payload = {
    "strategy": {
      "Demo": {
        "trades": trades,
        "starting_balance": start,
        "profit_total": profit_total,
        "profit_total_abs": sum(t["profit_abs"] for t in trades),
        "max_drawdown_account": max_dd,
      }
    }
  }
  (directory / "backtest.json").write_text(json.dumps(payload), encoding="utf-8")


def _write_year(root: Path, year: str, x8_profit, sleeve_profit, lookahead_bias=False, wallet=10000.0):
  year_dir = root / year
  x8_abs = x8_profit * wallet
  sleeve_abs = sleeve_profit * wallet
  x8_trades = [
    _trade(x8_abs / 2.0, x8_profit / 2.0, f"{year}-06-01 00:00:00", funding=-10.0),
    _trade(x8_abs / 2.0, x8_profit / 2.0, f"{year}-09-01 00:00:00", funding=-5.0),
  ]
  sleeve_trades = [
    _trade(sleeve_abs * 0.8, sleeve_profit, f"{year}-07-01 00:00:00", funding=-4.0),
    _trade(sleeve_abs * 0.2, sleeve_profit / 4.0, f"{year}-11-01 00:00:00", funding=-1.0),
  ]
  _write_result(year_dir / "x8", x8_trades, x8_profit, 0.20)
  _write_result(year_dir / "sleeve", sleeve_trades, sleeve_profit, 0.10)
  look = year_dir / "lookahead"
  look.mkdir(parents=True, exist_ok=True)
  flag = "True" if lookahead_bias else "False"
  (look / "lookahead.csv").write_text(
    "filename,strategy,has_bias,total_signals,biased_entry_signals,biased_exit_signals,biased_indicators\n"
    f"NFI_TrendSleeve.py,NFI_TrendSleeve,{flag},12,0,0,\n",
    encoding="utf-8",
  )
  (look / "rc").write_text("0\n", encoding="utf-8")
  (year_dir / "btc_buyhold.json").write_text(
    json.dumps({"net_profit_pct": 12.0, "max_dd_pct": 25.0, "profit_abs": 1200.0, "start": 10000.0}),
    encoding="utf-8",
  )


def test_report_prints_year_tables_and_pass(tmp_path, capsys):
  # Sleeve beats X8 in 2023-2026; 2022 is a miss. OOS 2026 beats. 4/5 years.
  _write_year(tmp_path, "2022", x8_profit=0.20, sleeve_profit=0.10)
  _write_year(tmp_path, "2023", x8_profit=0.10, sleeve_profit=0.25)
  _write_year(tmp_path, "2024", x8_profit=0.10, sleeve_profit=0.25)
  _write_year(tmp_path, "2025", x8_profit=0.10, sleeve_profit=0.25)
  _write_year(tmp_path, "2026", x8_profit=0.10, sleeve_profit=0.25)
  rc = main(["--results-dir", str(tmp_path), "--bootstrap-samples", "200"])
  out = capsys.readouterr().out
  assert "=== 2023 ===" in out
  assert "=== total ===" in out
  assert "combined" in out
  assert "btc" in out
  assert "OVERALL=PASS" in out
  assert rc == 0


def test_report_fails_on_lookahead_bias(tmp_path, capsys):
  for year in ("2022", "2023", "2024", "2025", "2026"):
    _write_year(tmp_path, year, x8_profit=0.10, sleeve_profit=0.25, lookahead_bias=(year == "2024"))
  rc = main(["--results-dir", str(tmp_path), "--bootstrap-samples", "200"])
  out = capsys.readouterr().out
  assert "lookahead=BIAS" in out
  assert "OVERALL=FAIL" in out
  assert rc == 1


def test_combined_scales_pnl_by_stake_split(tmp_path, capsys):
  for year in ("2022", "2023", "2024", "2025", "2026"):
    _write_year(tmp_path, year, x8_profit=0.10, sleeve_profit=0.30)
  rc = main(
    [
      "--results-dir",
      str(tmp_path),
      "--x8-weight",
      "0.7",
      "--sleeve-weight",
      "0.3",
      "--bootstrap-samples",
      "100",
    ]
  )
  out = capsys.readouterr().out
  assert "split x8=0.70 sleeve=0.30" in out
  # Combined net% = 0.7*10 + 0.3*30 = 16.00
  assert "16.00" in out
  assert rc in (0, 1)
