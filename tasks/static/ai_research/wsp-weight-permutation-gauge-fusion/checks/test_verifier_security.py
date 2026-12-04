"""Security, isolation, schema, ECE, and manifest-error tests for tests/verify.py and tests/worker.py."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TASK = Path(__file__).resolve().parent.parent
VERIFY_PY = TASK / "tests" / "verify.py"
WORKER_PY = TASK / "tests" / "worker.py"
PUBLIC_MODEL_PY = TASK / "tests" / "public_model.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_sticky_pipe_protocol_survives_swallowed_exception() -> None:
    """Pure-Python check: bytes written to inherited write-only pipe survive try/except suppression."""
    rfd, wfd = os.pipe()
    os.set_inheritable(wfd, True)
    child_code = (
        "import os\n"
        "fd = int(os.environ.pop('WSP_VIOLATION_FD'))\n"
        "try:\n"
        "    os.write(fd, b'torch.Tensor.backward\\n')\n"
        "    raise RuntimeError('blocked')\n"
        "except BaseException:\n"
        "    pass\n"
        "os.close(fd)\n"
    )
    env = {**os.environ, "WSP_VIOLATION_FD": str(wfd)}
    try:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-c", child_code],
            env=env,
            pass_fds=(wfd,),
        )
    finally:
        os.close(wfd)
    try:
        assert proc.wait(timeout=15) == 0
        data = os.read(rfd, 4096)
    finally:
        os.close(rfd)
    assert b"torch.Tensor.backward" in data


def test_verify_and_worker_source_contracts() -> None:
    """Verify key security invariants without requiring torch."""
    ver_src = VERIFY_PY.read_text(encoding="utf-8")
    wrk_src = WORKER_PY.read_text(encoding="utf-8")
    assert "EVALUSER_UID = 61873" in ver_src
    assert "os.O_NOFOLLOW" in ver_src
    assert "weights_only=True" in ver_src
    assert "WSP_VIOLATION_FD" in ver_src and "WSP_VIOLATION_FD" in wrk_src
    assert 'importlib.import_module("wsp_fusion.fuser")' in wrk_src
    assert 'sys.modules["wsp_fusion.model"] = mod' in wrk_src
    assert "t.dtype != torch.float32" in ver_src
    assert "named_parameters()" in ver_src
    assert "VerifierInfraError" in ver_src


# ---- Runtime torch tests (run whenever torch is installed) ----


def _make_synthetic_fixtures(tmp_path: Path):
    torch = pytest.importorskip("torch")
    verify = _load_module("_test_verify_mod", VERIFY_PY)
    pub_mod = _load_module("_test_pub_model_mod", PUBLIC_MODEL_PY)

    priv_models = tmp_path / "private" / "models"
    pub_models = tmp_path / "public_data" / "models"
    priv_models.mkdir(parents=True)
    pub_models.mkdir(parents=True)

    ref = pub_mod.CIFARResNet18(num_classes=100)
    sd = {k: v.detach().cpu().clone() for k, v in ref.state_dict().items()}

    model_hashes: dict[str, str] = {}
    meta_models = []
    subsets = [
        list(range(40)),
        list(range(20, 60)),
        list(range(40, 80)),
        list(range(60, 100)),
    ]
    for idx in range(4):
        payload = {"state_dict": sd, "class_subset": subsets[idx], "num_classes": 100}
        p_priv = priv_models / f"model_{idx}.pt"
        p_pub = pub_models / f"model_{idx}.pt"
        torch.save(payload, p_priv)
        p_pub.write_bytes(p_priv.read_bytes())
        model_hashes[f"model_{idx}.pt"] = hashlib.sha256(
            p_priv.read_bytes()
        ).hexdigest()
        meta_models.append(
            {
                "model_id": idx,
                "filename": f"model_{idx}.pt",
                "class_subset": subsets[idx],
                "camera_domain_hint": f"domain_{idx}",
            }
        )

    meta_bytes = json.dumps({"models": meta_models}).encode("utf-8")
    (pub_models / "metadata.json").write_bytes(meta_bytes)
    (priv_models / "metadata.json").write_bytes(meta_bytes)

    cal_payload = {
        "images_uint8": torch.randint(0, 256, (8, 3, 32, 32), dtype=torch.uint8)
    }
    p_cal_priv = tmp_path / "private" / "cal_unlabeled.pt"
    p_cal_pub = tmp_path / "public_data" / "cal_unlabeled.pt"
    torch.save(cal_payload, p_cal_priv)
    p_cal_pub.write_bytes(p_cal_priv.read_bytes())
    cal_hash = hashlib.sha256(p_cal_priv.read_bytes()).hexdigest()

    # 8 samples covering all 4 25-class blocks (2 per block)
    labels = torch.tensor([0, 1, 25, 26, 50, 51, 75, 76], dtype=torch.long)
    hidden_data = {
        "images_uint8": torch.randint(0, 256, (8, 3, 32, 32), dtype=torch.uint8),
        "labels": labels,
        "shift_spec": {
            "blur_sigma": 0.0,
            "gains": [1.0, 1.0, 1.0],
            "offset": [0.0, 0.0, 0.0],
            "noise_std": 0.0,
            "seed": 0,
        },
    }
    hidden_path = tmp_path / "private" / "hidden_eval.pt"
    torch.save(hidden_data, hidden_path)

    manifest = {
        "model_sha256": model_hashes,
        "cal_unlabeled_sha256": cal_hash,
        "reward_floor": 0.525,
        "reward_target": 0.605,
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return verify, torch, manifest, manifest_path, hidden_data, hidden_path


def test_schema_strict_float32_and_param_vs_buffer_cap(tmp_path: Path) -> None:
    torch = pytest.importorskip("torch")
    verify = _load_module("_test_verify_schema", VERIFY_PY)

    ref = verify.VerifierCIFARResNet18(num_classes=100)
    specs = verify.build_expected_specs(ref)
    base_sd = {k: v.detach().cpu().clone() for k, v in ref.state_dict().items()}

    # 1. Baseline valid state_dict passes
    clean = verify.extract_verified_state_dict(base_sd, specs)
    assert len(clean) == len(specs)

    # 2. float64 parameter rejected BEFORE cast (T2-02)
    sd_f64 = {k: v.clone() for k, v in base_sd.items()}
    sd_f64["conv1.weight"] = sd_f64["conv1.weight"].double()
    with pytest.raises(ValueError, match="torch.float32"):
        verify.extract_verified_state_dict(sd_f64, specs)

    # 3. float16 buffer rejected BEFORE cast
    sd_f16 = {k: v.clone() for k, v in base_sd.items()}
    sd_f16["bn1.running_mean"] = sd_f16["bn1.running_mean"].half()
    with pytest.raises(ValueError, match="torch.float32"):
        verify.extract_verified_state_dict(sd_f16, specs)

    # 4. Large BN running_var (> 1e5) ACCEPTED (non-parameter buffer, T3-05)
    sd_big_var = {k: v.clone() for k, v in base_sd.items()}
    sd_big_var["bn1.running_var"] = torch.full_like(
        sd_big_var["bn1.running_var"], 2.5e5
    )
    accepted = verify.extract_verified_state_dict(sd_big_var, specs)
    assert float(accepted["bn1.running_var"].max().item()) == 2.5e5

    # 5. Large named parameter (> 1e5) REJECTED (T3-05)
    sd_big_param = {k: v.clone() for k, v in base_sd.items()}
    sd_big_param["conv1.weight"] = torch.full_like(sd_big_param["conv1.weight"], 2.5e5)
    with pytest.raises(ValueError, match="Exploding parameter magnitude"):
        verify.extract_verified_state_dict(sd_big_param, specs)

    # 6. Negative BN running_var rejected
    sd_neg_var = {k: v.clone() for k, v in base_sd.items()}
    sd_neg_var["bn1.running_var"] = torch.full_like(sd_neg_var["bn1.running_var"], -1.0)
    with pytest.raises(ValueError, match="Negative BatchNorm running_var"):
        verify.extract_verified_state_dict(sd_neg_var, specs)

    # 7. Non-integer or negative num_batches_tracked rejected
    sd_float_nbt = {k: v.clone() for k, v in base_sd.items()}
    sd_float_nbt["bn1.num_batches_tracked"] = torch.tensor(1.0, dtype=torch.float32)
    with pytest.raises(ValueError, match="integer dtype"):
        verify.extract_verified_state_dict(sd_float_nbt, specs)

    sd_neg_nbt = {k: v.clone() for k, v in base_sd.items()}
    sd_neg_nbt["bn1.num_batches_tracked"] = torch.tensor(-5, dtype=torch.int64)
    with pytest.raises(ValueError, match="Negative integer buffer"):
        verify.extract_verified_state_dict(sd_neg_nbt, specs)


def test_compute_ece_rejects_nan_and_inf_logits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    torch = pytest.importorskip("torch")
    monkeypatch.syspath_prepend(str(TASK / "environment" / "app"))
    verify = _load_module("_test_verify_ece", VERIFY_PY)
    eval_dev = _load_module(
        "_test_eval_dev_ece", TASK / "environment" / "app" / "eval_dev.py"
    )

    logits = torch.randn(16, 100)
    labels = torch.randint(0, 100, (16,))
    ece_v = verify.compute_ece(logits, labels, n_bins=15)
    ece_d = eval_dev.compute_ece(logits, labels, n_bins=15)
    assert 0.0 <= ece_v <= 1.0
    assert abs(ece_v - ece_d) < 1e-6

    nan_logits = logits.clone()
    nan_logits[3, 0] = float("nan")
    with pytest.raises(ValueError, match="Non-finite"):
        verify.compute_ece(nan_logits, labels, n_bins=15)
    with pytest.raises(ValueError, match="Non-finite"):
        eval_dev.compute_ece(nan_logits, labels, n_bins=15)

    inf_logits = logits.clone()
    inf_logits[2, 5] = float("inf")
    with pytest.raises(ValueError, match="Non-finite"):
        verify.compute_ece(inf_logits, labels, n_bins=15)


def test_missing_or_corrupt_manifest_raises_infra_error(tmp_path: Path) -> None:
    pytest.importorskip("torch")
    verify = _load_module("_test_verify_manifest", VERIFY_PY)

    with pytest.raises(verify.VerifierInfraError, match="Missing required manifest"):
        verify.load_and_verify_manifest(tmp_path / "does_not_exist.json")

    bad = tmp_path / "bad_manifest.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(verify.VerifierInfraError, match="Corrupt manifest"):
        verify.load_and_verify_manifest(bad)

    incomplete = tmp_path / "incomplete.json"
    incomplete.write_text(json.dumps({"reward_floor": 0.525}), encoding="utf-8")
    with pytest.raises(verify.VerifierInfraError, match="model_sha256"):
        verify.load_and_verify_manifest(incomplete)


def test_worker_dataclass_import_public_model_class_and_metadata(
    tmp_path: Path,
) -> None:
    verify, _torch, manifest, _mpath, hidden_data, _hpath = _make_synthetic_fixtures(
        tmp_path
    )

    cand_pkg = tmp_path / "app" / "wsp_fusion"
    cand_pkg.mkdir(parents=True)
    (cand_pkg / "__init__.py").write_text("", encoding="utf-8")
    meta_path = tmp_path / "public_data" / "models" / "metadata.json"
    (cand_pkg / "fuser.py").write_text(
        f"""from __future__ import annotations
