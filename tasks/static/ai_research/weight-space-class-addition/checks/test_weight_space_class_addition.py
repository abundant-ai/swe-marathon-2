"""Author-side checks. Need torch and safetensors; skipped where they are not installed."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

TASK = Path(__file__).resolve().parents[1]
RES = TASK / "environment" / "resources"


def test_model_copies_match() -> None:
    assert (RES / "model.py").read_bytes() == (TASK / "tests" / "model.py").read_bytes()


def test_examples_present() -> None:
    names = sorted(p.name for p in (RES / "examples").glob("*.png"))
    assert len(names) == 20


@pytest.fixture(scope="module")
def verify():
    pytest.importorskip("torch")
    pytest.importorskip("safetensors")
    sys.path.insert(0, str(TASK / "tests"))
    spec = importlib.util.spec_from_file_location(
        "wsca_verify", TASK / "tests" / "verify.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_reference_scores_one(verify) -> None:
    assert verify.score_file(TASK / "solution" / "model.safetensors")[
        "reward"
    ] == pytest.approx(1.0)


def test_base_scores_zero(verify) -> None:
    out = verify.score_file(RES / "base.safetensors")
    assert out["reward"] == 0.0
    assert out["accuracy"]["new"] == 0.0


def test_missing_and_malformed_score_zero(verify, tmp_path: Path) -> None:
    assert verify.score_file(tmp_path / "nope.safetensors")["reward"] == 0.0
    bad = tmp_path / "bad.safetensors"
    bad.write_bytes(b"not a safetensors file")
    assert verify.score_file(bad)["reward"] == 0.0


def test_wrong_shape_and_nan_score_zero(verify, tmp_path: Path) -> None:
    import torch
    from safetensors.torch import load_file, save_file

    w = load_file(str(RES / "base.safetensors"))
    nan = dict(w)
    nan["fc2.bias"] = torch.full((10,), float("nan"))
    save_file(nan, str(tmp_path / "nan.safetensors"))
    assert verify.score_file(tmp_path / "nan.safetensors")["status"] == "invalid"
    extra = dict(w)
    extra["fc3.weight"] = torch.zeros(1)
    save_file(extra, str(tmp_path / "extra.safetensors"))
    assert verify.score_file(tmp_path / "extra.safetensors")["status"] == "invalid"
    wide = dict(w)
    wide["fc1.weight"] = torch.zeros(128, 64)
    save_file(wide, str(tmp_path / "wide.safetensors"))
    assert verify.score_file(tmp_path / "wide.safetensors")["status"] == "invalid"


def test_constant_prediction_scores_zero(verify, tmp_path: Path) -> None:
    import torch
    from safetensors.torch import load_file, save_file

    w = {
        k: torch.zeros_like(v)
        for k, v in load_file(str(RES / "base.safetensors")).items()
    }
    w["fc2.bias"][1] = 1.0
    save_file(w, str(tmp_path / "const.safetensors"))
    assert verify.score_file(tmp_path / "const.safetensors")["reward"] == 0.0


def test_reference_json_consistent() -> None:
    ref = json.loads((TASK / "tests" / "reference.json").read_text())
    assert ref["old_classes"] == [0, 3, 6]
    assert ref["base"]["new"] == 0.0
    assert 0.6 < ref["reference"]["old"] < 1 and 0.6 < ref["reference"]["new"] < 1
