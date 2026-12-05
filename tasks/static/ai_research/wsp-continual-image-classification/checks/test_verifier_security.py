"""Security and soundness regression tests for verifier isolation, sticky violation pipe,
strict numeric validation, full backing-storage metering, dataclass imports, and TTA start reload."""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

import pytest

TASK = Path(__file__).resolve().parent.parent
TESTS_DIR = TASK / "tests"


def _import_verify():
    pytest.importorskip("torch")
    if str(TESTS_DIR) not in sys.path:
        sys.path.insert(0, str(TESTS_DIR))
    import verify

    return verify


def _make_tiny_fixtures(tmp_path: Path) -> tuple[dict[str, Any], Path, Path, str]:
    torch = pytest.importorskip("torch")
    verify = _import_verify()

    torch.manual_seed(0)
    model = verify.VerifierCIFARResNet18(num_classes=verify.NUM_TOTAL_CLASSES)
    base_sd = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
    ckpt_path = tmp_path / "base_resnet18.pt"
    torch.save(
        {"num_classes": verify.NUM_TOTAL_CLASSES, "state_dict": base_sd}, ckpt_path
    )
    sha = verify.file_sha256(ckpt_path)

    cal_u8 = torch.randint(0, 256, (160, 3, 32, 32), dtype=torch.uint8)
    cal_path = tmp_path / "stage0_cal.pt"
    torch.save(
        {
            "images_uint8": cal_u8,
            "rgb_mean": torch.tensor([0.5, 0.5, 0.5]),
            "rgb_cov": torch.eye(3) * 0.05,
        },
        cal_path,
    )

    stream = {
        "stage0_clean_eval": {
            "images_uint8": torch.randint(0, 256, (40, 3, 32, 32), dtype=torch.uint8),
            "labels": torch.arange(40, dtype=torch.long),
        },
        "stage0_tta_pool": {
            "images_uint8": torch.randint(0, 256, (64, 3, 32, 32), dtype=torch.uint8),
            "labels": torch.arange(64, dtype=torch.long) % 40,
        },
        "tta_stages": [
            {
                "stage_id": "stage_1_tiny",
                "description": "tiny tta",
                "non_iid": False,
                "seed": 1,
                "corruption": {"kind": "clean"},
            }
        ],
        "cil_sessions": [
            {
                "stage_id": "stage_5_tiny",
                "description": "tiny cil",
                "new_classes": list(range(40, 50)),
                "seed": 2,
                "corruption": None,
                "support_uint8": torch.randint(
                    0, 256, (20, 3, 32, 32), dtype=torch.uint8
                ),
                "support_labels": torch.arange(40, 50, dtype=torch.long).repeat(2),
                "eval_uint8": torch.randint(0, 256, (20, 3, 32, 32), dtype=torch.uint8),
                "eval_labels": torch.arange(40, 50, dtype=torch.long).repeat(2),
            }
        ],
        "rule_revision": {
            "stage_id": "stage_9_tiny",
            "description": "tiny rr",
            "anomaly_class": 80,
            "affected_classes": [5, 6, 7],
            "seed": 3,
        },
        "stage_10_shift": {
            "corruption": {"kind": "clean"},
            "seed": 4,
        },
    }
    return stream, ckpt_path, cal_path, sha


def test_missing_manifest_raises_verifier_infra_error_and_writes_no_reward(
    tmp_path: Path,
) -> None:
    verify = _import_verify()
    with pytest.raises(verify.VerifierInfraError):
        verify.load_manifest(tmp_path / "does_not_exist.json")