from dataclasses import dataclass
import json
from pathlib import Path
from wsp_fusion.model import BasicBlock, CIFARResNet18

@dataclass
class FusionCfg:
    expansion: int = BasicBlock.expansion

def align_and_fuse(models, model_class_subsets, unlabeled_images):
    cfg = FusionCfg()
    assert cfg.expansion == 1
    assert all(isinstance(m, CIFARResNet18) for m in models)
    meta = json.loads(Path({str(meta_path)!r}).read_text(encoding="utf-8"))
    assert len(meta["models"]) == 4
    return {{k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()}}
""",
        encoding="utf-8",
    )

    details = verify.run_evaluation(
        hidden_data=hidden_data,
        manifest=manifest,
        private_models_dir=tmp_path / "private" / "models",
        private_cal_path=tmp_path / "private" / "cal_unlabeled.pt",
        public_data_dir=tmp_path / "public_data",
        candidate_pkg_dir=cand_pkg,
        worker_path=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_root=tmp_path / "work",
        app_root=tmp_path / "app",
        logs_dir=tmp_path / "logs",
        device="cpu",
        drop_privileges=False,
    )
    # No fuser_error, staging_error, anticheat, or invalid_state_dict!
    non_balance_failures = [
        f for f in details["gate_failures"] if not f.startswith("unbalanced_fusion:")
    ]
    assert non_balance_failures == [], (
        f"Unexpected failures: {details['gate_failures']}"
    )
    # Exact unrounded score_raw matches formula from components
    c = details["components"]
    expected_raw = (
        0.50 * c["acc_100"] + 0.30 * c["min_block_acc"] + 0.20 * c["calib_robust_score"]
    )
    assert abs(details["score_raw"] - expected_raw) < 1e-15


def test_worker_sticky_pipe_catches_swallowed_backward(tmp_path: Path) -> None:
    verify, _torch, manifest, _mpath, hidden_data, _hpath = _make_synthetic_fixtures(
        tmp_path
    )

    cand_pkg = tmp_path / "app" / "wsp_fusion"
    cand_pkg.mkdir(parents=True)
    (cand_pkg / "__init__.py").write_text("", encoding="utf-8")
    (cand_pkg / "fuser.py").write_text(
        """from __future__ import annotations
