#!/usr/bin/env python3
"""Generate per-trial randomized SolidCraft .sc starter projects for CUA sessions.

When `gold_cli` is passed (runtime), saves real `.sc` containers via gold `solidcraft-cli`.
When omitted (local `cua-verify lint`), writes `params.json` with deterministic sample values.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
from pathlib import Path


def _build_sc(gold_cli: Path | None, steps: list[dict], out_sc: Path) -> None:
    out_sc.parent.mkdir(parents=True, exist_ok=True)
    if gold_cli is None or not gold_cli.exists():
        out_sc.write_text(json.dumps(steps, indent=2), encoding="utf-8")
        return
    env = {**os.environ, "HOME": "/tmp/cua-make-home"}
    os.makedirs("/tmp/cua-make-home", exist_ok=True)
    p = subprocess.run(
        [str(gold_cli), "run", "-", "--save", str(out_sc)],
        input=json.dumps(steps).encode("utf-8"),
        capture_output=True,
        env=env,
        timeout=90,
        check=False,
    )
    if p.returncode != 0:
        raise RuntimeError(f"failed to create {out_sc}: {p.stderr.decode(errors='replace')[:300]}")


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(f"Usage: {sys.argv[0]} <out_dir> [gold_cli]")
    out = Path(sys.argv[1])
    gold_cli = Path(sys.argv[2]) if len(sys.argv) >= 3 else None
    out.mkdir(parents=True, exist_ok=True)

    rng = random.SystemRandom()
    plate_len = rng.choice([70, 80, 90, 100])
    new_len = plate_len + rng.choice([20, 30, 40])
    box_len = rng.choice([40, 50, 60])
    box_wid = rng.choice([25, 30, 35])
    box_ht = rng.choice([15, 20, 25])

    # 1. Blank design
    _build_sc(gold_cli, [], out / "part_blank/design.sc")

    # 2. Parametric plate with user parameter `plate_len`
    _build_sc(
        gold_cli,
        [
            {"command": "parameters.add", "params": {"name": "plate_len", "expression": f"{plate_len} mm"}},
            {"command": "parameters.add", "params": {"name": "plate_wid", "expression": "50 mm"}},
            {"command": "solid.box", "params": {"length": "plate_len", "width": "plate_wid", "height": 15}},
            {"command": "solid.hole", "params": {"position": [20, 25, 15], "direction": [0, 0, -1], "diameter": 10, "type": "simple"}},
        ],
        out / "part_param/design.sc",
    )

    # 3. Multi-feature part for fillet/shell/timeline rollback
    _build_sc(
        gold_cli,
        [
            {"command": "solid.box", "params": {"length": 60, "width": 40, "height": 25}},
            {"command": "solid.cylinder", "params": {"radius": 10, "height": 15, "base": [30, 20, 25], "operation": "join"}},
            {"command": "solid.hole", "params": {"position": [30, 20, 40], "direction": [0, 0, -1], "diameter": 8, "type": "simple"}},
        ],
        out / "part_fillet/design.sc",
    )

    # 4. Sheet metal base flange
    _build_sc(
        gold_cli,
        [
            {"command": "sketch.create", "params": {"plane": "XY"}},
            {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [90, 50]}},
            {"command": "sketch.finish", "params": {}},
            {"command": "sheet.flange", "params": {"sketch": 1}},
        ],
        out / "part_sheet/design.sc",
    )

    # 5. Two-component assembly
    _build_sc(
        gold_cli,
        [
            {"command": "component.create", "params": {"name": "BaseHousing"}},
            {"command": "solid.box", "params": {"length": 70, "width": 45, "height": 20}},
            {"command": "component.activate", "params": {"component": "root"}},
            {"command": "component.create", "params": {"name": "TopCover"}},
            {"command": "solid.box", "params": {"length": 70, "width": 45, "height": 6, "corner": [0, 0, 20]}},
            {"command": "component.activate", "params": {"component": "root"}},
        ],
        out / "part_assembly/design.sc",
    )

    params = {
        "plate_len": str(plate_len),
        "new_len": str(new_len),
        "box_len": str(box_len),
        "box_wid": str(box_wid),
        "box_ht": str(box_ht),
    }
    (out / "params.json").write_text(json.dumps(params, indent=2), encoding="utf-8")
    print(f"Generated CUA projects in {out}: {params}")


if __name__ == "__main__":
    main()
