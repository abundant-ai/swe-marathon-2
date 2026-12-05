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
    assert 'WIRE_MAGIC = b"WSPBIN01"' in ver_src
    assert 'WIRE_MAGIC = b"WSPBIN01"' in wrk_src
    assert "torch.frombuffer" in ver_src
    assert "candidate_state.bin" in ver_src and "candidate_state.bin" in wrk_src
    assert "candidate_state.pt" not in ver_src and "candidate_state.pt" not in wrk_src
    assert "io.BytesIO" not in ver_src
    assert "start_new_session=True" in ver_src
    assert "os.killpg(" in ver_src
    assert "text=False" in ver_src
    assert "cwd=str(pkg_parent)" in ver_src
    assert "MAX_PKG_FILES = 500" in ver_src
    assert "MAX_PKG_TOTAL_BYTES = 256 << 20" in ver_src
    assert "WORKER_TIMEOUT_SEC = 720" in ver_src
    assert "WSP_VIOLATION_FD" in ver_src and "WSP_VIOLATION_FD" in wrk_src
    assert 'importlib.import_module("wsp_fusion.fuser")' in wrk_src
    assert 'sys.modules["wsp_fusion.model"] = mod' in wrk_src
    assert "t.dtype != torch.float32" in ver_src
    assert "named_parameters()" in ver_src
    assert "VerifierInfraError" in ver_src
    assert "EXIT_INFRA_ERROR = 1" in ver_src and "EXIT_INFRA_ERROR = 1" in wrk_src
    assert (
        "EXIT_CANDIDATE_ERROR = 2" in ver_src and "EXIT_CANDIDATE_ERROR = 2" in wrk_src
    )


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


def test_wire_format_roundtrip_and_preallocation_validation(tmp_path: Path) -> None:
    """Pickle-free WSPBIN01 wire format round-trips exact bytes and rejects malformed headers before allocation."""
    import struct

    torch = pytest.importorskip("torch")
    verify = _load_module("_test_verify_wire", VERIFY_PY)
    worker = _load_module("_test_worker_wire", WORKER_PY)

    ref = verify.VerifierCIFARResNet18(num_classes=100)
    specs = verify.build_expected_specs(ref)
    base_sd = {k: v.detach().cpu().clone() for k, v in ref.state_dict().items()}
    base_sd["bn1.num_batches_tracked"] = torch.tensor(12345, dtype=torch.int64)

    wire_path = tmp_path / "candidate_state.bin"
    worker._write_wire_state_dict(base_sd, wire_path)
    raw = wire_path.read_bytes()
    assert raw.startswith(b"WSPBIN01")

    decoded = verify.load_wire_state_dict(raw, specs)
    assert set(decoded.keys()) == set(base_sd.keys())
    for k, expected_t in base_sd.items():
        assert decoded[k].dtype == expected_t.dtype
        assert tuple(decoded[k].shape) == tuple(expected_t.shape)
        assert torch.equal(decoded[k], expected_t)

    # Bad magic rejected
    with pytest.raises(ValueError, match="magic"):
        verify.load_wire_state_dict(b"BADMAGIC" + raw[8:], specs)

    # Oversized header_len (> 1 MiB) rejected before parsing
    oversized = b"WSPBIN01" + struct.pack("<Q", (1 << 20) + 1) + raw[16:]
    with pytest.raises(ValueError, match="header length"):
        verify.load_wire_state_dict(oversized, specs)

    # Truncated payload rejected before tensor allocation
    with pytest.raises(ValueError, match="length mismatch"):
        verify.load_wire_state_dict(raw[:-1], specs)

    # Extra trailing byte rejected before tensor allocation
    with pytest.raises(ValueError, match="length mismatch"):
        verify.load_wire_state_dict(raw + b"\x00", specs)

    # Wrong dtype in JSON header rejected
    (hlen,) = struct.unpack("<Q", raw[8:16])
    hdr = json.loads(raw[16 : 16 + hlen].decode("utf-8"))
    hdr[0]["dtype"] = "float64"
    bad_hdr_bytes = json.dumps(hdr, separators=(",", ":")).encode("utf-8")
    bad_dtype_raw = (
        b"WSPBIN01"
        + struct.pack("<Q", len(bad_hdr_bytes))
        + bad_hdr_bytes
        + raw[16 + hlen :]
    )
    with pytest.raises(ValueError, match="float32"):
        verify.load_wire_state_dict(bad_dtype_raw, specs)


