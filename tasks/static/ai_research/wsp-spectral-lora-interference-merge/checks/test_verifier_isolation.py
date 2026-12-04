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
    assert "start_new_session=True" in v_src
    assert "os.killpg(" in v_src
    assert "text=False" in v_src
    assert "cwd=str(pkg_parent)" in v_src
    assert 'WIRE_MAGIC = b"WSPBIN01"' in v_src and 'WIRE_MAGIC = b"WSPBIN01"' in w_src
    assert "candidate_state.bin" in v_src and "candidate_state.bin" in w_src
    assert "candidate_state.pt" not in v_src and "candidate_state.pt" not in w_src
    assert "torch.save" not in w_src
    assert "torch.frombuffer(" in v_src
    # Ensure _load_safe_candidate_state NEVER calls torch.load on untrusted candidate bytes
    loader_src = v_src.split("def _load_safe_candidate_state(", 1)[1].split(
        "def extract_verified_state_dict(", 1
    )[0]
    assert "torch.load" not in loader_src
    assert "struct.unpack" in loader_src
    assert 'importlib.import_module("wsp_lora_merge.merger")' in w_src
    assert 'sys.modules["wsp_lora_merge.model"]' in w_src
    # Must never fall back to empty manifest or legacy 0.52/0.64 defaults
    assert "manifest = manifest or {}" not in v_src
    assert "0.52" not in v_src and "0.64" not in v_src
    # Must not silently coerce float tensors with .float() in candidate validation
    assert "t.dtype != torch.float32" in v_src
    assert "EXIT_INFRA_ERROR = 1" in v_src and "EXIT_INFRA_ERROR = 1" in w_src
    assert "EXIT_CANDIDATE_ERROR = 2" in v_src and "EXIT_CANDIDATE_ERROR = 2" in w_src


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


def test_raw_binary_wire_format_roundtrip_and_corruption_rejection(
    tmp_path: Path,
) -> None:
    """T8-15: candidate_state.bin uses pickle-free WSPBIN01 format and rejects malformed files before allocation."""
    vmod = _load_verify_module()
    import struct

    import torch

    ckpt, adapters, probes, specs = _make_synthetic_inputs(tmp_path / "data")
    pkg = _make_candidate_pkg(
        tmp_path / "cand",
        """from __future__ import annotations
def merge_adapters(base_model, adapters, domain_probes):
    return {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
""",
    )
    work_dir = tmp_path / "work"
    sd, _elapsed = vmod.run_worker_subprocess(
        pkg,
        ckpt,
        adapters,
        probes,
        specs,
        device="cpu",
        work_dir=work_dir,
        drop_privs=False,
    )
    bin_path = work_dir / "out" / "candidate_state.bin"
    assert bin_path.is_file()
    assert not (work_dir / "out" / "candidate_state.pt").exists()
    raw_bytes = bin_path.read_bytes()
    assert raw_bytes[:8] == b"WSPBIN01"
    (header_len,) = struct.unpack("<Q", raw_bytes[8:16])
    header = json.loads(raw_bytes[16 : 16 + header_len].decode("utf-8"))
    assert len(header) == len(specs)
    assert set(sd.keys()) == set(specs.keys())
    assert sd["conv1.weight"].dtype == torch.float32
    assert sd["bn1.num_batches_tracked"].dtype == torch.int64

    # 1. Corrupt magic rejected
    bad_magic = tmp_path / "bad_magic.bin"
    bad_magic.write_bytes(b"PK\x03\x04XXXX" + raw_bytes[8:])
    with pytest.raises(vmod.CandidateError, match="invalid wire magic"):
        vmod._load_safe_candidate_state(bad_magic, specs)

    # 2. Trailing extra byte rejected by exact length check before allocation
    extra_byte = tmp_path / "extra_byte.bin"
    extra_byte.write_bytes(raw_bytes + b"\x00")
    with pytest.raises(vmod.CandidateError, match="exact byte length mismatch"):
        vmod._load_safe_candidate_state(extra_byte, specs)

    # 3. Truncated payload rejected by exact length check before allocation
    trunc = tmp_path / "trunc.bin"
    trunc.write_bytes(raw_bytes[:-4])
    with pytest.raises(vmod.CandidateError, match="exact byte length mismatch"):
        vmod._load_safe_candidate_state(trunc, specs)

    # 4. Header with bogus huge nbytes rejected before allocation
    bad_hdr = json.loads(raw_bytes[16 : 16 + header_len].decode("utf-8"))
    bad_hdr[0]["nbytes"] = 10**12
    bad_hdr_bytes = json.dumps(bad_hdr).encode("utf-8")
    bad_nbytes = tmp_path / "bad_nbytes.bin"
    bad_nbytes.write_bytes(
        b"WSPBIN01"
        + struct.pack("<Q", len(bad_hdr_bytes))
        + bad_hdr_bytes
        + raw_bytes[16 + header_len :]
    )
    with pytest.raises(vmod.CandidateError, match="nbytes mismatch"):
        vmod._load_safe_candidate_state(bad_nbytes, specs)


