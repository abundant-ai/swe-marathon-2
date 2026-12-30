#!/usr/bin/env python3
"""Generate the Godot 4.8-stable black-box case suite (JSON manifest + files).

Usage:
    python3 scripts/harvest/gen_cases.py --out <out_dir> [--godot-src /src/godot]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from cases_core import build_core_cases
from cases_editor import build_editor_cases
from cases_extra import build_extra_cases
from cases_media import build_media_cases
from cases_round2 import build_round2_cases
from cases_round3 import build_round3_cases
from cases_round4_engine import build_round4_engine_cases
from cases_round4_shaders_gui import build_round4_shaders_gui_cases
from cases_round5_interop import build_round5_interop_cases
from cases_sim import build_sim_cases


def build_upstream_gdscript_cases(godot_src: pathlib.Path) -> list[dict]:
    """Wrap runnable black-box tests from modules/gdscript/tests/scripts/."""
    scripts_root = godot_src / "modules/gdscript/tests/scripts"
    if not scripts_root.is_dir():
        return []
    cases = []
    cats = [
        ("gdscript_runtime", ["runtime/features", "runtime/errors"]),
        ("gdscript_parser", ["parser/features", "parser/errors", "parser/warnings"]),
        ("gdscript_analyzer", ["analyzer/features", "analyzer/errors", "analyzer/warnings"]),
    ]
    for family, subdirs in cats:
        for sub in subdirs:
            d = scripts_root / sub
            if not d.is_dir():
                continue
            for gd in sorted(d.glob("*.gd")):
                if gd.name.endswith(".notest.gd"):
                    continue
                txt = gd.read_text(errors="ignore")
                if re.search(r"\bTest[A-Z]\w+", txt):
                    continue
                if sub.endswith("/features") and "print" not in txt:
                    continue
                rel = f"{sub}/{gd.name}"
                cases.append({
                    "id": f"{family}/{sub.replace('/', '_')}_{gd.stem}",
                    "family": family,
                    "mode": "gdsuite",
                    "script_rel": rel,
                })
    return cases


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, type=pathlib.Path)
    ap.add_argument("--godot-src", type=pathlib.Path, default=None)
    args = ap.parse_args()

    cases: list[dict] = []
    if args.godot_src:
        cases.extend(build_upstream_gdscript_cases(args.godot_src))
    cases.extend(build_core_cases())
    cases.extend(build_sim_cases())
    cases.extend(build_media_cases())
    cases.extend(build_extra_cases())
    cases.extend(build_round2_cases())
    cases.extend(build_round3_cases())
    cases.extend(build_round4_shaders_gui_cases())
    cases.extend(build_round4_engine_cases())
    cases.extend(build_round5_interop_cases())
    cases.extend(build_editor_cases())

    # Apply realistic physical tolerances for multi-tick 2D/3D physics simulation trajectories
    # and explicit expected exit codes for every custom harvest case
    neg_ids = {"cli/check_only_syntax_error"}
    for c in cases:
        if c["family"] in ("physics_2d", "physics_3d"):
            c.setdefault("rel_tol", 0.05)
            c.setdefault("abs_tol", 0.15)
        if c.get("mode") != "gdsuite":
            c.setdefault("expect_rc", "nonzero" if c["id"] in neg_ids else 0)

    args.out.mkdir(parents=True, exist_ok=True)
    manifest_path = args.out / "cases.json"
    manifest_path.write_text(json.dumps({"cases": cases}, indent=2))

    by_fam: dict[str, int] = {}
    for c in cases:
        by_fam[c["family"]] = by_fam.get(c["family"], 0) + 1
    print(f"Wrote {len(cases)} cases to {manifest_path}:")
    for k, v in sorted(by_fam.items()):
        print(f"  {k:24s} {v:4d}")


if __name__ == "__main__":
    main()
