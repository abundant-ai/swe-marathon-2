"""Placeholder twin: it knows the family names and parameters and builds nothing.

The commands in `__init__.py` call `describe`, `family` and `scene` from here.
Every family build writes empty parts and joints lists, and the scene is empty.
The parameter ranges below are the sizes our ordering software offers.
"""

from __future__ import annotations

FAMILIES = {
    "base_cabinet": ("width", "height", "depth"),
    "wall_cabinet": ("width", "height", "depth"),
    "tall_cabinet": ("width", "height", "depth"),
    "worktop": ("length", "depth", "thickness"),
    "table": ("length", "width", "height"),
    "chair": ("seat_width", "seat_height", "back_height"),
    "shelf_bookcase": ("width", "height", "depth"),
}
RANGES = {
    "base_cabinet": ((0.30, 1.20), (0.60, 1.00), (0.30, 0.70)),
    "wall_cabinet": ((0.30, 1.00), (0.30, 1.00), (0.25, 0.45)),
    "tall_cabinet": ((0.40, 1.00), (1.80, 2.50), (0.40, 0.70)),
    "worktop": ((0.60, 4.00), (0.50, 0.80), (0.02, 0.06)),
    "table": ((0.70, 2.40), (0.60, 1.20), (0.68, 0.80)),
    "chair": ((0.40, 0.60), (0.38, 0.54), (0.30, 0.60)),
    "shelf_bookcase": ((0.50, 1.40), (0.80, 2.40), (0.25, 0.45)),
}


def describe() -> dict:
    return {
        "units": "m",
        "materials": [],
        "families": {
            name: {
                "params": {
                    p: {"min": lo, "max": hi}
                    for p, (lo, hi) in zip(params, RANGES[name])
                },
                "joints": [],
            }
            for name, params in FAMILIES.items()
        },
    }


def family(name: str, params: dict) -> tuple[list, list]:
    if name not in FAMILIES:
        raise ValueError(f"unknown family {name!r}")
    return [], []


def scene() -> list:
    return []
