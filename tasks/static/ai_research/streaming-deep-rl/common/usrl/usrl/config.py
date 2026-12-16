"""Method presets (YAML) and command-line overrides.

A preset file looks like::

    agent: q_lambda            # registered agent name
    module: my_method.py       # optional: code to import first (see ``import_method``)
    source: "..."              # where the hyperparameters come from
    common:                    # agent config shared by all suites
      optimizer: sgd
      ...
    suites:                    # per-suite overrides
      minatar:
        agent: {arch: minatar_cnn, hidden: [128]}
        env: {}                # kwargs for make_device_env
        total_steps: 5000000

Presets live in ``configs/methods/<name>.yaml``; a bare name resolves there, anything
with a suffix is read as a path.
"""

from __future__ import annotations

import copy
import importlib
import importlib.util
import re
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
METHODS_DIR = REPO_ROOT / "configs" / "methods"


def deep_update(base: dict, upd: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (upd or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_update(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_preset(name_or_path: str) -> dict:
    p = Path(name_or_path)
    if not p.suffix:
        p = METHODS_DIR / f"{name_or_path}.yaml"
    with open(p) as f:
        preset = yaml.load(f, Loader=_Loader)
    preset.setdefault("name", p.stem)
    module = preset.get("module")
    if module and str(module).endswith(".py"):   # a file path is relative to the preset
        preset["module"] = str((p.parent / module).resolve())
    return preset


def import_method(preset: dict):
    """Import the code a preset needs before its agent is built.

    The optional top-level ``module`` key names a Python module that registers what the
    preset refers to: an agent (``register_agent``), operator stages or presets
    (core/operator.py), backups (core/signals.py).  It is either a dotted module name
    importable from ``sys.path`` or a path to a ``.py`` file, relative to the preset
    file.  The module is imported once per process; presets without the key need
    nothing beyond the built-in agents."""
    module = preset.get("module")
    if not module:
        return
    if not str(module).endswith(".py"):
        importlib.import_module(module)
        return
    name = "usrl_method_" + re.sub(r"\W", "_", module)
    if name in sys.modules:
        return
    spec = importlib.util.spec_from_file_location(name, module)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod   # registered first, so classes defined in it can be pickled
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        del sys.modules[name]
        raise


def resolve(preset: dict, suite: str, env_id: str | None = None) -> dict:
    """Return {agent, agent_cfg, env_kwargs, total_steps} for a suite.

    A suite may hold per-environment settings under ``envs: {<env_id>: {agent: ...,
    env: ..., total_steps: ...}}`` (per-task hyperparameters);
    they are applied on top of the suite settings when ``env_id`` matches."""
    suites = preset.get("suites", {})
    if suite not in suites:
        raise KeyError(f"preset {preset['name']!r} has no settings for suite {suite!r} (has: {sorted(suites)})")
    s = suites[suite] or {}
    e = (s.get("envs") or {}).get(env_id) or {} if env_id else {}
    return {
        "agent": s.get("agent_name", preset["agent"]),
        "agent_cfg": deep_update(deep_update(preset.get("common", {}), s.get("agent", {})), e.get("agent", {})),
        "env_kwargs": dict(s.get("env", {})) | dict(e.get("env", {})),
        "total_steps": e.get("total_steps", s.get("total_steps")),
        "x64": bool(e.get("x64", s.get("x64", preset.get("x64", False)))),
    }


class _Loader(yaml.SafeLoader):
    """SafeLoader that also reads ``1e-5`` / ``3E4`` (no decimal point) as floats.
    YAML 1.1 treats them as strings; quoted scalars are still strings."""


_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(r"""^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+]?[0-9]+)?
    |[-+]?(?:[0-9][0-9_]*)(?:[eE][-+]?[0-9]+)
    |\.[0-9_]+(?:[eE][-+][0-9]+)?
    |[-+]?\.(?:inf|Inf|INF)
    |\.(?:nan|NaN|NAN))$""", re.VERBOSE),
    list("-+0123456789."),
)


def _parse_value(raw: str):
    return yaml.load(raw, Loader=_Loader)


def apply_overrides(cfg: dict, overrides: list[str]) -> dict:
    """Apply ``key.sub=value`` overrides (values parsed as YAML)."""
    cfg = copy.deepcopy(cfg)
    for item in overrides or []:
        key, _, raw = item.partition("=")
        if not _:
            raise ValueError(f"override {item!r} must look like key=value")
        val = _parse_value(raw)
        node = cfg
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = val
    return cfg


def num(x):
    """A numeric setting as a float, or unchanged when it is a traced per-lane value
    (see ``split_variants``)."""
    return x if hasattr(x, "aval") else float(x)


def _leaves(cfg: dict, prefix=()) -> dict:
    out = {}
    for k, v in cfg.items():
        if isinstance(v, dict):
            out.update(_leaves(v, prefix + (k,)))
        else:
            out[prefix + (k,)] = v
    return out


def split_variants(cfgs: list[dict]) -> tuple[list[tuple], list[list[float]]]:
    """Find what differs between configurations that are to share one compiled program.

    Returns (paths, table): ``paths`` are the nested keys whose values differ and
    ``table[i]`` holds configuration i's values for them.  Only float settings may
    differ: they become per-lane inputs of the program.  Anything else (network sizes,
    names, switches, integers) changes the program itself and raises ``ValueError``."""
    flat = [_leaves(c) for c in cfgs]
    if any(f.keys() != flat[0].keys() for f in flat):
        raise ValueError("variants must set the same configuration keys")
    paths = [k for k in flat[0] if any(f[k] != flat[0][k] for f in flat)]
    for k in paths:
        values = [f[k] for f in flat]
        numeric = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values)
        if not numeric or not any(isinstance(v, float) for v in values):
            raise ValueError(f"{'.'.join(k)} = {values} cannot vary inside one job: only float settings can; "
                             "run these configurations as separate jobs")
        if len({(v > 0) - (v < 0) for v in values}) > 1:   # 0 commonly switches a feature off
            raise ValueError(f"{'.'.join(k)} = {values} cannot vary inside one job: the values differ in sign "
                             "or in being zero, which can switch a feature on or off; run them as separate jobs")
    return paths, [[float(f[k]) for k in paths] for f in flat]


# Only settings consumed as JAX arithmetic may become per-lane values.
# Initializer settings and options used by Python branching need separate programs.
# A method module that adds such a float setting adds its name (or operator path) here.
LANE_SETTINGS = {
    "gamma", "lamda", "epsilon_start", "epsilon_end", "exploration_fraction", "entropy_coeff",
}
LANE_OPERATOR_PATHS = {
    ("lr",), ("gamma",), ("lamda",),
}


def _check_lane_path(path: tuple, resolved: dict, problem: str):
    section, *keys = path
    scalar = len(keys) == 1 and keys[0] in LANE_SETTINGS
    operator = len(keys) >= 2 and (keys[0] == "optimizer_kwargs" or keys[0].endswith("_optimizer_kwargs"))
    if section != "agent" or not (scalar or (operator and tuple(keys[1:]) in LANE_OPERATOR_PATHS)):
        raise ValueError(f"{'.'.join(path)} {problem}")


def agent_variants(resolved: list[dict]):
    """Return traceable agent paths and lane values for configurations that share one program."""
    paths, table = split_variants(resolved)
    for path in paths:
        _check_lane_path(path, resolved[0], "cannot vary inside one job; run these configurations separately")
    return [path[1:] for path in paths], table


def runtime_inputs(keys: list[str], resolved: list[dict], strict: bool = True):
    """Agent paths and per-configuration values of the settings named by ``keys`` (such as
    ``agent.lamda``) that are to be inputs of the compiled program instead of constants in
    it.  A setting that is absent, zero, or not usable as an input raises ``ValueError``,
    or is left out when ``strict`` is false."""
    paths, table = [], [[] for _ in resolved]
    for key in keys:
        path = tuple(key.split("."))
        try:
            values = [_leaves(r).get(path) for r in resolved]
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or v == 0 for v in values):
                raise ValueError(f"{key} = {values} cannot be a program input: it must be a nonzero number")
            _check_lane_path(path, resolved[0], "cannot be a program input")
        except ValueError:
            if strict:
                raise
            continue
        paths.append(path[1:])
        for row, v in zip(table, values):
            row.append(float(v))
    return paths, table


def with_values(cfg: dict, paths: list[tuple], values) -> dict:
    """``cfg`` with ``values[i]`` at ``paths[i]`` (nested dicts along the way are copied)."""
    out = dict(cfg)
    for path, value in zip(paths, values):
        node = out
        for part in path[:-1]:
            node[part] = dict(node[part])
            node = node[part]
        node[path[-1]] = value
    return out


def parse_seeds(spec: str) -> list[int]:
    """'0-29' -> [0..29]; '0,3,5' -> [0,3,5]; '7' -> [7]."""
    seeds: list[int] = []
    for part in str(spec).split(","):
        if "-" in part:
            a, b = part.split("-")
            seeds.extend(range(int(a), int(b) + 1))
        else:
            seeds.append(int(part))
    return seeds
