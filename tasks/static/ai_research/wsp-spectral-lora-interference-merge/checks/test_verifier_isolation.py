"""Regression tests for verifier isolation, sticky violation pipe, dataclass import, strict dtypes, and manifest enforcement."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

TASK = Path(__file__).resolve().parent.parent
TESTS_DIR = TASK / "tests"
VERIFY_PY = TESTS_DIR / "verify.py"
WORKER_PY = TESTS_DIR / "worker.py"
PUBLIC_MODEL_PY = TESTS_DIR / "public_model.py"


def _load_verify_module() -> Any:
    pytest.importorskip("torch")
    spec = importlib.util.spec_from_file_location("_test_verify_mod", str(VERIFY_PY))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_test_verify_mod"] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_synthetic_inputs(base_dir: Path) -> tuple[str, str, str, dict[str, Any]]:
    import torch

    base_dir.mkdir(parents=True, exist_ok=True)
    vmod = _load_verify_module()
    m = vmod.VerifierCIFARResNet18(num_classes=vmod.NUM_CLASSES)
    ckpt_path = base_dir / "base_resnet18.pt"
    torch.save(
        {"num_classes": vmod.NUM_CLASSES, "state_dict": m.state_dict()}, ckpt_path
    )

    probes_path = base_dir / "domain_probes.pt"
    probes = {"clean": torch.zeros((2, 3, 32, 32), dtype=torch.uint8)}
    for idx in range(8):
        probes[f"domain_{idx}"] = torch.zeros((2, 3, 32, 32), dtype=torch.uint8)
    torch.save({"probes_uint8": probes}, probes_path)

    adapters_dir = base_dir / "adapters"
    adapters_dir.mkdir(parents=True, exist_ok=True)
    for idx in range(8):
        torch.save(
            {"lora_layers": {}, "bias_deltas": {}}, adapters_dir / f"adapter_{idx}.pt"
        )

    expected_specs = {
        k: (tuple(v.shape), v.is_floating_point()) for k, v in m.state_dict().items()
    }
    return str(ckpt_path), str(adapters_dir), str(probes_path), expected_specs


def _make_candidate_pkg(pkg_root: Path, merger_code: str) -> Path:
    pkg = pkg_root / "wsp_lora_merge"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text(
        "from .model import NUM_CLASSES, CIFARResNet18\n", encoding="utf-8"
    )
    (pkg / "model.py").write_bytes(PUBLIC_MODEL_PY.read_bytes())
    (pkg / "merger.py").write_text(merger_code, encoding="utf-8")
    return pkg


# ---- Always-on static/contract checks (run even without torch) ----


def test_verify_and_worker_structural_isolation_invariants() -> None:
    v_src = VERIFY_PY.read_text(encoding="utf-8")
    w_src = WORKER_PY.read_text(encoding="utf-8")
    assert "EVAL_UID = 61873" in v_src
    assert "os.setgroups([])" in v_src
    assert "os.setgid(EVAL_GID)" in v_src
    assert "os.setuid(EVAL_UID)" in v_src
    assert "os.pipe()" in v_src
    assert "WSP_VIOLATION_FD" in v_src and "WSP_VIOLATION_FD" in w_src
    assert "weights_only=True" in v_src
    assert 'importlib.import_module("wsp_lora_merge.merger")' in w_src
    assert 'sys.modules["wsp_lora_merge.model"]' in w_src
    # Must never fall back to empty manifest or legacy 0.52/0.64 defaults
    assert "manifest = manifest or {}" not in v_src
    assert "0.52" not in v_src and "0.64" not in v_src
    # Must not silently coerce float tensors with .float() in candidate validation
    assert "t.dtype != torch.float32" in v_src


# ---- Live behavioral checks (run whenever torch is available) ----


def test_sticky_violation_pipe_catches_swallowed_exception(tmp_path: Path) -> None:
    """T2-11: catching AntiCheatViolation in try/except must still fail zero-grad gate."""
    vmod = _load_verify_module()
    ckpt, adapters, probes, specs = _make_synthetic_inputs(tmp_path / "data")
    pkg = _make_candidate_pkg(
        tmp_path / "cand",
        """from __future__ import annotations