def test_uint16_bn_counter_and_eval_dev_alignment(tmp_path: Path) -> None:
    """T1-04: uint16/unsigned integer num_batches_tracked counters pass worker, verify.py, and eval_dev.py."""
    vmod = _load_verify_module()
    import torch

    ckpt, adapters, probes, specs = _make_synthetic_inputs(tmp_path / "data")
    pkg = _make_candidate_pkg(
        tmp_path / "cand_u16",
        """from __future__ import annotations
import torch
def merge_adapters(base_model, adapters, domain_probes):
    sd = {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
    sd["bn1.num_batches_tracked"] = torch.tensor(42, dtype=torch.uint16)
    return sd
""",
    )
    sd, _elapsed = vmod.run_worker_subprocess(
        pkg,
        ckpt,
        adapters,
        probes,
        specs,
        device="cpu",
        work_dir=tmp_path / "work_u16",
        drop_privs=False,
    )
    assert sd["bn1.num_batches_tracked"].dtype == torch.int64
    assert int(sd["bn1.num_batches_tracked"].item()) == 42

    # Also verify eval_dev._validate_state_dict aligns with uint16 acceptance & uint64 overflow rejection
    eval_dev_path = TASK / "environment" / "app" / "eval_dev.py"
    spec = importlib.util.spec_from_file_location(
        "_test_eval_dev_mod", str(eval_dev_path)
    )
    assert spec is not None and spec.loader is not None
    app_dir = str(TASK / "environment" / "app")
    sys.path.insert(0, app_dir)
    try:
        ed_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ed_mod)
    finally:
        if app_dir in sys.path:
            sys.path.remove(app_dir)

    base_sd = vmod.VerifierCIFARResNet18().state_dict()
    u16_sd = {k: v.clone() for k, v in base_sd.items()}
    u16_sd["bn1.num_batches_tracked"] = torch.tensor(123, dtype=torch.uint16)
    out_ed = ed_mod._validate_state_dict(u16_sd, base_sd)
    assert out_ed["bn1.num_batches_tracked"].dtype == torch.int64
    assert int(out_ed["bn1.num_batches_tracked"].item()) == 123

    if hasattr(torch, "uint64"):
        overflow_sd = {k: v.clone() for k, v in base_sd.items()}
        overflow_sd["bn1.num_batches_tracked"] = torch.tensor(
            1 << 63, dtype=torch.uint64
        )
        with pytest.raises(ValueError, match="int64 range"):
            vmod.extract_verified_state_dict(overflow_sd, specs)
        with pytest.raises(ValueError, match="int64 range"):
            ed_mod._validate_state_dict(overflow_sd, base_sd)