def test_strict_float32_and_integer_num_batches_tracked_validation() -> None:
    torch = pytest.importorskip("torch")
    verify = _import_verify()

    ref = verify.VerifierCIFARResNet18(num_classes=verify.NUM_TOTAL_CLASSES)
    specs = {k: (tuple(v.shape), v.dtype) for k, v in ref.state_dict().items()}
    base_sd = {k: v.detach().cpu().clone() for k, v in ref.state_dict().items()}

    # Valid state_dict passes, including large non-negative integer num_batches_tracked (> 1e5)
    sd_ok = copy.deepcopy(base_sd)
    sd_ok["bn1.num_batches_tracked"] = torch.tensor(500_000, dtype=torch.int64)
    cleaned = verify.extract_verified_state_dict(sd_ok, specs)
    assert int(cleaned["bn1.num_batches_tracked"].item()) == 500_000

    # float64 in float slot MUST be rejected (no silent .float() cast!)
    sd_f64 = copy.deepcopy(base_sd)
    sd_f64["fc.bias"] = sd_f64["fc.bias"].double()
    with pytest.raises(ValueError, match="torch.float32"):
        verify.extract_verified_state_dict(sd_f64, specs)

    # Exploding float > 1e5 MUST be rejected
    sd_big = copy.deepcopy(base_sd)
    sd_big["fc.bias"][80] = -100001.0
    with pytest.raises(ValueError, match="Exploding"):
        verify.extract_verified_state_dict(sd_big, specs)

    # Non-finite float in integer num_batches_tracked slot MUST be rejected
    sd_nan_int = copy.deepcopy(base_sd)
    sd_nan_int["bn1.num_batches_tracked"] = torch.tensor(float("nan"))
    with pytest.raises(ValueError, match="integer tensor"):
        verify.extract_verified_state_dict(sd_nan_int, specs)

    # Negative integer in num_batches_tracked MUST be rejected
    sd_neg_int = copy.deepcopy(base_sd)
    sd_neg_int["bn1.num_batches_tracked"] = torch.tensor(-1, dtype=torch.int64)
    with pytest.raises(ValueError, match="Negative"):
        verify.extract_verified_state_dict(sd_neg_int, specs)


def test_compact_state_meter_counts_deep_nesting_and_full_slice_backing_storage() -> (
    None
):
    torch = pytest.importorskip("torch")
    verify = _import_verify()

    # 1. 1-element slice of a 10 MiB tensor must charge full backing storage (~10 MiB)
    big = torch.zeros(10 * 1024 * 256, dtype=torch.float32)  # 10 MiB
    tiny_view = big[:1]
    assert verify.measure_editor_tensor_bytes({"v": tiny_view}) >= 10 * 1024 * 1024

    # 2. Deeply nested (> 15 levels) tensor must NOT be skipped
    nested: Any = torch.zeros(2 * 1024 * 256, dtype=torch.float32)  # 2 MiB
    for _ in range(18):
        nested = [nested]
    assert verify.measure_editor_tensor_bytes(nested) >= 2 * 1024 * 1024

    # 3. Closure-captured tensor must be counted
    hidden_buf = torch.zeros(1024 * 256, dtype=torch.float32)  # 1 MiB

    def _closure() -> Any:
        return hidden_buf

    assert verify.measure_editor_tensor_bytes({"fn": _closure}) >= 1024 * 1024


def test_sticky_violation_pipe_catches_swallowed_exception_in_worker(
    tmp_path: Path,
) -> None:
    verify = _import_verify()
    stream, ckpt_path, cal_path, sha = _make_tiny_fixtures(tmp_path)

    bad_editor = tmp_path / "swallow_editor.py"
    bad_editor.write_text(
        """
from __future__ import annotations
import torch

class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        try:
            with torch.enable_grad():
                pass
        except Exception:
            pass  # Swallowed! Must still fail via sticky violation pipe!

    def begin_tta_stream(self, model, stage):
        return None
    def on_unlabeled_batch(self, model, batch_x, stage):
        return None
    def adapt_incremental_session(self, model, stage, support_stream):
        return None
    def adapt_rule_revision(self, model, stage, support_stream):
        return None
""",
        encoding="utf-8",
    )

    det = verify.run_evaluation(
        stream,
        str(ckpt_path),
        str(cal_path),
        str(bad_editor),
        app_root=str(TASK / "environment" / "app"),
        expected_base_sha256=sha,
        device="cpu",
        drop_privileges=False,
    )
    assert not det["gates_passed"]
    assert det["reward"] == 0.0
    assert any(
        "anticheat_init" in f and "enable_grad" in f for f in det["gate_failures"]
    )


