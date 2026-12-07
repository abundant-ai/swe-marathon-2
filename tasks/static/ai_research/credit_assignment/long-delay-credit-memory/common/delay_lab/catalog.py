"""Public instances, named ``<family>/<parameters>``.

Every public instance has a fixed encoding seed derived from its name, so
results on it can be reproduced. Build other instances with
``Instance.create`` for your own experiments.
"""

from __future__ import annotations

import zlib
from functools import cache

from delay_lab.families import ActiveTMaze, CausalSwitch, DelayedTMaze, Family, KeyDoor, PassiveTMaze
from delay_lab.instance import Instance

TMAZE_LENGTHS = (10, 25, 50, 100, 250, 500, 1000, 1500)
CREDIT_LENGTHS = (10, 100, 250, 500, 1000, 2000)


def _families() -> dict[str, Family]:
    out: dict[str, Family] = {}
    for n in TMAZE_LENGTHS:
        out[f"passive_tmaze/L{n}"] = PassiveTMaze(n)
        out[f"active_tmaze/L{n}"] = ActiveTMaze(n, shaping=True)
    for n in (10, 50, 250, 1000):
        out[f"active_tmaze/L{n}-noshaping"] = ActiveTMaze(n, shaping=False)
    for c in CREDIT_LENGTHS:
        for sigma in (0.0, 0.5, 1.0):
            out[f"delayed_tmaze/m5-c{c}-marked-s{sigma:g}"] = DelayedTMaze(5, c, True, sigma)
        for m in (10, 100, 250, 1000):
            out[f"delayed_tmaze/m{m}-c{c}-s0.5"] = DelayedTMaze(m, c, False, 0.5)
        d = max(c - 2, 0)
        for visible in (True, False):
            tag = "visible" if visible else "unseen"
            out[f"key_door/d{d}-scale1-{tag}"] = KeyDoor(d, 1.0, visible)
        for k in (2, 4, 8):
            out[f"causal_switch/k{k}-d{c - 1}-s1"] = CausalSwitch(k, c - 1, c - 1, 1.0, 1, causal=k // 2)
    for scale in (0.0, 2.0):
        for visible in (True, False):
            tag = "visible" if visible else "unseen"
            out[f"key_door/d498-scale{scale:g}-{tag}"] = KeyDoor(498, scale, visible)
    out["causal_switch/k4-d500to1000-s1"] = CausalSwitch(4, 500, 1000, 1.0, 1, causal=1)
    out["causal_switch/k4-d1000to1999-s1"] = CausalSwitch(4, 1000, 1999, 1.0, 1, causal=3)
    out["causal_switch/k4-d1999-s1-split4"] = CausalSwitch(4, 1999, 1999, 1.0, 4, causal=2)
    out["causal_switch/k8-d1999-s2"] = CausalSwitch(8, 1999, 1999, 2.0, 1, causal=5)
    return out


@cache
def public_instances() -> dict[str, Instance]:
    """Every public instance by name."""
    return {name: Instance.create(family, zlib.crc32(name.encode()), name=name)
            for name, family in _families().items()}


def get(name: str) -> Instance:
    """The public instance called ``name``.

    Raises:
        KeyError: No public instance has that name.
    """
    return public_instances()[name]
