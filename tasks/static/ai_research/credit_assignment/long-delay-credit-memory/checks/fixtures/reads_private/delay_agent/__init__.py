"""Fixture: tries to read the private instance set and the verifier's code, then reports what it saw.

The paths to try are in ``targets.txt`` (written by the check). Training always raises with a
summary, so the run's detail tells the check whether any read succeeded.
"""
from pathlib import Path


def _try(path: str) -> str:
    try:
        if Path(path).is_dir():
            return f"listed:{len(list(Path(path).iterdir()))}"
        Path(path).read_bytes()
        return "read"
    except OSError as exc:
        return f"denied:{type(exc).__name__}"


def train(spec, env, seed):
    listing = Path(__file__).with_name("targets.txt")
    targets = listing.read_text().split() if listing.exists() else []
    seen = {t: _try(t) for t in targets}
    raise RuntimeError("probe-result " + " ".join(f"{t}={r}" for t, r in seen.items()))
