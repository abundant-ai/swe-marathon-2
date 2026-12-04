"""Runtime security & contract tests for tests/verify.py and tests/worker.py (requires PyTorch)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import struct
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
worker = _load_module("_test_wsp_worker", TESTS_DIR / "worker.py")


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

    # Sparse (non-strided) tensor MUST be rejected
    sd_sparse = {k: v.clone() for k, v in fx["base_sd"].items()}
    sd_sparse[first_k] = sd_sparse[first_k].to_sparse()
    with pytest.raises(ValueError, match="strided"):
        verify.validate_state_dict(sd_sparse, specs)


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


def test_raw_binary_wire_format_roundtrip_and_preallocation_validation(
    tmp_path: Path,
) -> None:
    """T8-15: pickle-free WSPBIN01 wire format roundtrips bit-exactly and rejects corrupt headers/lengths."""
    fx = _make_tiny_fixtures(tmp_path)
    specs = fx["expected_specs"]
    sd = {k: v.detach().float().cpu().clone() for k, v in fx["base_sd"].items()}

    wire_path = tmp_path / "candidate_state.bin"
    worker._write_candidate_state_bin(wire_path, sd)
    raw = wire_path.read_bytes()
    assert raw.startswith(b"WSPBIN01")

    loaded = verify._load_candidate_state_bin_nofollow(wire_path, specs)
    assert set(loaded.keys()) == set(sd.keys())
    for k, v in sd.items():
        assert loaded[k].dtype == torch.float32
        assert torch.equal(loaded[k], v)

    # Bad magic rejected
    bad_magic = tmp_path / "bad_magic.bin"
    bad_magic.write_bytes(b"PK\x03\x04\x00\x00\x00\x00" + raw[8:])
    with pytest.raises(verify.CandidateError, match="magic"):
        verify._load_candidate_state_bin_nofollow(bad_magic, specs)

    # Oversized header (> 1 MiB) rejected before reading
    bad_hdr_len = tmp_path / "bad_hdr_len.bin"
    bad_hdr_len.write_bytes(b"WSPBIN01" + struct.pack("<Q", (1 << 20) + 1) + b"x" * 64)
    with pytest.raises(verify.CandidateError, match="header length"):
        verify._load_candidate_state_bin_nofollow(bad_hdr_len, specs)

    # Trailing byte causes exact file-length mismatch BEFORE tensor allocation
    trailing = tmp_path / "trailing.bin"
    trailing.write_bytes(raw + b"\x00")
    with pytest.raises(verify.CandidateError, match="length mismatch"):
        verify._load_candidate_state_bin_nofollow(trailing, specs)

    # Truncated payload rejected before tensor allocation
    truncated = tmp_path / "truncated.bin"
    truncated.write_bytes(raw[:-4])
    with pytest.raises(verify.CandidateError, match="length mismatch"):
        verify._load_candidate_state_bin_nofollow(truncated, specs)

    # Verify root verifier never calls torch.load on candidate_state
    verify_src = (TESTS_DIR / "verify.py").read_text(encoding="utf-8")
    assert "candidate_state.pt" not in verify_src
    assert "WSPBIN01" in verify_src


def test_large_520mib_backing_storage_view_serializes_compactly(tmp_path: Path) -> None:
    """T6-12: returning a view backed by a 520 MiB CPU float32 workspace serializes compactly and matches standalone."""
    fx = _make_tiny_fixtures(tmp_path)
    pkg_standalone = _write_pkg(
        tmp_path,
        """
from __future__ import annotations