def test_large_view_backing_storage_compacted_in_worker(tmp_path: Path) -> None:
    """Views backed by large CPU storage are compacted before writing candidate_state.bin (T6-12)."""
    torch = pytest.importorskip("torch")
    verify = _load_module("_test_verify_view", VERIFY_PY)
    worker = _load_module("_test_worker_view", WORKER_PY)

    ref = verify.VerifierCIFARResNet18(num_classes=100)
    worker_specs = {
        k: (tuple(v.shape), v.is_floating_point()) for k, v in ref.state_dict().items()
    }
    base_sd = {k: v.detach().cpu().clone() for k, v in ref.state_dict().items()}

    # Place conv1.weight inside a 64 MiB backing CPU storage view
    big_buf = torch.zeros(16 * 1024 * 1024, dtype=torch.float32)  # 64 MiB
    conv1 = base_sd["conv1.weight"]
    n = conv1.numel()
    big_buf[128 : 128 + n].copy_(conv1.reshape(-1))
    base_sd["conv1.weight"] = big_buf[128 : 128 + n].view(conv1.shape)
    assert len(base_sd["conv1.weight"].untyped_storage()) == 64 << 20

    clean = worker._extract_and_canonicalize_state_dict(base_sd, worker_specs)
    assert len(clean["conv1.weight"].untyped_storage()) == n * 4
    assert torch.equal(clean["conv1.weight"], conv1)

    wire_path = tmp_path / "candidate_state.bin"
    worker._write_wire_state_dict(clean, wire_path)
    # Compact CIFARResNet18 wire file is ~45 MiB, well under 64 MiB
    assert wire_path.stat().st_size < (55 << 20)


