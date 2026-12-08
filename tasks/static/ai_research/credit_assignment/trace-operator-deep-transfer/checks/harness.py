"""Build verifier contexts for author checks, with small case sets, run as the current user."""

from __future__ import annotations

import atexit
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "checks" / "fixtures"
ORACLE = ROOT / "solution" / "app"
for path in (str(ROOT / "tests"), str(ROOT / "common")):
    if path not in sys.path:
        sys.path.insert(0, path)

SMALL_SAFETY = [
    {"name": "plain-layered", "kind": "layered", "tier": "plain", "seed": 11,
     "params": {"actions": 3, "width": 2, "depth": 3, "gamma": 0.97}},
    {"name": "disguised-layered", "kind": "layered", "tier": "disguised", "seed": 12,
     "params": {"actions": 3, "width": 2, "depth": 3, "gamma": 0.99, "channels": 6}},
]


def context(app: Path, *, safety: list[dict] | None = None, tabular: list[dict] | None = None,
            references: dict | None = None, scratch: Path | None = None):
    """A context for ``app`` with the given cases and the repository's configuration; judges off."""
    from verifier.config import load_config
    from verifier.contracts import VerificationContext

    scoring, limits, judge = load_config()
    if scratch is None:
        scratch = Path(tempfile.mkdtemp(prefix="op-checks-"))
        atexit.register(shutil.rmtree, scratch, True)
    output = scratch / "out"
    output.mkdir(exist_ok=True)
    cases = {"salt": 1, "profile": "checks", "safety": SMALL_SAFETY if safety is None else safety,
             "tabular": tabular or [], "deep": {"standard": [], "delay": [], "timing": None}}
    return VerificationContext(app=app, library=ROOT / "common", worker=ROOT / "tests" / "verifier" / "worker.py",
                               output=output, scratch=scratch, sandbox_users=(), runtime_python=Path(sys.executable),
                               limits=limits, scoring=scoring, judge=judge, cases=cases,
                               references=references or {"tabular": {}, "deep": {}}, salt=1, judges_enabled=False)


def run(app: Path, names: tuple[str, ...] = ("contract", "safety"), **kwargs):
    """Run the named registered checks (in registry order) on ``app``."""
    from verifier.registry import CHECKS
    from verifier.runner import run_checks

    ctx = context(app, **kwargs)
    chosen = [c for c in CHECKS if c.name in names]
    return run_checks(ctx, chosen)