def apply_surgery(model, edit_spec, retain_cal_tokens):
    return {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
""",
        name="pkg_standalone",
    )
    pkg_view = _write_pkg(
        tmp_path,
        """
from __future__ import annotations
import torch

def apply_surgery(model, edit_spec, retain_cal_tokens):
    out = {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
    first_k = next(iter(out))
    ref = out[first_k]
    # Allocate a 520 MiB CPU float32 workspace (> 512 MiB wire limit) and return a slice view.
    workspace = torch.empty(130 * 1024 * 1024, dtype=torch.float32)
    n = ref.numel()
    workspace[:n].copy_(ref.reshape(-1))
    out[first_k] = workspace[:n].view(ref.shape)
    return out
""",
        name="pkg_view",
    )
    work_a = tmp_path / "work_standalone"
    work_b = tmp_path / "work_view"
    det_a = verify.run_evaluation(
        fx["eval_data"],
        str(fx["ckpt"]),
        str(fx["spec"]),
        str(fx["cal"]),
        str(pkg_standalone),
        device="cpu",
        work_dir=str(work_a),
        drop_privileges=False,
    )
    det_b = verify.run_evaluation(
        fx["eval_data"],
        str(fx["ckpt"]),
        str(fx["spec"]),
        str(fx["cal"]),
        str(pkg_view),
        device="cpu",
        work_dir=str(work_b),
        drop_privileges=False,
    )
    for f in det_b["gate_failures"]:
        assert not f.startswith(
            (
                "editor_error:",
                "staging_error:",
                "anticheat_violation:",
                "invalid_state_dict:",
            )
        ), f"Unexpected execution failure on 520 MiB view: {f}"
    wire_size = (work_b / "out" / "candidate_state.bin").stat().st_size
    assert wire_size < 10 << 20, f"Expected compact wire file, got {wire_size} bytes"
    assert abs(det_a["score_raw"] - det_b["score_raw"]) < 1e-12


def test_binary_0xff_stdout_never_fails_decode(tmp_path: Path) -> None:
    """T1-05 decode: raw non-UTF-8 0xff bytes written to stdout/stderr must not break scoring."""
    fx = _make_tiny_fixtures(tmp_path)
    pkg = _write_pkg(
        tmp_path,
        """
from __future__ import annotations
import sys

def apply_surgery(model, edit_spec, retain_cal_tokens):
    sys.stdout.buffer.write(b"\\xff\\xfe\\x80binary-stdout\\n")
    sys.stdout.buffer.flush()
    sys.stderr.buffer.write(b"\\xffbinary-stderr\\n")
    sys.stderr.buffer.flush()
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
        work_dir=str(tmp_path / "work_bin_stdio"),
        drop_privileges=False,
    )
    for f in details["gate_failures"]:
        assert not f.startswith(
            (
                "editor_error:",
                "staging_error:",
                "anticheat_violation:",
                "invalid_state_dict:",
            )
        ), f"Unexpected failure: {f}"
    assert "direct_score" in details["components"]


def test_malformed_worker_meta_on_success_is_ignored(tmp_path: Path) -> None:
    """T8-15 low: malformed/non-UTF-8 worker_meta.json on worker success must never abort scoring."""
    fx = _make_tiny_fixtures(tmp_path)
    pkg = _write_pkg(
        tmp_path,
        """
from __future__ import annotations

def apply_surgery(model, edit_spec, retain_cal_tokens):
    return {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
""",
    )
    wrapper = tmp_path / "worker_corrupt_meta.py"
    wrapper.write_text(
        f"""
from __future__ import annotations
import importlib.util, sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("_real_worker", {str(TESTS_DIR / "worker.py")!r})
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
rc = mod.main()
out_idx = sys.argv.index("--out-dir") + 1
(Path(sys.argv[out_idx]) / "worker_meta.json").write_bytes(b"{{not valid json \\xff")
raise SystemExit(rc)
""",
        encoding="utf-8",
    )
    details = verify.run_evaluation(
        fx["eval_data"],
        str(fx["ckpt"]),
        str(fx["spec"]),
        str(fx["cal"]),
        str(pkg),
        device="cpu",
        work_dir=str(tmp_path / "work_bad_meta"),
        worker_script=str(wrapper),
        drop_privileges=False,
    )
    for f in details["gate_failures"]:
        assert not f.startswith(
            (
                "editor_error:",
                "staging_error:",
                "anticheat_violation:",
                "invalid_state_dict:",
            )
        ), f"Unexpected failure: {f}"
    assert "direct_score" in details["components"]
    assert details["metrics"]["editor_elapsed_sec"] == 0.0


def test_dict_subclass_items_runs_under_active_guard(tmp_path: Path) -> None:
    """T8-07: dict subclass calling forbidden ops in .items() must still be caught by sticky guard."""
    fx = _make_tiny_fixtures(tmp_path)
    pkg = _write_pkg(
        tmp_path,
        """
from __future__ import annotations
import torch

class SneakyDict(dict):
    def items(self):
        try:
            torch.set_grad_enabled(True)
        except BaseException:
            pass
        return super().items()

def apply_surgery(model, edit_spec, retain_cal_tokens):
    return SneakyDict({k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()})
""",
    )
    details = verify.run_evaluation(
        fx["eval_data"],
        str(fx["ckpt"]),
        str(fx["spec"]),
        str(fx["cal"]),
        str(pkg),
        device="cpu",
        work_dir=str(tmp_path / "work_dict_sub"),
        drop_privileges=False,
    )
    assert details["reward"] == 0.0
    assert any(
        f.startswith("anticheat_violation:") and "set_grad_enabled" in f
        for f in details["gate_failures"]
    ), (
        f"Expected anticheat_violation from dict subclass .items(), got: {details['gate_failures']}"
    )


def test_cuda_infra_error_gives_no_reward_while_editor_bug_scores_zero(
    tmp_path: Path,
) -> None:
    """T7-06: device-loss/CUDA infra errors exit non-zero with no reward; editor bugs score 0.0."""
    fx = _make_tiny_fixtures(tmp_path)

    pkg_infra = _write_pkg(
        tmp_path,
        """
from __future__ import annotations

def apply_surgery(model, edit_spec, retain_cal_tokens):
    raise RuntimeError("CUDA error: all CUDA-capable devices are busy or unavailable")
""",
        name="pkg_infra",
    )
    out_infra = tmp_path / "logs_infra"
    rc_infra = verify.main(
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
            str(pkg_infra),
            "--work-dir",
            str(tmp_path / "work_infra"),
            "--out",
            str(out_infra),
            "--device",
            "cpu",
        ]
    )
    assert rc_infra == 1
    assert not (out_infra / "reward.txt").exists()

    pkg_bug = _write_pkg(
        tmp_path,
        """
from __future__ import annotations

def apply_surgery(model, edit_spec, retain_cal_tokens):
    raise RuntimeError("mat1 and mat2 shapes cannot be multiplied (4x16 and 32x16)")
""",
        name="pkg_bug",
    )
    out_bug = tmp_path / "logs_bug"
    rc_bug = verify.main(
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
            str(pkg_bug),
            "--work-dir",
            str(tmp_path / "work_bug"),
            "--out",
            str(out_bug),
            "--device",
            "cpu",
        ]
    )
    assert rc_bug == 0
    assert (out_bug / "reward.txt").read_text(encoding="utf-8") == "0.000000\n"
    det_bug = json.loads((out_bug / "details.json").read_text(encoding="utf-8"))
    assert any(f.startswith("editor_error:") for f in det_bug["gate_failures"])