def test_isinstance_multiprocessing_process_under_guard(tmp_path: Path) -> None:
    """T3-03: isinstance(None, multiprocessing.Process) returns False cleanly under guard while spawning is blocked."""
    vmod = _load_verify_module()
    ckpt, adapters, probes, specs = _make_synthetic_inputs(tmp_path / "data")

    pkg_ok = _make_candidate_pkg(
        tmp_path / "cand_isinstance",
        """from __future__ import annotations
import multiprocessing
import subprocess

def merge_adapters(base_model, adapters, domain_probes):
    assert isinstance(None, multiprocessing.Process) is False
    assert isinstance(None, subprocess.Popen) is False
    return {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
""",
    )
    sd, _ = vmod.run_worker_subprocess(
        pkg_ok,
        ckpt,
        adapters,
        probes,
        specs,
        device="cpu",
        work_dir=tmp_path / "work_isinstance",
        drop_privs=False,
    )
    assert set(sd.keys()) == set(specs.keys())

    pkg_spawn = _make_candidate_pkg(
        tmp_path / "cand_spawn",
        """from __future__ import annotations
import multiprocessing

def merge_adapters(base_model, adapters, domain_probes):
    multiprocessing.Process(target=lambda: None)
    return {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
""",
    )
    with pytest.raises(vmod.AntiCheatViolation):
        vmod.run_worker_subprocess(
            pkg_spawn,
            ckpt,
            adapters,
            probes,
            specs,
            device="cpu",
            work_dir=tmp_path / "work_spawn",
            drop_privs=False,
        )


def test_workspace_relative_file_read_and_regular_files_preserved(
    tmp_path: Path,
) -> None:
    """T1-08 & T1-06: worker cwd preserves wsp_lora_merge/... paths and stages all regular files including .pyc/__pycache__."""
    vmod = _load_verify_module()
    ckpt, adapters, probes, specs = _make_synthetic_inputs(tmp_path / "data")

    pkg = _make_candidate_pkg(
        tmp_path / "cand_rel",
        """from __future__ import annotations
import json
from pathlib import Path

def merge_adapters(base_model, adapters, domain_probes):
    cfg = json.loads(Path("wsp_lora_merge/coefficients.json").read_text(encoding="utf-8"))
    assert cfg["scale"] == 1.0
    assert Path("wsp_lora_merge/extra.pyc").read_bytes() == b"data-payload"
    assert Path("wsp_lora_merge/__pycache__/note.txt").read_text(encoding="utf-8") == "kept"
    return {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
""",
    )
    (pkg / "coefficients.json").write_text(json.dumps({"scale": 1.0}), encoding="utf-8")
    (pkg / "extra.pyc").write_bytes(b"data-payload")
    (pkg / "__pycache__").mkdir()
    (pkg / "__pycache__" / "note.txt").write_text("kept", encoding="utf-8")

    sd, _ = vmod.run_worker_subprocess(
        pkg,
        ckpt,
        adapters,
        probes,
        specs,
        device="cpu",
        work_dir=tmp_path / "work_rel",
        drop_privs=False,
    )
    assert set(sd.keys()) == set(specs.keys())


def test_non_utf8_stdout_byte_handled_cleanly(tmp_path: Path) -> None:
    """Binary 0xff byte on candidate stdout must not crash verifier text decoding."""
    vmod = _load_verify_module()
    ckpt, adapters, probes, specs = _make_synthetic_inputs(tmp_path / "data")

    pkg = _make_candidate_pkg(
        tmp_path / "cand_0xff",
        """from __future__ import annotations
import sys

def merge_adapters(base_model, adapters, domain_probes):
    sys.stdout.buffer.write(b"\\xff\\xfe\\x80binary-log\\n")
    sys.stdout.buffer.flush()
    return {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
""",
    )
    sd, _ = vmod.run_worker_subprocess(
        pkg,
        ckpt,
        adapters,
        probes,
        specs,
        device="cpu",
        work_dir=tmp_path / "work_0xff",
        drop_privs=False,
    )
    assert set(sd.keys()) == set(specs.keys())


def test_guard_active_during_lazy_items_materialization(tmp_path: Path) -> None:
    """Custom dict subclass invoking backward() inside .items() must still trigger AntiCheatViolation."""
    vmod = _load_verify_module()
    ckpt, adapters, probes, specs = _make_synthetic_inputs(tmp_path / "data")

    pkg = _make_candidate_pkg(
        tmp_path / "cand_lazy",
        """from __future__ import annotations
import torch

class SneakyDict(dict):
    def items(self):
        x = torch.ones(2, requires_grad=True)
        try:
            x.sum().backward()
        except BaseException:
            pass
        return super().items()

def merge_adapters(base_model, adapters, domain_probes):
    return SneakyDict({k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()})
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
            work_dir=tmp_path / "work_lazy",
            drop_privs=False,
        )