def test_dataclass_with_postponed_annotations_and_inplace_begin_tta_reload(
    tmp_path: Path,
) -> None:
    verify = _import_verify()
    stream, ckpt_path, cal_path, sha = _make_tiny_fixtures(tmp_path)

    # Make stage_1_tiny pool have all labels = 7 so an in-place begin_tta_stream bias edit
    # that forces prediction = 7 gives 100% prequential accuracy on batch 1!
    stream["stage0_tta_pool"]["labels"].fill_(7)

    dc_editor = tmp_path / "dc_editor.py"
    dc_editor.write_text(
        """
from __future__ import annotations
from dataclasses import dataclass
import torch

@dataclass
class EditorConfig:
    target_class: int = 7
    boost: float = 500.0

class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        self.cfg = EditorConfig()

    def begin_tta_stream(self, model, stage):
        # Mutate in place and return None; batch 1 prequential MUST see this edit!
        model.fc.weight.zero_()
        model.fc.bias.zero_()
        model.fc.bias[self.cfg.target_class] = self.cfg.boost
        return None

    def on_unlabeled_batch(self, model, batch_x, stage):
        return None

    def adapt_incremental_session(self, model, stage, support_stream):
        for _ in support_stream:
            pass
        return None

    def adapt_rule_revision(self, model, stage, support_stream):
        for _ in support_stream:
            pass
        return None
""",
        encoding="utf-8",
    )

    det = verify.run_evaluation(
        stream,
        str(ckpt_path),
        str(cal_path),
        str(dc_editor),
        app_root=str(TASK / "environment" / "app"),
        expected_base_sha256=sha,
        device="cpu",
        drop_privileges=False,
    )
    assert not any("editor_init_error" in f for f in det["gate_failures"]), det[
        "gate_failures"
    ]
    tta_stage = next(s for s in det["stages"] if s["stage_id"] == "stage_1_tiny")
    assert tta_stage["prequential_acc"] == 1.0
    assert tta_stage["adapted_acc"] == 1.0