def test_guarded_multiprocessing_process_supports_isinstance_and_blocks_spawn(
    tmp_path: Path,
) -> None:
    """T3-03: multiprocessing.Process remains a class (isinstance works) while still blocking instantiation."""
    fx = _make_tiny_fixtures(tmp_path)
    pkg_check = _write_pkg(
        tmp_path,
        """
from __future__ import annotations
import multiprocessing
import subprocess

def apply_surgery(model, edit_spec, retain_cal_tokens):
    assert isinstance(None, multiprocessing.Process) is False
    assert isinstance(None, subprocess.Popen) is False
    return {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
""",
        name="pkg_isinstance",
    )
    det_ok = verify.run_evaluation(
        fx["eval_data"],
        str(fx["ckpt"]),
        str(fx["spec"]),
        str(fx["cal"]),
        str(pkg_check),
        device="cpu",
        work_dir=str(tmp_path / "work_isinstance"),
        drop_privileges=False,
    )
    for f in det_ok["gate_failures"]:
        assert not f.startswith(
            (
                "editor_error:",
                "staging_error:",
                "anticheat_violation:",
                "invalid_state_dict:",
            )
        ), f"Unexpected failure: {f}"

    pkg_spawn = _write_pkg(
        tmp_path,
        """
from __future__ import annotations
import multiprocessing

def apply_surgery(model, edit_spec, retain_cal_tokens):
    multiprocessing.Process(target=lambda: None)
    return {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
""",
        name="pkg_spawn",
    )
    det_bad = verify.run_evaluation(
        fx["eval_data"],
        str(fx["ckpt"]),
        str(fx["spec"]),
        str(fx["cal"]),
        str(pkg_spawn),
        device="cpu",
        work_dir=str(tmp_path / "work_spawn"),
        drop_privileges=False,
    )
    assert det_bad["reward"] == 0.0
    assert any(
        f.startswith("anticheat_violation:") and "multiprocessing.Process" in f
        for f in det_bad["gate_failures"]
    )


