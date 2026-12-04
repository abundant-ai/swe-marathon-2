"""Run the scoped Oddish CLI using only its project credential.

The wrapper is shared by the harness optimization tasks; see commons/oddish_cli.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "commons"))
from oddish_cli import run

if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1:]))