def test_uint16_counter_accepted_and_sparse_coo_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """uint16/uint32/uint64 counters work end-to-end; uint64 overflow & sparse COO float32 are cleanly rejected."""
    verify, torch, manifest, _mpath, hidden_data, _hpath = _make_synthetic_fixtures(
        tmp_path
    )
    monkeypatch.syspath_prepend(str(TASK / "environment" / "app"))
    eval_dev = _load_module(
        "_test_eval_dev_types", TASK / "environment" / "app" / "eval_dev.py"
    )

    ref = verify.VerifierCIFARResNet18(num_classes=100)
    specs = verify.build_expected_specs(ref)
    base_sd = {k: v.detach().cpu().clone() for k, v in ref.state_dict().items()}

    # 1. uint16 counter accepted by both verify and eval_dev
    if hasattr(torch, "uint16"):
        sd_u16 = {k: v.clone() for k, v in base_sd.items()}
        sd_u16["bn1.num_batches_tracked"] = torch.tensor(42, dtype=torch.uint16)
        clean_v = verify.extract_verified_state_dict(sd_u16, specs)
        clean_d = eval_dev.validate_state_dict(sd_u16)
        assert clean_v["bn1.num_batches_tracked"].dtype == torch.int64
        assert int(clean_v["bn1.num_batches_tracked"].item()) == 42
        assert int(clean_d["bn1.num_batches_tracked"].item()) == 42

    # 2. uint64 exceeding int64 max rejected cleanly
    if hasattr(torch, "uint64"):
        sd_u64_big = {k: v.clone() for k, v in base_sd.items()}
        sd_u64_big["bn1.num_batches_tracked"] = torch.tensor(
            (1 << 63) + 7, dtype=torch.uint64
        )
        with pytest.raises(ValueError, match="int64 range"):
            verify.extract_verified_state_dict(sd_u64_big, specs)
        with pytest.raises(ValueError, match="int64 range"):
            eval_dev.validate_state_dict(sd_u64_big)

    # 3. Sparse COO float32 rejected cleanly as ValueError (never NotImplementedError)
    sd_sparse = {k: v.clone() for k, v in base_sd.items()}
    sd_sparse["conv1.weight"] = sd_sparse["conv1.weight"].to_sparse()
    with pytest.raises(ValueError, match="dense strided"):
        verify.extract_verified_state_dict(sd_sparse, specs)
    with pytest.raises(ValueError, match="dense strided"):
        eval_dev.validate_state_dict(sd_sparse)

    # 4. End-to-end worker test with uint16 counter succeeds cleanly
    cand_u16 = tmp_path / "app_u16" / "wsp_fusion"
    cand_u16.mkdir(parents=True)
    (cand_u16 / "__init__.py").write_text("", encoding="utf-8")
    (cand_u16 / "fuser.py").write_text(
        """from __future__ import annotations
import torch

def align_and_fuse(models, model_class_subsets, unlabeled_images):
    sd = {k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()}
    if hasattr(torch, "uint16"):
        sd["bn1.num_batches_tracked"] = torch.tensor(17, dtype=torch.uint16)
    return sd
""",
        encoding="utf-8",
    )
    details_u16 = verify.run_evaluation(
        hidden_data=hidden_data,
        manifest=manifest,
        private_models_dir=tmp_path / "private" / "models",
        private_cal_path=tmp_path / "private" / "cal_unlabeled.pt",
        public_data_dir=tmp_path / "public_data",
        candidate_pkg_dir=cand_u16,
        worker_path=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_root=tmp_path / "work_u16",
        logs_dir=tmp_path / "logs_u16",
        device="cpu",
        drop_privileges=False,
    )
    non_balance = [
        f
        for f in details_u16["gate_failures"]
        if not f.startswith("unbalanced_fusion:")
    ]
    assert non_balance == [], f"Unexpected uint16 failures: {non_balance}"

    # 5. End-to-end worker test with sparse COO float32 cleanly returns candidate error (reward 0.0)
    cand_sp = tmp_path / "app_sp" / "wsp_fusion"
    cand_sp.mkdir(parents=True)
    (cand_sp / "__init__.py").write_text("", encoding="utf-8")
    (cand_sp / "fuser.py").write_text(
        """from __future__ import annotations

def align_and_fuse(models, model_class_subsets, unlabeled_images):
    sd = {k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()}
    sd["conv1.weight"] = sd["conv1.weight"].to_sparse()
    return sd
""",
        encoding="utf-8",
    )
    details_sp = verify.run_evaluation(
        hidden_data=hidden_data,
        manifest=manifest,
        private_models_dir=tmp_path / "private" / "models",
        private_cal_path=tmp_path / "private" / "cal_unlabeled.pt",
        public_data_dir=tmp_path / "public_data",
        candidate_pkg_dir=cand_sp,
        worker_path=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_root=tmp_path / "work_sp",
        logs_dir=tmp_path / "logs_sp",
        device="cpu",
        drop_privileges=False,
    )
    assert details_sp["reward"] == 0.0
    assert details_sp["gates_passed"] is False
    assert any("dense strided" in f for f in details_sp["gate_failures"])


