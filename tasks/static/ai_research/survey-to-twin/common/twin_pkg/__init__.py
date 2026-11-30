"""Parametric twin: the Python API. `python -m twin` (see __main__.py) mirrors it.

    describe() -> dict
    build_family(name, params, out_dir) -> writes out_dir/parts.json and out_dir/joints.json
    build(out_dir) -> writes out_dir/scene.json

The family geometry and the surveyed scene come from the `_impl` module next to
this file. The CLI and the Python calls write identical files. An unknown family
name or a missing or non-numeric parameter raises ValueError.
"""

from __future__ import annotations

import json
import math
import os

from . import _impl


def describe() -> dict:
    return _impl.describe()


def build_family(name: str, params: dict, out_dir: str) -> None:
    parts, joints = _impl.family(name, _check_params(name, params))
    _dump(out_dir, "parts.json", parts)
    _dump(out_dir, "joints.json", joints)


def build(out_dir: str) -> None:
    _dump(out_dir, "scene.json", {"items": _impl.scene()})


def _check_params(name: str, params) -> dict[str, float]:
    """The family's parameters as floats, in describe() order; ValueError otherwise."""
    families = describe()["families"]
    if name not in families:
        raise ValueError(f"unknown family {name!r}")
    is_object = isinstance(params, dict)
    if not is_object:
        raise ValueError("the parameters must be a JSON object")
    clean = {}
    for key in families[name]["params"]:
        value = params.get(key)
        is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
        if not is_number:
            msg = f"{name}: parameter {key!r} is missing or not a number"
            raise ValueError(msg)
        if not math.isfinite(value):
            raise ValueError(f"{name}: parameter {key!r} is not finite")
        clean[key] = float(value)
    return clean


def _dump(out_dir: str, name: str, obj) -> None:
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, name), "w") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True)
        fh.write("\n")