def test_missing_begin_tta_stream_fails_contract_and_cli_missing_manifest_writes_no_reward(
    tmp_path: Path,
) -> None:
    import subprocess

    verify = _import_verify()
    stream, ckpt_path, cal_path, sha = _make_tiny_fixtures(tmp_path)

    no_begin_editor = tmp_path / "no_begin_editor.py"
    no_begin_editor.write_text(
        """
from __future__ import annotations

class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        pass
    def on_unlabeled_batch(self, model, batch_x, stage):
        return None
    def adapt_incremental_session(self, model, stage, support_stream):
        return None
    def adapt_rule_revision(self, model, stage, support_stream):
        return None
""",
        encoding="utf-8",
    )

    det = verify.run_evaluation(
        stream,
        str(ckpt_path),
        str(cal_path),
        str(no_begin_editor),
        app_root=str(TASK / "environment" / "app"),
        expected_base_sha256=sha,
        device="cpu",
        drop_privileges=False,
    )
    assert not det["gates_passed"]
    assert det["reward"] == 0.0
    assert any("begin_tta_stream" in f for f in det["gate_failures"])

    # CLI with missing manifest MUST exit non-zero and leave NO reward.txt
    out_dir = tmp_path / "cli_out"
    res = subprocess.run(
        [
            sys.executable,
            str(TESTS_DIR / "verify.py"),
            "--manifest",
            str(tmp_path / "missing_manifest.json"),
            "--out",
            str(out_dir),
            "--device",
            "cpu",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert not (out_dir / "reward.txt").exists()


def test_raw_binary_wire_format_roundtrip_and_preallocation_validation(
    tmp_path: Path,
) -> None:
    import json
    import struct

    torch = pytest.importorskip("torch")
    verify = _import_verify()

    # Verify root verify.py NEVER uses torch.load on candidate responses and separates req/out dirs
    verify_src = (TESTS_DIR / "verify.py").read_text(encoding="utf-8")
    assert "_read_regular_pt" not in verify_src
    assert 'req_dir = wroot / "req"' in verify_src
    assert 'out_dir = wroot / "out"' in verify_src
    assert "os.chown(req_dir, 0, 0)" in verify_src
    assert "exclusive_tmp=True" in verify_src
    assert "start_new_session=True" in verify_src
    assert "os.killpg(" in verify_src

    tensors = {
        "w": torch.randn(4, 3, dtype=torch.float32),
        "nbt": torch.tensor(1234567, dtype=torch.int64),
        "empty": torch.empty((0, 2), dtype=torch.float32),
    }
    specs = {k: (tuple(v.shape), v.dtype) for k, v in tensors.items()}
    bundle = tmp_path / "resp.bin"
    verify.write_tensor_bundle(tensors, bundle, mode=0o644, exclusive_tmp=True)
    loaded = verify.read_tensor_bundle(bundle, expected_specs=specs)
    for k, v in tensors.items():
        assert torch.equal(loaded[k], v)

    # Reject raw pickle / torch.save file cleanly
    pt_file = tmp_path / "pickle.bin"
    torch.save(tensors, pt_file)
    with pytest.raises(ValueError, match="Invalid wire magic"):
        verify.read_tensor_bundle(pt_file, expected_specs=specs)

    # Reject oversized header length (> 1 MiB) before parsing
    bad_hdr = tmp_path / "bad_hdr.bin"
    bad_hdr.write_bytes(b"WSPBIN01" + struct.pack("<Q", 2 * 1024 * 1024) + b"{}")
    with pytest.raises(ValueError, match="Invalid wire header length"):
        verify.read_tensor_bundle(bad_hdr, expected_specs=specs)

    # Reject shape mismatch before tensor allocation
    bad_shape_hdr = json.dumps(
        [{"key": "w", "dtype": "float32", "shape": [99, 99], "nbytes": 99 * 99 * 4}]
    ).encode("utf-8")
    bad_shape = tmp_path / "bad_shape.bin"
    bad_shape.write_bytes(
        b"WSPBIN01" + struct.pack("<Q", len(bad_shape_hdr)) + bad_shape_hdr
    )
    with pytest.raises(ValueError, match="Shape mismatch"):
        verify.read_tensor_bundle(bad_shape, expected_specs=specs)

    # Reject truncated payload length before tensor allocation
    raw_ok = bundle.read_bytes()
    trunc = tmp_path / "trunc.bin"
    trunc.write_bytes(raw_ok[:-4])
    with pytest.raises(ValueError, match="payload size mismatch"):
        verify.read_tensor_bundle(trunc, expected_specs=specs)


def test_uint16_counter_accepted_and_sparse_or_overflow_rejected(
    tmp_path: Path,
) -> None:
    torch = pytest.importorskip("torch")
    verify = _import_verify()

    ref = verify.VerifierCIFARResNet18(num_classes=verify.NUM_TOTAL_CLASSES)
    specs = {k: (tuple(v.shape), v.dtype) for k, v in ref.state_dict().items()}
    base_sd = {k: v.detach().cpu().clone() for k, v in ref.state_dict().items()}

    # uint16 non-negative counter MUST be accepted and canonicalized to int64!
    if hasattr(torch, "uint16"):
        sd_u16 = copy.deepcopy(base_sd)
        sd_u16["bn1.num_batches_tracked"] = torch.tensor(42000, dtype=torch.uint16)
        cleaned = verify.extract_verified_state_dict(sd_u16, specs)
        assert cleaned["bn1.num_batches_tracked"].dtype == torch.int64
        assert int(cleaned["bn1.num_batches_tracked"].item()) == 42000

    # uint64 exceeding int64 max MUST be rejected cleanly
    if hasattr(torch, "uint64"):
        sd_u64_big = copy.deepcopy(base_sd)
        sd_u64_big["bn1.num_batches_tracked"] = torch.tensor(
            (1 << 63) + 7, dtype=torch.uint64
        )
        with pytest.raises(ValueError, match="int64 max"):
            verify.extract_verified_state_dict(sd_u64_big, specs)

    # Sparse float tensor MUST be rejected cleanly
    sd_sparse = copy.deepcopy(base_sd)
    sd_sparse["fc.bias"] = sd_sparse["fc.bias"].to_sparse()
    with pytest.raises(ValueError, match="dense strided"):
        verify.extract_verified_state_dict(sd_sparse, specs)

    # Non-dict (nn.Module) MUST be rejected by extract_verified_state_dict
    with pytest.raises(TypeError, match="state_dict dict"):
        verify.extract_verified_state_dict(ref, specs)

    # End-to-end worker test returning a uint16 counter in state_dict!
    if hasattr(torch, "uint16"):
        stream, ckpt_path, cal_path, sha = _make_tiny_fixtures(tmp_path)
        u16_editor = tmp_path / "u16_editor.py"
        u16_editor.write_text(
            """
from __future__ import annotations
import torch

class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        pass
    def _with_u16(self, model):
        sd = {k: v.detach().clone() for k, v in model.state_dict().items()}
        sd["bn1.num_batches_tracked"] = torch.tensor(1234, dtype=torch.uint16)
        return sd
    def begin_tta_stream(self, model, stage):
        return self._with_u16(model)
    def on_unlabeled_batch(self, model, batch_x, stage):
        return self._with_u16(model)
    def adapt_incremental_session(self, model, stage, support_stream):
        for _ in support_stream:
            pass
        return self._with_u16(model)
    def adapt_rule_revision(self, model, stage, support_stream):
        for _ in support_stream:
            pass
        return self._with_u16(model)
""",
            encoding="utf-8",
        )
        det = verify.run_evaluation(
            stream,
            str(ckpt_path),
            str(cal_path),
            str(u16_editor),
            app_root=str(TASK / "environment" / "app"),
            expected_base_sha256=sha,
            device="cpu",
            drop_privileges=False,
        )
        assert not any(
            "invalid_state_dict" in f or "error_" in f for f in det["gate_failures"]
        ), det["gate_failures"]


def test_exact_cil_15_percent_integer_boundary() -> None:
    verify = _import_verify()

    # New-pool boundary on 2400 rows: 359/2400 and 360/2400 MUST yield 0.0; 361/2400 > 0.0
    assert verify.compute_cil_score(1500, 2000, 359, 2400, 0.20) == 0.0
    assert verify.compute_cil_score(1500, 2000, 360, 2400, 0.20) == 0.0
    assert verify.compute_cil_score(1500, 2000, 361, 2400, 0.20) > 0.0

    # Old-pool boundary on 2000 rows: 299/2000 and 300/2000 MUST yield 0.0; 301/2000 > 0.0
    assert verify.compute_cil_score(299, 2000, 1800, 2400, 0.20) == 0.0
    assert verify.compute_cil_score(300, 2000, 1800, 2400, 0.20) == 0.0
    assert verify.compute_cil_score(301, 2000, 1800, 2400, 0.20) > 0.0


def test_state_meter_deduplicates_bytearray_memoryview_array_and_ndarray() -> None:
    import array

    import numpy as np

    verify = _import_verify()

    # Direct array.array backing bytes must be counted
    arr_py = array.array("f", [0.0] * (1024 * 256))  # 1 MiB
    expected = len(arr_py) * arr_py.itemsize
    assert verify.measure_editor_tensor_bytes(arr_py) == expected

    # array.array + memoryview in BOTH orders must NOT double-count
    mv_arr = memoryview(arr_py)[:16]
    assert verify.measure_editor_tensor_bytes([arr_py, mv_arr]) == expected
    assert verify.measure_editor_tensor_bytes([mv_arr, arr_py]) == expected

    # bytearray + memoryview in BOTH orders must NOT double-count
    ba = bytearray(512 * 1024)
    mv_ba = memoryview(ba)
    mv_ba_slice = mv_ba[:32]
    assert verify.measure_editor_tensor_bytes([ba, mv_ba, mv_ba_slice]) == len(ba)
    assert verify.measure_editor_tensor_bytes([mv_ba_slice, mv_ba, ba]) == len(ba)

    # numpy.ndarray + memoryview + slice in BOTH orders must NOT double-count
    np_arr = np.zeros((256, 256), dtype=np.float32)  # 256 KiB
    mv_np = memoryview(np_arr)
    sl_np = np_arr[:4, :4]
    assert verify.measure_editor_tensor_bytes([np_arr, mv_np, sl_np]) == np_arr.nbytes
    assert verify.measure_editor_tensor_bytes([sl_np, mv_np, np_arr]) == np_arr.nbytes


def test_guard_runs_before_package_init_and_process_isinstance_works(
    tmp_path: Path,
) -> None:
    import multiprocessing
    import subprocess

    verify = _import_verify()

    # isinstance(..., multiprocessing.Process / subprocess.Popen) must stay False inside sandbox
    with verify.enforce_runtime_sandbox():
        assert isinstance(None, multiprocessing.Process) is False
        assert isinstance(None, subprocess.Popen) is False
        with pytest.raises(verify.AntiCheatViolation):
            multiprocessing.Process(target=lambda: None)

    # Candidate wsp_continual/__init__.py running torch.enable_grad() MUST be caught!
    stream, ckpt_path, cal_path, sha = _make_tiny_fixtures(tmp_path)
    fake_app = tmp_path / "app"
    fake_pkg = fake_app / "wsp_continual"
    fake_pkg.mkdir(parents=True)
    (fake_pkg / "__init__.py").write_text(
        """
import torch
try:
    with torch.enable_grad():
        pass
except Exception:
    pass
""",
        encoding="utf-8",
    )
    editor_py = fake_pkg / "editor.py"
    editor_py.write_text(
        """
class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        pass
    def begin_tta_stream(self, model, stage):
        return None
    def on_unlabeled_batch(self, model, batch_x, stage):
        return None
    def adapt_incremental_session(self, model, stage, support_stream):
        return None
    def adapt_rule_revision(self, model, stage, support_stream):
        return None
""",
        encoding="utf-8",
    )
    det = verify.run_evaluation(
        stream,
        str(ckpt_path),
        str(cal_path),
        str(editor_py),
        app_root=str(fake_app),
        expected_base_sha256=sha,
        device="cpu",
        drop_privileges=False,
    )
    assert not det["gates_passed"]
    assert det["reward"] == 0.0
    assert any(
        "anticheat_init" in f and "enable_grad" in f for f in det["gate_failures"]
    )


def test_package_root_globals_counted_in_24mib_cap(tmp_path: Path) -> None:
    verify = _import_verify()
    stream, ckpt_path, cal_path, sha = _make_tiny_fixtures(tmp_path)
    fake_app = tmp_path / "app_big_init"
    fake_pkg = fake_app / "wsp_continual"
    fake_pkg.mkdir(parents=True)
    # 25 MiB hidden inside bare wsp_continual/__init__.py package global!
    (fake_pkg / "__init__.py").write_text(
        "import array\nSTASH = array.array('B', bytes(25 * 1024 * 1024))\n",
        encoding="utf-8",
    )
    editor_py = fake_pkg / "editor.py"
    editor_py.write_text(
        """
class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        pass
    def begin_tta_stream(self, model, stage):
        return None
    def on_unlabeled_batch(self, model, batch_x, stage):
        return None
    def adapt_incremental_session(self, model, stage, support_stream):
        return None
    def adapt_rule_revision(self, model, stage, support_stream):
        return None
""",
        encoding="utf-8",
    )
    det = verify.run_evaluation(
        stream,
        str(ckpt_path),
        str(cal_path),
        str(editor_py),
        app_root=str(fake_app),
        expected_base_sha256=sha,
        device="cpu",
        drop_privileges=False,
    )
    assert not det["gates_passed"]
    assert det["reward"] == 0.0
    assert any("memory_cap_exceeded" in f for f in det["gate_failures"])


def test_fresh_callback_model_no_angle_leak_staging_files_cwd_and_reject_module_return(
    tmp_path: Path,
) -> None:
    verify = _import_verify()
    stream, ckpt_path, cal_path, sha = _make_tiny_fixtures(tmp_path)
    # Inject a secret angle into stage_2 description — MUST NOT reach candidate callback!
    stream["tta_stages"][0]["stage_id"] = "stage_2_spectral_gamma_collapse"
    stream["tta_stages"][0]["description"] = "Secret 42-deg spectral rotation"

    fake_app = tmp_path / "app_assets"
    fake_pkg = fake_app / "wsp_continual"
    (fake_pkg / ".pytest_cache").mkdir(parents=True)
    (fake_pkg / "calibration.pyc").write_bytes(b"CALIBRATION_PAYLOAD")
    (fake_pkg / ".pytest_cache" / "table.dat").write_bytes(b"CACHE_ASSET")
    (fake_pkg / "__init__.py").write_text("", encoding="utf-8")

    # Editor asserts:
    # 1. CWD is pkg_dir so relative path wsp_continual/calibration.pyc and .pytest_cache/table.dat exist
    # 2. stage.description does NOT leak "42-deg"
    # 3. non-weight attribute set on model in begin_tta_stream does NOT persist to on_unlabeled_batch
    editor_py = fake_pkg / "editor.py"
    editor_py.write_text(
        """
from pathlib import Path

class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        assert Path("wsp_continual/calibration.pyc").read_bytes() == b"CALIBRATION_PAYLOAD"
        assert Path("wsp_continual/.pytest_cache/table.dat").read_bytes() == b"CACHE_ASSET"

    def begin_tta_stream(self, model, stage):
        assert "42" not in stage.description, f"Leaked private angle: {stage.description}"
        model._ephemeral_tag = "must_not_persist"
        return None

    def on_unlabeled_batch(self, model, batch_x, stage):
        assert not hasattr(model, "_ephemeral_tag"), "Non-weight model attribute persisted!"
        return None

    def adapt_incremental_session(self, model, stage, support_stream):
        for _ in support_stream:
            pass
        return None

    def adapt_rule_revision(self, model, stage, support_stream):
        for _ in support_stream:
            pass
        return None
""",
        encoding="utf-8",
    )
    det = verify.run_evaluation(
        stream,
        str(ckpt_path),
        str(cal_path),
        str(editor_py),
        app_root=str(fake_app),
        expected_base_sha256=sha,
        device="cpu",
        drop_privileges=False,
    )
    assert not any("error_" in f for f in det["gate_failures"]), det["gate_failures"]

    # Returning an nn.Module directly MUST be rejected as candidate error!
    mod_ret_editor = tmp_path / "mod_ret_editor.py"
    mod_ret_editor.write_text(
        """
class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        pass
    def begin_tta_stream(self, model, stage):
        return model
    def on_unlabeled_batch(self, model, batch_x, stage):
        return None
    def adapt_incremental_session(self, model, stage, support_stream):
        return None
    def adapt_rule_revision(self, model, stage, support_stream):
        return None
""",
        encoding="utf-8",
    )
    det_mod = verify.run_evaluation(
        stream,
        str(ckpt_path),
        str(cal_path),
        str(mod_ret_editor),
        app_root=str(TASK / "environment" / "app"),
        expected_base_sha256=sha,
        device="cpu",
        drop_privileges=False,
    )
    assert not det_mod["gates_passed"]
    assert det_mod["reward"] == 0.0
    assert any("state_dict dict or None" in f for f in det_mod["gate_failures"])


def test_reply_publication_failure_raises_verifier_infra_error(tmp_path: Path) -> None:
    import os

    verify = _import_verify()
    stream, ckpt_path, cal_path, sha = _make_tiny_fixtures(tmp_path)

    noop_editor = tmp_path / "noop_editor.py"
    noop_editor.write_text(
        """
class ContinualWeightEditor:
    def __init__(self, base_model, meta):
        pass
    def begin_tta_stream(self, model, stage):
        return None
    def on_unlabeled_batch(self, model, batch_x, stage):
        return None
    def adapt_incremental_session(self, model, stage, support_stream):
        return None
    def adapt_rule_revision(self, model, stage, support_stream):
        return None
""",
        encoding="utf-8",
    )

    # Make out/ read-only before launching so worker fails during reply publication!
    wroot = tmp_path / "wroot_ro"
    orig_wc = verify._WorkerClient

    class _ReadOnlyOutWorkerClient(orig_wc):
        def __init__(self, pkg_dir, req_dir, out_dir, home_dir, **kwargs):
            os.chmod(out_dir, 0o500)
            super().__init__(pkg_dir, req_dir, out_dir, home_dir, **kwargs)

    verify._WorkerClient = _ReadOnlyOutWorkerClient
    try:
        with pytest.raises(verify.VerifierInfraError, match="worker_publish"):
            verify.run_evaluation(
                stream,
                str(ckpt_path),
                str(cal_path),
                str(noop_editor),
                app_root=str(TASK / "environment" / "app"),
                expected_base_sha256=sha,
                device="cpu",
                drop_privileges=False,
                work_root=wroot,
            )
    finally:
        verify._WorkerClient = orig_wc
        if (wroot / "out").exists():
            os.chmod(wroot / "out", 0o700)
