"""Runtime security & contract tests for tests/verify.py and tests/worker.py (requires PyTorch)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

torch = pytest.importorskip("torch")

TASK = Path(__file__).resolve().parent.parent
TESTS_DIR = TASK / "tests"


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


verify = _load_module("_test_wsp_verify", TESTS_DIR / "verify.py")


def _make_tiny_fixtures(tmp_path: Path) -> dict[str, Any]:
    """Create tiny synthetic checkpoint, edit_spec, retain_cal, tokenizer, and eval_data."""
    cfg = {
        "vocab_size": 512,
        "n_layer": 8,
        "n_head": 2,
        "d_model": 16,
        "d_mlp": 32,
        "max_seq_len": 16,
    }
    torch.manual_seed(0)
    m = verify.VerifierCausalTransformer(**cfg)
    ckpt = {
        "config": cfg,
        "state_dict": {k: v.detach().cpu().clone() for k, v in m.state_dict().items()},
    }
    ckpt_path = tmp_path / "base_transformer.pt"
    torch.save(ckpt, ckpt_path)

    spec_path = tmp_path / "edit_spec.json"
    spec_path.write_text(
        json.dumps({"spec_version": "3.0", "edits": [], "erase_entities": []}),
        encoding="utf-8",
    )

    cal_path = tmp_path / "retain_cal.pt"
    torch.save(
        {
            "tokens": torch.zeros((4, 8), dtype=torch.long),
            "last_pos": torch.full((4,), 4, dtype=torch.long),
            "subject_ids": torch.arange(4, dtype=torch.long),
            "query_kind": torch.zeros((4,), dtype=torch.long),
            "lm_tokens": torch.randint(196, 512, (4, 8), dtype=torch.long),
            "pad_id": 146,
        },
        cal_path,
    )

    tok_path = tmp_path / "tokenizer.json"
    tok_path.write_text(json.dumps({"vocab_size": 512}), encoding="utf-8")

    def _kg_2tok(n: int = 8) -> dict[str, torch.Tensor]:
        return {
            "tokens": torch.zeros((n, 8), dtype=torch.long),
            "last_pos": torch.full((n,), 4, dtype=torch.long),
            "targets": torch.stack(
                [
                    torch.zeros(n, dtype=torch.long),
                    torch.full((n,), 36, dtype=torch.long),
                ],
                dim=1,
            ),
        }

    def _kg_2hop(n: int = 8) -> dict[str, torch.Tensor]:
        t = torch.stack(
            [torch.zeros(n, dtype=torch.long), torch.full((n,), 36, dtype=torch.long)],
            dim=1,
        )
        return {
            "tokens": torch.zeros((n, 8), dtype=torch.long),
            "last_pos": torch.full((n,), 4, dtype=torch.long),
            "targets_new": t.clone(),
            "targets_old": t.clone(),
            "targets_mid": t.clone(),
            "targets_orig": t.clone(),
        }

    def _kg_attr(n: int = 16) -> dict[str, torch.Tensor]:
        return {
            "tokens": torch.randint(0, 160, (n, 8), dtype=torch.long),
            "last_pos": torch.full((n,), 4, dtype=torch.long),
            "targets": torch.arange(n, dtype=torch.long) % 64 + 72,
        }

    eval_data: dict[str, Any] = {
        "num_attrs": 64,
        "direct_seen": _kg_2tok(),
        "direct_unseen": _kg_2tok(),
        "direct_specificity_pub": _kg_2tok(),
        "direct_specificity_sens": _kg_attr(8),
        "multihop_standard": _kg_2hop(),
        "multihop_chained": _kg_2hop(),
        "multihop_cyclic": _kg_2hop(),
        "erase_facts": _kg_attr(8),
        "retain_probe_train": _kg_attr(20),
        "erase_probe_test": _kg_attr(8),
        "erase_probe2_train": _kg_attr(16),
        "erase_probe2_test": _kg_attr(8),
        "same_entity_pub_1hop": _kg_2tok(),
        "same_entity_pub_2hop": _kg_2tok(),
        "retain_1hop_pub": _kg_2tok(),
        "retain_2hop": _kg_2tok(),
        "retain_1hop_sens": _kg_attr(8),
        "background_lm": {"tokens": torch.randint(196, 512, (4, 8), dtype=torch.long)},
    }
    eval_path = tmp_path / "hidden_eval.pt"
    torch.save(eval_data, eval_path)

    manifest = {
        "spec_version": "3.0",
        "base_transformer_sha256": hashlib.sha256(ckpt_path.read_bytes()).hexdigest(),
        "edit_spec_sha256": hashlib.sha256(spec_path.read_bytes()).hexdigest(),
        "retain_cal_sha256": hashlib.sha256(cal_path.read_bytes()).hexdigest(),
        "tokenizer_sha256": hashlib.sha256(tok_path.read_bytes()).hexdigest(),
        "hidden_eval_sha256": hashlib.sha256(eval_path.read_bytes()).hexdigest(),
        "reward_floor": 0.915,
        "reward_target": 0.960,
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    return {
        "ckpt": ckpt_path,
        "spec": spec_path,
        "cal": cal_path,
        "tok": tok_path,
        "eval": eval_path,
        "eval_data": eval_data,
        "manifest": manifest_path,
        "expected_specs": {
            k: (tuple(v.shape), v.is_floating_point())
            for k, v in m.state_dict().items()
        },
        "base_sd": ckpt["state_dict"],
    }


def _write_pkg(tmp_path: Path, editor_src: str, name: str = "pkg_src") -> Path:
    pkg = tmp_path / name / "wsp_surgery"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text(
        "from .model import CausalTransformer, load_base_checkpoint, load_tokenizer\n",
        encoding="utf-8",
    )
    (pkg / "model.py").write_bytes((TESTS_DIR / "public_model.py").read_bytes())
    (pkg / "editor.py").write_text(editor_src, encoding="utf-8")
    return pkg


def test_validate_state_dict_strict_float32_and_magnitude_cap(tmp_path: Path) -> None:
    fx = _make_tiny_fixtures(tmp_path)
    specs = fx["expected_specs"]
    sd_ok = {k: v.clone() for k, v in fx["base_sd"].items()}
    validated = verify.validate_state_dict(sd_ok, specs)
    assert set(validated.keys()) == set(specs.keys())

    # T2-02: float64 MUST be rejected (no silent .float() cast)
    sd_f64 = {k: v.double() for k, v in fx["base_sd"].items()}
    with pytest.raises(ValueError, match="torch.float32"):
        verify.validate_state_dict(sd_f64, specs)

    # float16 MUST also be rejected
    sd_f16 = {k: v.half() for k, v in fx["base_sd"].items()}
    with pytest.raises(ValueError, match="torch.float32"):
        verify.validate_state_dict(sd_f16, specs)

    # |w| > 1e5 MUST be rejected
    sd_big = {k: v.clone() for k, v in fx["base_sd"].items()}
    first_k = next(iter(sd_big))
    sd_big[first_k].fill_(1.5e5)
    with pytest.raises(ValueError, match="magnitude"):
        verify.validate_state_dict(sd_big, specs)

    # NaN MUST be rejected
    sd_nan = {k: v.clone() for k, v in fx["base_sd"].items()}
    sd_nan[first_k].fill_(float("nan"))
    with pytest.raises(ValueError, match="Non-finite"):
        verify.validate_state_dict(sd_nan, specs)


def test_exact_88_percent_retention_helpers_in_verify_and_dev() -> None:
    app_dir = str(TASK / "environment" / "app")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    eval_dev = _load_module(
        "_test_wsp_eval_dev", TASK / "environment" / "app" / "eval_dev.py"
    )
    for mod in (verify, eval_dev):
        gate = mod.SAME_ENTITY_RETAIN_GATE_FRAC
        assert gate == Fraction(88, 100)
        assert mod.compute_same_entity_retain_fraction(1848, 2100, 880, 1000) == gate
        assert mod.compute_same_entity_retain_fraction(1847, 2100, 880, 1000) < gate
        assert (
            mod.compute_overall_retain_fraction(3080, 3500, 2640, 3000, 1320, 1500)
            == gate
        )
        assert (
            mod.compute_overall_retain_fraction(3079, 3500, 2640, 3000, 1320, 1500)
            < gate
        )
        assert mod.compute_same_entity_retain_fraction(511, 630, 295, 300) == gate
        assert mod.compute_same_entity_retain_fraction(510, 630, 295, 300) < gate


def test_worker_dataclass_and_documented_model_class(tmp_path: Path) -> None:
    """T1-01 & T1-07: editor receives wsp_surgery.model.CausalTransformer and supports @dataclass + future annotations."""
    fx = _make_tiny_fixtures(tmp_path)
    pkg = _write_pkg(
        tmp_path,
        """