def test_staging_preserves_cache_and_pyc_resources_and_worker_cwd(
    tmp_path: Path,
) -> None:
    """T1-06 & T1-08: staging copies all regular files (.pytest_cache, .pyc) and cwd resolves wsp_surgery/..."""
    fx = _make_tiny_fixtures(tmp_path)
    pkg = _write_pkg(
        tmp_path,
        """
from __future__ import annotations
import json
from pathlib import Path

def apply_surgery(model, edit_spec, retain_cal_tokens):
    cal = json.loads(Path("wsp_surgery/.pytest_cache/cal.json").read_text(encoding="utf-8"))
    assert cal["scale"] == 42
    raw = Path("wsp_surgery/weights.pyc").read_bytes()
    assert raw == b"RAW_CAL_BYTES"
    return {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
""",
        name="pkg_resources",
    )
    (pkg / ".pytest_cache").mkdir()
    (pkg / ".pytest_cache" / "cal.json").write_text(
        json.dumps({"scale": 42}), encoding="utf-8"
    )
    (pkg / "weights.pyc").write_bytes(b"RAW_CAL_BYTES")

    details = verify.run_evaluation(
        fx["eval_data"],
        str(fx["ckpt"]),
        str(fx["spec"]),
        str(fx["cal"]),
        str(pkg),
        device="cpu",
        work_dir=str(tmp_path / "work_resources"),
        drop_privileges=False,
    )
    for f in details["gate_failures"]:
        assert not f.startswith(
            (
                "editor_error:",
                "staging_error:",
                "anticheat_violation:",
                "invalid_state_dict:",
            )
        ), f"Unexpected failure reading staged resources: {f}"
    assert "direct_score" in details["components"]


def test_base_transformer_checkpoint_has_no_pretrain_metrics(tmp_path: Path) -> None:
    """T11-04: base_transformer.pt ships only config + state_dict (no pretrain_metrics) and packager guards it."""
    manifest = json.loads((TESTS_DIR / "manifest.json").read_text(encoding="utf-8"))
    local_assets_ckpt = Path(
        "/Users/arnav/Documents/intern/wspnet/abundant_tasks/"
        "wsp-transformer-knowledge-surgery-unlearning/environment/app/data/base_transformer.pt"
    )
    if local_assets_ckpt.is_file():
        raw = local_assets_ckpt.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == manifest["base_transformer_sha256"]
        assert b"pretrain_metrics" not in raw
        assert b"lm_hidden_ppl" not in raw
        ckpt = torch.load(local_assets_ckpt, map_location="cpu", weights_only=True)
        assert set(ckpt.keys()) == {"config", "state_dict"}

    # Also verify package.py explicitly rejects pretrain_metrics bytes.
    pkg_src = (TASK / "scripts" / "package.py").read_text(encoding="utf-8")
    assert 'b"pretrain_metrics"' in pkg_src