import torch
def merge_adapters(base_model, adapters, domain_probes):
    x = torch.ones(2, requires_grad=True)
    try:
        x.sum().backward()
    except BaseException:
        pass
    return {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
""",
    )
    with pytest.raises(vmod.AntiCheatViolation):
        vmod.run_worker_subprocess(
            pkg,
            ckpt,
            adapters,
            probes,
            specs,
            device="cpu",
            work_dir=tmp_path / "work",
            drop_privs=False,
        )


def test_dataclass_with_postponed_annotations_and_model_class_identity(
    tmp_path: Path,
) -> None:
    """T1-07 & T1-02: postponed-annotation @dataclass imports cleanly and base_model is documented CIFARResNet18."""
    vmod = _load_verify_module()
    ckpt, adapters, probes, specs = _make_synthetic_inputs(tmp_path / "data")
    pkg = _make_candidate_pkg(
        tmp_path / "cand",
        """from __future__ import annotations
from dataclasses import dataclass
from wsp_lora_merge.model import BasicBlock, CIFARResNet18

@dataclass
class MergeCfg:
    alpha: float = 1.0

def merge_adapters(base_model, adapters, domain_probes):
    cfg = MergeCfg()
    assert isinstance(base_model, CIFARResNet18), f"Unexpected class: {type(base_model)}"
    assert BasicBlock.expansion == 1
    assert cfg.alpha == 1.0
    return {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
""",
    )
    sd, _elapsed = vmod.run_worker_subprocess(
        pkg,
        ckpt,
        adapters,
        probes,
        specs,
        device="cpu",
        work_dir=tmp_path / "work",
        drop_privs=False,
    )
    assert set(sd.keys()) == set(specs.keys())


def test_strict_float32_rejects_float64_and_validates_int_counters(
    tmp_path: Path,
) -> None:
    """T2-02: float64 tensor is rejected; integer num_batches_tracked > 1e5 is accepted; float/bool/neg rejected."""
    vmod = _load_verify_module()
    import torch

    ckpt, adapters, probes, specs = _make_synthetic_inputs(tmp_path / "data")

    # 1. float64 returned by worker must be rejected (no silent .float() coercion)
    pkg_f64 = _make_candidate_pkg(
        tmp_path / "cand_f64",
        """from __future__ import annotations
import torch
def merge_adapters(base_model, adapters, domain_probes):
    sd = {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
    sd["conv1.weight"] = sd["conv1.weight"].to(torch.float64)
    return sd
""",
    )
    with pytest.raises(vmod.CandidateError, match="expected torch.float32"):
        vmod.run_worker_subprocess(
            pkg_f64,
            ckpt,
            adapters,
            probes,
            specs,
            device="cpu",
            work_dir=tmp_path / "work_f64",
            drop_privs=False,
        )

    # 2. Direct state_dict validation: large int64 num_batches_tracked (> 1e5) is valid
    base_sd = vmod.VerifierCIFARResNet18().state_dict()
    valid_sd = {k: v.clone() for k, v in base_sd.items()}
    valid_sd["bn1.num_batches_tracked"] = torch.tensor(500_000, dtype=torch.int64)
    cleaned = vmod.extract_verified_state_dict(valid_sd, specs)
    assert int(cleaned["bn1.num_batches_tracked"].item()) == 500_000

    # 3. Negative, bool, or float num_batches_tracked is rejected
    for bad_val in (
        torch.tensor(-1, dtype=torch.int64),
        torch.tensor(True, dtype=torch.bool),
        torch.tensor(1.0, dtype=torch.float32),
    ):
        bad_sd = {k: v.clone() for k, v in base_sd.items()}
        bad_sd["bn1.num_batches_tracked"] = bad_val
        with pytest.raises(ValueError):
            vmod.extract_verified_state_dict(bad_sd, specs)


def test_missing_or_corrupt_manifest_fails_without_writing_reward(
    tmp_path: Path,
) -> None:
    """T3-06: missing/corrupt manifest exits non-zero and leaves NO reward.txt."""
    vmod = _load_verify_module()

    # Direct validation checks
    with pytest.raises(vmod.VerifierConfigError):
        vmod.load_and_validate_manifest(str(tmp_path / "nonexistent.json"))
    with pytest.raises(vmod.VerifierConfigError):
        vmod.validate_manifest({})

    # CLI check: stale reward.txt must be deleted and NO new reward.txt written
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    stale_reward = out_dir / "reward.txt"
    stale_reward.write_text("1.000000\n", encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable,
            str(VERIFY_PY),
            "--manifest",
            str(tmp_path / "missing_manifest.json"),
            "--out",
            str(out_dir),
            "--device",
            "cpu",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert not stale_reward.exists()
    assert not (out_dir / "score_raw.json").exists()

    # Also test corrupt/incomplete manifest JSON
    bad_manifest = tmp_path / "bad_manifest.json"
    bad_manifest.write_text(json.dumps({"reward_floor": 0.65}), encoding="utf-8")
    proc2 = subprocess.run(
        [
            sys.executable,
            str(VERIFY_PY),
            "--manifest",
            str(bad_manifest),
            "--out",
            str(out_dir),
            "--device",
            "cpu",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc2.returncode != 0
    assert not (out_dir / "reward.txt").exists()


def test_stage_candidate_package_rejects_symlinks(tmp_path: Path) -> None:
    vmod = _load_verify_module()
    pkg = _make_candidate_pkg(
        tmp_path / "cand",
        "def merge_adapters(m, a, p): return m.state_dict()\n",
    )
    secret = tmp_path / "secret.txt"
    secret.write_text("do-not-read", encoding="utf-8")
    (pkg / "leak.py").symlink_to(secret)
    with pytest.raises(vmod.CandidateError, match="Symlink forbidden"):
        vmod.stage_candidate_package(pkg, tmp_path / "staged", PUBLIC_MODEL_PY)
