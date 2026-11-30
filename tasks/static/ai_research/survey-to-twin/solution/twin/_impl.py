"""Reference twin: the family template and the surveyed kitchen's layout.

The `_maker` module next to this file holds the family construction grammar;
its numbers, switch thresholds and hinge side come from `_params.json`, and
`_scene.json` lists the placed units of the client's room. infer.install writes
both files from the survey measurements.
"""

from __future__ import annotations

import json
import os

from . import _maker

# the same ranges as the placeholder twin
RANGES = {
    "base_cabinet": ((0.30, 1.20), (0.60, 1.00), (0.30, 0.70)),
    "wall_cabinet": ((0.30, 1.00), (0.30, 1.00), (0.25, 0.45)),
    "tall_cabinet": ((0.40, 1.00), (1.80, 2.50), (0.40, 0.70)),
    "worktop": ((0.60, 4.00), (0.50, 0.80), (0.02, 0.06)),
    "table": ((0.70, 2.40), (0.60, 1.20), (0.68, 0.80)),
    "chair": ((0.40, 0.60), (0.38, 0.54), (0.30, 0.60)),
    "shelf_bookcase": ((0.50, 1.40), (0.80, 2.40), (0.25, 0.45)),
}
JOINT_TYPES = {
    "base_cabinet": ["revolute", "prismatic"],
    "wall_cabinet": ["revolute"],
    "tall_cabinet": ["revolute"],
}


def describe() -> dict:
    materials = {
        m
        for fam, mats in _maker.DEFAULT_MATERIALS.items()
        if fam in _maker.FAMILIES
        for m in mats.values()
    }
    return {
        "units": "m",
        "materials": sorted(materials),
        "families": {
            name: {
                "params": {
                    p: {"min": lo, "max": hi}
                    for p, (lo, hi) in zip(params, RANGES[name])
                },
                "joints": JOINT_TYPES.get(name, []),
            }
            for name, params in _maker.FAMILIES.items()
        },
    }


def family(name: str, params: dict) -> tuple[list, list]:
    if name not in _maker.FAMILIES:
        raise ValueError(f"unknown family {name!r}")
    return _maker.build(name, params)


def scene() -> list:
    with open(os.path.join(os.path.dirname(__file__), "_scene.json")) as fh:
        return json.load(fh)