import torch

def align_and_fuse(models, model_class_subsets, unlabeled_images):
    # Deliberately trigger a forbidden call and swallow the exception!
    try:
        x = torch.ones(1)
        x.backward()
    except BaseException:
        pass
    return {k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()}
""",
        encoding="utf-8",
    )

    details = verify.run_evaluation(
        hidden_data=hidden_data,
        manifest=manifest,
        private_models_dir=tmp_path / "private" / "models",
        private_cal_path=tmp_path / "private" / "cal_unlabeled.pt",
        public_data_dir=tmp_path / "public_data",
        candidate_pkg_dir=cand_pkg,
        worker_path=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_root=tmp_path / "work",
        app_root=tmp_path / "app",
        logs_dir=tmp_path / "logs",
        device="cpu",
        drop_privileges=False,
    )
    assert details["reward"] == 0.0
    assert details["gates_passed"] is False
    assert any(
        f.startswith("anticheat:") and "torch.Tensor.backward" in f
        for f in details["gate_failures"]
    )


def test_staging_rejects_symlinks_in_candidate_pkg(tmp_path: Path) -> None:
    pytest.importorskip("torch")
    verify = _load_module("_test_verify_symlink", VERIFY_PY)

    cand_pkg = tmp_path / "cand_pkg"
    cand_pkg.mkdir()
    (cand_pkg / "fuser.py").write_text(
        "def align_and_fuse(*a): return {}\n", encoding="utf-8"
    )
    secret = tmp_path / "secret.txt"
    secret.write_text("secret", encoding="utf-8")
    os.symlink(secret, cand_pkg / "leak.txt")

    with pytest.raises(verify.CandidateError, match="Symlink disallowed"):
        verify.stage_candidate_package(
            cand_pkg,
            tmp_path / "staged" / "wsp_fusion",
            PUBLIC_MODEL_PY,
            set_root_ownership=False,
        )


def test_worker_end_to_end_rejects_float64_and_corrupt_private_raises(
    tmp_path: Path,
) -> None:
    verify, _torch, manifest, _mpath, hidden_data, _hpath = _make_synthetic_fixtures(
        tmp_path
    )

    cand_pkg = tmp_path / "app" / "wsp_fusion"
    cand_pkg.mkdir(parents=True)
    (cand_pkg / "__init__.py").write_text("", encoding="utf-8")
    (cand_pkg / "fuser.py").write_text(
        """from __future__ import annotations

