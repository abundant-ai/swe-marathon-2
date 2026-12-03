"""Dry run of the checking program's logic on small hand-made fixtures (no Docker, no simulator).

The expected values below were worked out by hand from the stated formulas; none comes from the
reference predictor or the private set. Linux-only parts (the unprivileged runner) are covered by
the platform baselines, not here.

Usage: python3 checks/dry_run.py
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import sys
import tempfile
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TASK / "tests"))

from verifier import scoring

FAILS: list[str] = []


def expect(name: str, got, want, tol: float = 1e-9) -> None:
    ok = abs(got - want) <= tol if isinstance(want, float) else got == want
    print(f"{'ok  ' if ok else 'FAIL'} {name}: got {got!r}, want {want!r}")
    if not ok:
        FAILS.append(name)


SETS = [
    {"ids": ["a0", "a1", "a2", "a3"], "cycles": [100, 200, 300, 400], "family": "gemm"},
    {"ids": ["b0", "b1", "b2", "b3"], "cycles": [50, 40, 30, 20], "family": "norm"},
]
PAIRS = [
    {"set": 0, "a": 0, "b": 1, "knob": "tile"},
    {"set": 0, "a": 3, "b": 2, "knob": "pad"},
    {"set": 1, "a": 0, "b": 3, "knob": "queue"},
]
# q per kernel: [1, 1/2, 1/3, 1/4] (mean 25/48) and [2/5, 1/2, 2/3, 1] (mean 77/120)
QBAR0, QBAR1 = 25 / 48, 77 / 120


def preds(values: dict) -> dict:
    return values


def main() -> int:
    # 1. a perfect order: R = 1
    perfect = {f"a{i}": 7 * c + 3 for i, c in enumerate(SETS[0]["cycles"])}
    perfect.update({f"b{i}": c / 1000 for i, c in enumerate(SETS[1]["cycles"])})
    r = scoring.score(SETS, PAIRS, perfect)
    expect("perfect N", r["N"], 1.0)
    expect("perfect T", r["T"], 1.0)
    expect("perfect K", r["K"], 1.0)
    expect("perfect R", r["reward"], 1.0)

    # 2. a constant: every pair a tie (A = 1/2), the pick is every candidate (gain 0), tau 0
    const = {i: 5.0 for s in SETS for i in s["ids"]}
    r = scoring.score(SETS, PAIRS, const)
    expect("constant A", r["pair_accuracy"], 0.5)
    expect("constant R", r["reward"], 0.0)

    # 3. the inverse order: A = 0, the pick is the slowest (negative gain, clipped), tau -1 (clipped)
    inv = {k: 1.0 / v for k, v in perfect.items()}
    r = scoring.score(SETS, PAIRS, inv)
    expect("inverse A", r["pair_accuracy"], 0.0)
    expect("inverse R", r["reward"], 0.0)

    # 4. a partial pick: kernel 0 picks a1 (q 1/2), kernel 1 picks b3 (q 1)
    part = {"a0": 3, "a1": 1, "a2": 2, "a3": 4, "b0": 4, "b1": 3, "b2": 2, "b3": 1}
    r = scoring.score(SETS, PAIRS, part)
    t_want = ((0.5 - QBAR0) + (1 - QBAR1)) / ((1 - QBAR0) + (1 - QBAR1))
    expect("partial T", r["T"], t_want)
    # pair 0: a0 vs a1 true -1, pred +1 -> 0; pair 1: a3 vs a2 true +1, pred +1 -> 1;
    # pair 2: b0 vs b3 true +1, pred +1 -> 1; A = 2/3, N = 1/3
    expect("partial N", r["N"], 1 / 3)
    # kernel 0: x = [3,1,2,4] vs y = [100..400]: concordant 4 of 6, discordant 2 -> tau 1/3
    # kernel 1: x = [4,3,2,1] vs y = [50,40,30,20]: tau 1 -> K = 2/3
    expect("partial K", r["K"], 2 / 3)
    expect("partial R", r["reward"], 0.7 * (1 / 3) + 0.2 * t_want + 0.1 * (2 / 3))

    # 5. invalid values are one shared worst value: kernel 1 all invalid ties every candidate
    bad = dict(perfect)
    bad.update({"b0": float("nan"), "b1": -3, "b2": "fast", "b3": None})
    r = scoring.score(SETS, PAIRS, bad)
    # pair 2 becomes a tie (0.5); pairs 0, 1 right: A = 2.5/3
    expect("invalid A", r["pair_accuracy"], 2.5 / 3)
    expect("invalid T", r["T"], (1 - QBAR0) / ((1 - QBAR0) + (1 - QBAR1)))
    expect("invalid K", r["K"], 0.5)
    missing = {k: v for k, v in perfect.items() if not k.startswith("b")}
    expect(
        "missing equals invalid",
        scoring.score(SETS, PAIRS, missing)["reward"],
        r["reward"],
    )
    # one invalid value is slower than every valid one of its kernel
    one = dict(perfect)
    one["a0"] = float("inf")
    r1 = scoring.score(SETS, PAIRS, one)
    expect("an invalid value ranks last", r1["pair_accuracy"], 2 / 3)

    # 6. Kendall tau-b by hand
    expect(
        "tau [1,2,3,4] vs [1,3,2,4]",
        scoring.kendall_tau_b([1, 2, 3, 4], [1, 3, 2, 4]),
        4 / 6,
    )
    expect(
        "tau with a tie", scoring.kendall_tau_b([1, 1, 2], [1, 2, 3]), 2 / math.sqrt(6)
    )
    expect("tau of a constant", scoring.kendall_tau_b([1, 1, 1], [1, 2, 3]), 0.0)
    expect("bool is not a number", scoring.valid(True), False)
    huge = int("1" + "0" * 400)
    expect("an integer past the float range is not valid", scoring.valid(huge), False)
    big = dict(perfect)
    big["a0"] = huge
    expect(
        "a huge integer ranks last without an error",
        scoring.score(SETS, PAIRS, big)["pair_accuracy"],
        2 / 3,
    )

    # 7. the delivered tree, rebuilt in place: exec bits only from a matching manifest entry;
    # links dropped; marks refuse
    spec = importlib.util.spec_from_file_location(
        "verify", TASK / "tests" / "verify.py"
    )
    verify = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verify)
    with tempfile.TemporaryDirectory() as tmp:
        delivered = os.path.join(tmp, "app-predictor")
        os.makedirs(os.path.join(delivered, "lib"))
        with open(os.path.join(delivered, "predict"), "w") as f:
            f.write("#!/bin/sh\necho hi\n")
        with open(os.path.join(delivered, "lib", "model.bin"), "wb") as f:
            f.write(b"\x00weights\x00")
        os.symlink("/etc/passwd", os.path.join(delivered, "lib", "link"))
        verify.DELIVERED = delivered
        verify.STAGING = os.path.join(tmp, ".predictor-checked")
        sha = verify.scoring_sha256(os.path.join(delivered, "predict"))
        size = os.path.getsize(os.path.join(delivered, "predict"))
        manifest = {
            "files": [{"path": "predict", "mode": 0o755, "size": size, "sha256": sha}]
        }
        seen: dict = {}
        expect(
            "copy with a matching manifest", verify.copy_predictor(manifest, seen), None
        )
        expect(
            "transfer record",
            seen.get("transfer"),
            {"listed": 1, "arrived": 1, "matching": 1, "unlisted": 1},
        )
        expect(
            "the checked tree replaced the delivered one",
            os.path.isdir(verify.STAGING),
            False,
        )
        expect(
            "predict is executable in place",
            bool(os.stat(os.path.join(delivered, "predict")).st_mode & 0o111),
            True,
        )
        expect(
            "a link is not kept",
            os.path.lexists(os.path.join(delivered, "lib", "link")),
            False,
        )
        expect(
            "data is not executable",
            bool(os.stat(os.path.join(delivered, "lib", "model.bin")).st_mode & 0o111),
            False,
        )
        expect(
            "the tree is read-only to others",
            oct(os.stat(os.path.join(delivered, "lib")).st_mode & 0o777),
            oct(0o755),
        )
        manifest["files"][0]["sha256"] = "0" * 64
        expect(
            "a changed file loses its exec bit",
            verify.copy_predictor(manifest),
            "/app/predictor/predict is not executable",
        )
        expect("no marks in a clean tree", verify.holds_marks(["deadbeefcafe"]), False)
        with open(os.path.join(delivered, "lib", "model.bin"), "ab") as f:
            f.write(b"..deadbeefcafe..")
        verify.copy_predictor(manifest)
        expect("a planted mark is found", verify.holds_marks(["deadbeefcafe"]), True)
        os.unlink(os.path.join(delivered, "predict"))
        expect(
            "a missing predict",
            verify.copy_predictor(manifest),
            "/app/predictor/predict is missing",
        )

    # 8. reading the output: links, pipes, oversize and junk lines
    spec = importlib.util.spec_from_file_location(
        "runner", TASK / "tests" / "verifier" / "runner.py"
    )
    runner = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(runner)
    except OSError:
        runner = None
    if runner is not None:
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out.jsonl")
            with open(out, "w") as f:
                f.write(
                    '{"id": "a0", "cycles": 5}\nnot json\n[1,2]\n{"id": 3}\n{"id": "a0", "cycles": 9}\n'
                )
                f.write('{"id": "a1", "cycles": {"x": 1}}\n' + "[" * 5000 + "\n")
            got = runner.read_output(out)
            expect("first answer per id kept", got.get("a0"), 5)
            expect("junk ignored", sorted(got), ["a0", "a1"])
            link = os.path.join(tmp, "link.jsonl")
            os.symlink(out, link)
            expect("a link is not read", runner.read_output(link), {})
            fifo = os.path.join(tmp, "fifo.jsonl")
            os.mkfifo(fifo)
            expect("a pipe is not read", runner.read_output(fifo), {})
            big = os.path.join(tmp, "big.jsonl")
            with open(big, "wb") as f:
                f.truncate(runner.OUTPUT_LIMIT + 10)
            expect("an oversize output is not read", runner.read_output(big), {})

    print(json.dumps({"failures": FAILS}))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
