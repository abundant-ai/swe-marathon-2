"""Describe a recording of the private cases, for metrics.json.

- The cases kept, by kind and by area; the ones left out, by reason: a run took more than the
  recorder's margin, did not finish the same way twice or perturbed, crashed, answered otherwise
  than the digest each case carries, or the recorder's selection dropped them (recorder.select).
- How long the kept cases' runs took, and how many runs were retried.
- The recording program (`--build`: its sha256, the release archive's, its version and the spec
  it implements), the build host, the recording's wall time and the sha256 of the kept ids, so
  that two builds can be compared.

usage: python3 recording.py <all cases.json> <kept cases.json> <expected.json> <report.json> <out.json> [--build <build.txt>]
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path


def describe(cases: list[dict], kept: list[dict], expected: dict, report: dict) -> dict:
    """The recording's description, from the generated cases, the kept cases, their answers and
    the recorder's report."""
    kind = {case["id"]: case.get("kind", "?") for case in cases}
    seconds = sorted(max(report["seconds"][case["id"]]) for case in kept)
    by_kind = lambda ids: dict(sorted(Counter(kind[i] for i in ids).items()))
    return {
        "cases_recorded": len(cases),
        "cases_kept": len(kept),
        "kinds_kept": by_kind(case["id"] for case in kept),
        "areas_kept": dict(
            sorted(Counter(case.get("area", "cli") for case in kept).items())
        ),
        "keep_seconds": report["keep_seconds"],
        "keep_cpu": report.get("keep_cpu"),
        "dropped_slow": by_kind(report["slow"]),
        "dropped_unsteady": by_kind(report["unsteady"]),
        "dropped_crashed": by_kind(report.get("crashed", [])),
        "dropped_differs": by_kind(report.get("differs", [])),
        "dropped_perturbed": by_kind(report.get("perturbed", [])),
        "runs_retried": len(report.get("retried", [])),
        "dropped_output_limit": by_kind(report.get("output_limit", [])),
        "dropped_memory_limit": by_kind(report.get("memory_limit", [])),
        "dropped_disk_limit": by_kind(report.get("disk_limit", [])),
        "dropped": {
            reason: by_kind(ids)
            for reason, ids in sorted(report.get("dropped", {}).items())
        },
        "options": dict(
            sorted(
                Counter(
                    arg for case in kept for arg in case["argv"] if arg.startswith("--")
                ).items()
            )
        ),
        "stdin_cases": sum(1 for case in kept if not case["files"]),
        "host": report.get("host", {}),
        "wall_seconds": report.get("wall_seconds"),
        "kept_ids_sha256": report.get("kept_ids_sha256"),
        "kept_seconds_max": seconds[-1] if seconds else 0.0,
        "kept_seconds_p99": seconds[int(0.99 * (len(seconds) - 1))] if seconds else 0.0,
        "kept_seconds_total": round(sum(seconds), 3),
        "empty_stdout_by_exit": dict(
            sorted(
                Counter(
                    str(expected[case["id"]]["exit"])
                    for case in kept
                    if expected[case["id"]]["stdout"] == ""
                ).items()
            )
        ),
    }


def main() -> None:
    args = sys.argv[1:]
    build = None
    if "--build" in args:
        at = args.index("--build")
        build = dict(
            line.split(" ", 1)
            for line in Path(args[at + 1]).read_text(encoding="utf-8").splitlines()
            if " " in line
        )
        del args[at : at + 2]
    cases, kept = (
        json.loads(Path(path).read_text(encoding="utf-8"))["cases"]
        for path in args[0:2]
    )
    expected, report = (
        json.loads(Path(path).read_text(encoding="utf-8")) for path in args[2:4]
    )
    described = describe(cases, kept, expected, report)
    if build is not None:
        described["build"] = build
    Path(args[4]).write_text(json.dumps(described, indent=1, sort_keys=True) + "\n")
    print(json.dumps(described, sort_keys=True))


if __name__ == "__main__":
    main()