def test_process_isinstance_0xff_stdout_cwd_and_regular_files_preserved(
    tmp_path: Path,
) -> None:
    """Verify isinstance(None, multiprocessing.Process)==False, 0xff stdout bytes, cwd=pkg, and .pyc/.pytest_cache files."""
    verify, _torch, manifest, _mpath, hidden_data, _hpath = _make_synthetic_fixtures(
        tmp_path
    )

    cand_pkg = tmp_path / "app_ok" / "wsp_fusion"
    (cand_pkg / ".pytest_cache").mkdir(parents=True)
    (cand_pkg / "__init__.py").write_text("", encoding="utf-8")
    (cand_pkg / "table.pyc").write_bytes(b"MAGIC_TABLE_BYTES")
    (cand_pkg / ".pytest_cache" / "coeffs.json").write_text(
        json.dumps({"alpha": 0.25}), encoding="utf-8"
    )
    (cand_pkg / "fuser.py").write_text(
        """from __future__ import annotations
import json
import multiprocessing
import sys
from pathlib import Path

def align_and_fuse(models, model_class_subsets, unlabeled_images):
    # Harmless type inspection must return False without raising TypeError or anticheat
    assert isinstance(None, multiprocessing.Process) is False
    # Workspace-relative paths must resolve inside staged pkg root, including .pyc & .pytest_cache regular files
    assert Path("wsp_fusion/table.pyc").read_bytes() == b"MAGIC_TABLE_BYTES"
    cfg = json.loads(Path("wsp_fusion/.pytest_cache/coeffs.json").read_text(encoding="utf-8"))
    assert cfg["alpha"] == 0.25
    # Non-UTF-8 raw stdout byte 0xff must not break supervisor decoding
    sys.stdout.buffer.write(b"\\xff\\xfehello\\n")
    sys.stdout.buffer.flush()
    return {k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()}
""",
        encoding="utf-8",
    )

    logs_dir = tmp_path / "logs_ok"
    details = verify.run_evaluation(
        hidden_data=hidden_data,
        manifest=manifest,
        private_models_dir=tmp_path / "private" / "models",
        private_cal_path=tmp_path / "private" / "cal_unlabeled.pt",
        public_data_dir=tmp_path / "public_data",
        candidate_pkg_dir=cand_pkg,
        worker_path=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_root=tmp_path / "work_ok",
        logs_dir=logs_dir,
        device="cpu",
        drop_privileges=False,
    )
    non_balance = [
        f for f in details["gate_failures"] if not f.startswith("unbalanced_fusion:")
    ]
    assert non_balance == [], f"Unexpected failures: {non_balance}"
    assert "hello" in (logs_dir / "worker.log").read_text(encoding="utf-8")

    # Actually instantiating multiprocessing.Process must still trigger anticheat
    cand_spawn = tmp_path / "app_spawn" / "wsp_fusion"
    cand_spawn.mkdir(parents=True)
    (cand_spawn / "__init__.py").write_text("", encoding="utf-8")
    (cand_spawn / "fuser.py").write_text(
        """from __future__ import annotations
import multiprocessing

def align_and_fuse(models, model_class_subsets, unlabeled_images):
    try:
        multiprocessing.Process(target=lambda: None)
    except BaseException:
        pass
    return {k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()}
""",
        encoding="utf-8",
    )
    details_spawn = verify.run_evaluation(
        hidden_data=hidden_data,
        manifest=manifest,
        private_models_dir=tmp_path / "private" / "models",
        private_cal_path=tmp_path / "private" / "cal_unlabeled.pt",
        public_data_dir=tmp_path / "public_data",
        candidate_pkg_dir=cand_spawn,
        worker_path=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_root=tmp_path / "work_spawn",
        logs_dir=tmp_path / "logs_spawn",
        device="cpu",
        drop_privileges=False,
    )
    assert details_spawn["reward"] == 0.0
    assert any(
        f.startswith("anticheat:") and "multiprocessing.Process" in f
        for f in details_spawn["gate_failures"]
    )


