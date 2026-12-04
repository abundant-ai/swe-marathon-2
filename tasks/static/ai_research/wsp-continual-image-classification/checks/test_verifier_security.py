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