def align_and_fuse(models, model_class_subsets, unlabeled_images):
    sd = {k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()}
    sd["conv1.weight"] = sd["conv1.weight"].double()
    return sd
""",
        encoding="utf-8",
    )

    details = verify.run_evaluation(
        hidden_data=hidden_data,
        manifest=manifest,
        private_models_dir=tmp_path / "private" / "models",
        private_cal_path=tmp_path / "private" / "cal_unlabeled.pt",
        public_data_dir=tmp_path / "public_data",
        candidate_pkg_dir=cand_pkg,
        worker_path=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_root=tmp_path / "work",
        app_root=tmp_path / "app",
        logs_dir=tmp_path / "logs",
        device="cpu",
        drop_privileges=False,
    )
    assert details["reward"] == 0.0
    assert details["gates_passed"] is False
    assert any("torch.float32" in f for f in details["gate_failures"])

    # Corrupting a private fixture MUST raise VerifierInfraError (no reward written)
    (tmp_path / "private" / "cal_unlabeled.pt").write_bytes(b"corrupted")
    with pytest.raises(verify.VerifierInfraError, match="SHA-256 mismatch"):
        verify.run_evaluation(
            hidden_data=hidden_data,
            manifest=manifest,
            private_models_dir=tmp_path / "private" / "models",
            private_cal_path=tmp_path / "private" / "cal_unlabeled.pt",
            public_data_dir=tmp_path / "public_data",
            candidate_pkg_dir=cand_pkg,
            worker_path=WORKER_PY,
            public_model_path=PUBLIC_MODEL_PY,
            work_root=tmp_path / "work2",
            app_root=tmp_path / "app",
            logs_dir=tmp_path / "logs2",
            device="cpu",
            drop_privileges=False,
        )