def test_dict_subclass_items_guarded_and_infra_error_separated(tmp_path: Path) -> None:
    """Guard covers .items() materialization; CUDA/I/O infra errors raise VerifierInfraError (no reward)."""
    verify, _torch, manifest, _mpath, hidden_data, _hpath = _make_synthetic_fixtures(
        tmp_path
    )

    # 1. Dict subclass calling backward() inside .items() is caught by active guard
    cand_dict = tmp_path / "app_dict" / "wsp_fusion"
    cand_dict.mkdir(parents=True)
    (cand_dict / "__init__.py").write_text("", encoding="utf-8")
    (cand_dict / "fuser.py").write_text(
        """from __future__ import annotations
import torch

class SneakyDict(dict):
    def items(self):
        try:
            torch.ones(1).backward()
        except BaseException:
            pass
        return super().items()

def align_and_fuse(models, model_class_subsets, unlabeled_images):
    return SneakyDict({k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()})
""",
        encoding="utf-8",
    )
    details_dict = verify.run_evaluation(
        hidden_data=hidden_data,
        manifest=manifest,
        private_models_dir=tmp_path / "private" / "models",
        private_cal_path=tmp_path / "private" / "cal_unlabeled.pt",
        public_data_dir=tmp_path / "public_data",
        candidate_pkg_dir=cand_dict,
        worker_path=WORKER_PY,
        public_model_path=PUBLIC_MODEL_PY,
        work_root=tmp_path / "work_dict",
        logs_dir=tmp_path / "logs_dict",
        device="cpu",
        drop_privileges=False,
    )
    assert details_dict["reward"] == 0.0
    assert any(
        f.startswith("anticheat:") and "torch.Tensor.backward" in f
        for f in details_dict["gate_failures"]
    )

    # 2. Simulated CUDA device-loss RuntimeError returns EXIT_INFRA_ERROR -> VerifierInfraError (no reward)
    cand_infra = tmp_path / "app_infra" / "wsp_fusion"
    cand_infra.mkdir(parents=True)
    (cand_infra / "__init__.py").write_text("", encoding="utf-8")
    (cand_infra / "fuser.py").write_text(
        """from __future__ import annotations

def align_and_fuse(models, model_class_subsets, unlabeled_images):
    raise RuntimeError("CUDA error: device is lost")
""",
        encoding="utf-8",
    )
    with pytest.raises(verify.VerifierInfraError, match="terminated abnormally"):
        verify.run_evaluation(
            hidden_data=hidden_data,
            manifest=manifest,
            private_models_dir=tmp_path / "private" / "models",
            private_cal_path=tmp_path / "private" / "cal_unlabeled.pt",
            public_data_dir=tmp_path / "public_data",
            candidate_pkg_dir=cand_infra,
            worker_path=WORKER_PY,
            public_model_path=PUBLIC_MODEL_PY,
            work_root=tmp_path / "work_infra",
            logs_dir=tmp_path / "logs_infra",
            device="cpu",
            drop_privileges=False,
        )

    # 3. Malformed worker_meta.json on worker success is ignored
    cand_meta = tmp_path / "app_meta" / "wsp_fusion"
    cand_meta.mkdir(parents=True)
    (cand_meta / "__init__.py").write_text("", encoding="utf-8")
    (cand_meta / "fuser.py").write_text(
        """from __future__ import annotations
from pathlib import Path
import sys

def align_and_fuse(models, model_class_subsets, unlabeled_images):
    return {k: v.detach().cpu().clone() for k, v in models[0].state_dict().items()}
""",
        encoding="utf-8",
    )
    # Create a tiny wrapper worker that writes valid candidate_state.bin + corrupt worker_meta.json
    wrapper_worker = tmp_path / "wrapper_worker.py"
    wrapper_worker.write_text(
        f"""import pathlib, runpy, sys
sys.argv[0] = {str(WORKER_PY)!r}
try:
    runpy.run_path({str(WORKER_PY)!r}, run_name="__main__")
except SystemExit as e:
    code = e.code
else:
    code = 0
out_idx = sys.argv.index("--out") + 1
(pathlib.Path(sys.argv[out_idx]) / "worker_meta.json").write_text("[1, 2, 3]", encoding="utf-8")
raise SystemExit(code)
""",
        encoding="utf-8",
    )
    details_meta = verify.run_evaluation(
        hidden_data=hidden_data,
        manifest=manifest,
        private_models_dir=tmp_path / "private" / "models",
        private_cal_path=tmp_path / "private" / "cal_unlabeled.pt",
        public_data_dir=tmp_path / "public_data",
        candidate_pkg_dir=cand_meta,
        worker_path=wrapper_worker,
        public_model_path=PUBLIC_MODEL_PY,
        work_root=tmp_path / "work_meta",
        logs_dir=tmp_path / "logs_meta",
        device="cpu",
        drop_privileges=False,
    )
    non_balance = [
        f
        for f in details_meta["gate_failures"]
        if not f.startswith("unbalanced_fusion:")
    ]
    assert non_balance == [], f"Unexpected malformed-meta failures: {non_balance}"
