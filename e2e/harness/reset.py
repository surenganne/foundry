"""Reset backend state to the synthetic seed. Goldens must not depend on scenario order, so tests reset first.

Set E2E_NO_RESET=1 to skip (e.g. when pointing at a stack you do not control).
"""
import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "reset.sh"


def reset() -> None:
    if os.environ.get("E2E_NO_RESET") == "1" or not SCRIPT.exists():
        return
    subprocess.run([str(SCRIPT)], check=True, capture_output=True, text=True)