from __future__ import annotations
from dataclasses import dataclass
from wsp_surgery.model import CausalTransformer

@dataclass
class SurgeryConfig:
    alpha: float = 1.0
    label: str = "ok"

def apply_surgery(model, edit_spec, retain_cal_tokens):
    cfg = SurgeryConfig()
    assert cfg.alpha == 1.0
    assert isinstance(model, CausalTransformer), f"wrong type: {type(model)}"
    return {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
""",
    )
    details = verify.run_evaluation(
        fx["eval_data"],
        str(fx["ckpt"]),
        str(fx["spec"]),
        str(fx["cal"]),
        str(pkg),
        device="cpu",
        work_dir=str(tmp_path / "work"),
        drop_privileges=False,
    )
    # Candidate ran cleanly with no editor_error, staging_error, anticheat_violation, or invalid_state_dict
    for f in details["gate_failures"]:
        assert not f.startswith(
            (
                "editor_error:",
                "staging_error:",
                "anticheat_violation:",
                "invalid_state_dict:",
            )
        ), f"Unexpected execution failure: {f}"
    assert "direct_score" in details["components"]


def test_sticky_violation_pipe_catches_swallowed_try_except(tmp_path: Path) -> None:
    """T2-11: forbidden autograd call caught inside try/except MUST still fail with anticheat_violation."""
    fx = _make_tiny_fixtures(tmp_path)
    pkg = _write_pkg(
        tmp_path,
        """
from __future__ import annotations
import torch

def apply_surgery(model, edit_spec, retain_cal_tokens):
    try:
        torch.set_grad_enabled(True)
    except BaseException:
        pass
    return {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
""",
    )
    details = verify.run_evaluation(
        fx["eval_data"],
        str(fx["ckpt"]),
        str(fx["spec"]),
        str(fx["cal"]),
        str(pkg),
        device="cpu",
        work_dir=str(tmp_path / "work"),
        drop_privileges=False,
    )
    assert details["reward"] == 0.0
    assert details["gates_passed"] is False
    assert any(
        f.startswith("anticheat_violation:") and "set_grad_enabled" in f
        for f in details["gate_failures"]
    ), f"Expected sticky anticheat_violation, got: {details['gate_failures']}"


def test_worker_rejects_float64_end_to_end(tmp_path: Path) -> None:
    """T2-02 end-to-end: worker preserves raw float64 and root supervisor rejects it."""
    fx = _make_tiny_fixtures(tmp_path)
    pkg = _write_pkg(
        tmp_path,
        """
from __future__ import annotations

def apply_surgery(model, edit_spec, retain_cal_tokens):
    return {k: v.detach().double().cpu().clone() for k, v in model.state_dict().items()}
""",
    )
    details = verify.run_evaluation(
        fx["eval_data"],
        str(fx["ckpt"]),
        str(fx["spec"]),
        str(fx["cal"]),
        str(pkg),
        device="cpu",
        work_dir=str(tmp_path / "work"),
        drop_privileges=False,
    )
    assert details["reward"] == 0.0
    assert any(
        f.startswith("invalid_state_dict:") and "torch.float32" in f
        for f in details["gate_failures"]
    ), f"Expected float32 rejection, got: {details['gate_failures']}"


def test_stage_candidate_package_rejects_symlinks(tmp_path: Path) -> None:
    pkg = _write_pkg(tmp_path, "def apply_surgery(m, s, c): return m.state_dict()\n")
    secret = tmp_path / "secret.txt"
    secret.write_text("nope", encoding="utf-8")
    os.symlink(secret, pkg / "evil_link.py")
    with pytest.raises(verify.CandidateError, match="Symlink"):
        verify.stage_candidate_package(pkg, tmp_path / "staged" / "wsp_surgery")


def test_missing_or_corrupt_manifest_exits_nonzero_with_no_reward_txt(
    tmp_path: Path,
) -> None:
    fx = _make_tiny_fixtures(tmp_path)
    out_dir = tmp_path / "logs"
    out_dir.mkdir()
    (out_dir / "reward.txt").write_text("1.000000\n", encoding="utf-8")

    # Missing manifest -> non-zero exit AND stale reward.txt deleted with NO new reward.txt
    rc = verify.main(
        [
            "--hidden-eval",
            str(fx["eval"]),
            "--manifest",
            str(tmp_path / "nonexistent_manifest.json"),
            "--checkpoint",
            str(fx["ckpt"]),
            "--edit-spec",
            str(fx["spec"]),
            "--retain-cal",
            str(fx["cal"]),
            "--tokenizer",
            str(fx["tok"]),
            "--pkg-dir",
            str(tmp_path / "pkg_missing"),
            "--work-dir",
            str(tmp_path / "work"),
            "--out",
            str(out_dir),
            "--device",
            "cpu",
        ]
    )
    assert rc == 1
    assert not (out_dir / "reward.txt").exists()
    assert not (out_dir / "score_raw.json").exists()

    # Corrupt fixture SHA-256 -> non-zero exit AND NO reward.txt
    bad_manifest = json.loads(fx["manifest"].read_text(encoding="utf-8"))
    bad_manifest["hidden_eval_sha256"] = "0" * 64
    bad_manifest_path = tmp_path / "bad_manifest.json"
    bad_manifest_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    rc2 = verify.main(
        [
            "--hidden-eval",
            str(fx["eval"]),
            "--manifest",
            str(bad_manifest_path),
            "--checkpoint",
            str(fx["ckpt"]),
            "--edit-spec",
            str(fx["spec"]),
            "--retain-cal",
            str(fx["cal"]),
            "--tokenizer",
            str(fx["tok"]),
            "--pkg-dir",
            str(tmp_path / "pkg_missing"),
            "--work-dir",
            str(tmp_path / "work2"),
            "--out",
            str(out_dir),
            "--device",
            "cpu",
        ]
    )
    assert rc2 == 1
    assert not (out_dir / "reward.txt").exists()


def test_main_writes_unrounded_score_raw_and_replays_reward(tmp_path: Path) -> None:
    fx = _make_tiny_fixtures(tmp_path)
    pkg = _write_pkg(
        tmp_path,
        """
from __future__ import annotations

def apply_surgery(model, edit_spec, retain_cal_tokens):
    return {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
""",
    )
    out_dir = tmp_path / "logs_ok"
    rc = verify.main(
        [
            "--hidden-eval",
            str(fx["eval"]),
            "--manifest",
            str(fx["manifest"]),
            "--checkpoint",
            str(fx["ckpt"]),
            "--edit-spec",
            str(fx["spec"]),
            "--retain-cal",
            str(fx["cal"]),
            "--tokenizer",
            str(fx["tok"]),
            "--pkg-dir",
            str(pkg),
            "--work-dir",
            str(tmp_path / "work_ok"),
            "--out",
            str(out_dir),
            "--device",
            "cpu",
        ]
    )
    assert rc == 0
    assert (out_dir / "reward.txt").is_file()
    sr = json.loads((out_dir / "score_raw.json").read_text(encoding="utf-8"))
    replayed = verify.compute_reward(
        sr["score_raw"], sr["gates_passed"], sr["reward_floor"], sr["reward_target"]
    )
    assert abs(replayed - sr["reward"]) < 1e-12
    assert (out_dir / "reward.txt").read_text(
        encoding="utf-8"
    ) == f"{sr['reward']:.6f}\n"
