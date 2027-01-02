import hashlib
from pathlib import Path

from NFI_Runner import NFI_Runner
from NostalgiaForInfinityX8 import NostalgiaForInfinityX8


X8_PATH = Path(__file__).parents[2] / "NostalgiaForInfinityX8.py"


def test_x8_file_stays_byte_identical():
  digest = hashlib.sha256(X8_PATH.read_bytes()).hexdigest()
  assert digest == "c0345ff88a57187ee96a9f01409f4f5843e4398b5cc721ff8dd1d1293c4b353e"


def test_runner_inherits_confirm_trade_exit():
  assert NFI_Runner.confirm_trade_exit is NostalgiaForInfinityX8.confirm_trade_exit
  source = X8_PATH.read_text()
  confirm = source[source.index("def confirm_trade_exit") : source.index("def check_entry_timeout")]
  assert "stop_loss" in confirm
  assert "runner_cost_stop" not in confirm
