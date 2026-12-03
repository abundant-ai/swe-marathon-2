"""The CUA rubric, its per-trial values and its sessions stay consistent.

- every {P:name} placeholder in rubric.json is a key that make_models.py writes to params.json;
- fill() substitutes them and refuses an unknown one (a typo would otherwise reach the agent);
- every criterion runs in exactly one session (cua_config.json "batches");
- the rubric names only files the stage provides.
"""
import ast
import json
import re
from pathlib import Path

import pytest

CUA = Path(__file__).resolve().parents[1] / "tests/cua"
RUBRIC = json.loads((CUA / "rubric.json").read_text())
CONFIG = json.loads((CUA / "cua_config.json").read_text())


def _fill():
    """fill() from cua_verifier.py, without importing the module (it needs the CUA venv)."""
    tree = ast.parse((CUA / "cua_verifier.py").read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "fill")
    ns = {"re": re}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "cua_verifier.py", "exec"), ns)
    return ns["fill"]


def _param_keys() -> set[str]:
    tree = ast.parse((CUA / "make_models.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "params" for t in node.targets):
            return {k.value for k in node.value.keys}
    raise AssertionError("make_models.py has no params dict")


def _texts():
    for c in RUBRIC["criteria"]:
        yield c["id"], " ".join([c["label"], c["passing_definition"], c.get("procedure", "")])


def test_placeholders_have_values():
    keys = _param_keys()
    for cid, text in _texts():
        missing = set(re.findall(r"\{P:([a-z_0-9]+)\}", text)) - keys
        assert not missing, f"{cid}: no value for {missing}"


def test_fill_substitutes_and_refuses_unknown():
    fill = _fill()
    assert fill("D = {P:clip_d}, name {P:phys_name}", {"clip_d": -0.42, "phys_name": "rim_17"}) == "D = -0.42, name rim_17"
    with pytest.raises(ValueError):
        fill("{P:nope}", {"clip_d": 1})
    keys = _param_keys()
    params = {k: "X" for k in keys}
    for cid, text in _texts():
        assert "{P:" not in fill(text, params), cid


def test_batches_cover_each_criterion_once():
    ids = [c["id"] for c in RUBRIC["criteria"]]
    flat = [i for b in CONFIG["batches"] for i in b]
    assert sorted(flat) == sorted(ids) and len(set(flat)) == len(flat)


def test_rubric_names_only_provided_models():
    provided = {"bracket.step", "heatsink.geo", "beam.msh", "beam_stress.msh", "broken.geo", "phys.geo", "new.geo",
                "parts.geo", "assembly.step", "assembly.geo", "duct.geo"}
    written = {"bracket.msh", "bracket_o2.msh", "bracket.inp", "bracket.unv", "bracket.png", "iso.pos", "heatsink.msh",
               "heatsink.geo.opt"}
    for cid, text in _texts():
        named = set(re.findall(r"\b[\w.]+\.(?:step|geo|msh|pos|inp|unv|png|opt)\b", text))
        assert named <= provided | written, f"{cid}: {named - provided - written}"


def _session_ns(fake_run_agent):
    """run_session() from cua_verifier.py with a fake agent, no sleeping and no pkill."""
    import asyncio
    import types
    tree = ast.parse((CUA / "cua_verifier.py").read_text())
    keep = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in ("run_session", "backoff"))
            or (isinstance(n, ast.Assign) and any(getattr(t, "id", None) == "TRANSIENT" for t in n.targets))]
    ns = {"asyncio": asyncio, "sys": __import__("sys"), "Path": Path, "run_agent": fake_run_agent,
          "reset_programs": lambda: None, "time": types.SimpleNamespace(sleep=lambda s: None)}
    exec(compile(ast.Module(body=keep, type_ignores=[]), "cua_verifier.py", "exec"), ns)
    return ns["run_session"]


def test_rate_limits_wait_minutes():
    """The org's rate limit is shared with other runs: back off for minutes, not seconds."""
    tree = ast.parse((CUA / "cua_verifier.py").read_text())
    ns: dict = {}
    exec(compile(ast.Module(body=[n for n in tree.body if getattr(n, "name", "") == "backoff"],
                            type_ignores=[]), "cua_verifier.py", "exec"), ns)
    assert ns["backoff"]("RateLimitError: litellm.RateLimitError: rate_limit_error", 1) >= 180
    assert ns["backoff"]("InternalServerError: Server disconnected", 1) == 30


def test_session_retries_transient_failures_only(tmp_path):
    calls = []

    async def flaky(cfg, instruction, out_dir):
        calls.append(out_dir)
        if len(calls) == 1:
            raise RuntimeError("litellm.InternalServerError: AnthropicException - Server disconnected")
        return "REPORT"

    run_session = _session_ns(flaky)
    b = tmp_path / "batch7"; b.mkdir()
    (b / "trajectory.json").write_text("{}")
    assert run_session({}, "x", b) == "REPORT" and len(calls) == 2
    assert (tmp_path / "batch7-failed1" / "trajectory.json").is_file() and not (b / "trajectory.json").exists()

    async def broken(cfg, instruction, out_dir):
        raise ValueError("rubric needs unique criterion ids")

    c = tmp_path / "batch1"; c.mkdir()
    with pytest.raises(ValueError):
        _session_ns(broken)({}, "x", c)
