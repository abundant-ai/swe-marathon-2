"""Interruptible comparison worker process for deadline-bounded grading."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from .compare import compare_output_file


def main() -> int:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            rem_s = req.get("rem_s")
            deadline = (time.monotonic() + float(rem_s)) if rem_s is not None else None
            ok, why = compare_output_file(
                req["rel"],
                Path(req["ref_path"]),
                Path(req["sub_path"]),
                Path(req["gold_cli"]),
                tuple(req.get("ref_prefixes", ())),
                tuple(req.get("sub_prefixes", ())),
                is_gui=bool(req.get("is_gui", False)),
                allow_errors=bool(req.get("allow_errors", False)),
                deadline=deadline,
            )
            resp = {"ok": bool(ok), "why": str(why)}
        except Exception as exc:  # pragma: no cover - defensive worker guard
            resp = {"ok": False, "why": f"worker_error:{type(exc).__name__}:{exc}"}
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
