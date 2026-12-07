"""Check a staged Kev checkpoint and score it, and the released Kev-0.8B, with kev.benchmark. Exit 0 scored, 2 unusable checkpoint, 3 verifier problem."""

from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import torch

BASE = "Qwen/Qwen3.5-0.8B-Base"
BASE_REVISION = "dc7cdfe2ee4154fa7e30f5b51ca41bfa40174e68"
RELEASED = Path("/opt/models/kev-0.8b")
GRADED = ("transfer_test", "decision_test")
SUITES = {
    "transfer_test": ("/opt/kev/evals/v4/transfer-v4", "test"),
    "decision_test": ("/opt/kev/evals/v7/decision-v7", "test"),
}
MAX_LORA_RANK = 128
MAX_HEAD_DIM = 4096
MAX_SAFETENSORS_DIM = 65536
MAX_HEAD_UNCOMPRESSED_BYTES = 256 << 20
MAX_SAFETENSORS_HEADER_BYTES = 16 << 20
ALLOWED_WEIGHTS_DTYPES = ("fp32", "bf16")
ALLOWED_MEGATRON_CORE = (None, "", "megatron.core")
FORBIDDEN_ADAPTER_KEYS = (
    "megatron_config",
    "auto_mapping",
    "trainable_token_indices",
    "layer_replication",
    "loftq_config",
    "use_dora",
    "target_parameters",
    "use_qalora",
    "use_bdlora",
    "lora_bias",
    "ensure_weight_tying",
    "alora_invocation_tokens",
    "arrow_config",
    "corda_config",
    "eva_config",
    "kasa_config",
    "lora_ga_config",
    "monteclora_config",
    "velora_config",
)
INFRA_ERROR_MARKERS = (
    "no space left on device",
    "input/output error",
    "read-only file system",
    "cuda out of memory",
    "out of memory",
    "cuda driver",
    "cudnn_status",
    "cuda error: no kernel image",
    "cuda error: initialization error",
    "device probe",
    "triton",
)


def suites_intact() -> bool:
    """Verify every graded test split loads cleanly and passes manifest hash checks."""
    from kev.suite import load_split

    try:
        for path, split in SUITES.values():
            load_split(path, split, allow_test=True)
    except (OSError, ValueError) as exc:
        print(f"suite check failed: {exc}", file=sys.stderr)
        return False
    return True


def _reject_json_constant(token: str) -> None:
    """Reject non-standard JSON constants (NaN, Infinity, -Infinity) during parsing."""
    raise ValueError(f"invalid JSON constant: {token}")


def _is_plain_int(value: object) -> bool:
    """Return True iff value is an int and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_positive_finite_number(value: object) -> bool:
    """Return True iff value is a finite positive int or float (excluding bool)."""
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
        and value > 0
    )


def _validate_alpha_pattern(alpha_pattern: object) -> bool:
    """Return True iff `alpha_pattern` is None or maps non-empty module names to finite positive alphas."""
    if alpha_pattern is None:
        return True
    if not isinstance(alpha_pattern, dict):
        return False
    return all(
        isinstance(key, str) and bool(key) and _is_positive_finite_number(val)
        for key, val in alpha_pattern.items()
    )


def _validate_rank_pattern(rank_pattern: object) -> int | None:
    """Validate `rank_pattern` and return its max configured rank (0 if empty) or None if invalid.

    Args:
        rank_pattern: Value of `adapter_config.json["rank_pattern"]`.

    Returns:
        Maximum integer rank in `rank_pattern` (guaranteed `<= MAX_LORA_RANK`),
        `0` when `rank_pattern` is `None` or empty, or `None` when invalid.
    """
    if rank_pattern is None or rank_pattern == {}:
        return 0
    if not isinstance(rank_pattern, dict):
        return None
    max_rank = 0
    for key, val in rank_pattern.items():
        if (
            not isinstance(key, str)
            or not key
            or not _is_plain_int(val)
            or not (1 <= val <= MAX_LORA_RANK)
        ):
            return None
        max_rank = max(max_rank, val)
    return max_rank


def _check_head_archive_size(head_path: Path) -> None:
    """Reject zip-formatted head.pt archives whose uncompressed total exceeds the cap.

    Prevents deflated-zip memory bombs from OOM-killing the grader process during
    `torch.load`.

    Args:
        head_path: Path to the staged `head.pt` checkpoint file.

    Raises:
        ValueError: Total uncompressed zip member size exceeds
            `MAX_HEAD_UNCOMPRESSED_BYTES`.
    """
    if not zipfile.is_zipfile(head_path):
        return
    with zipfile.ZipFile(head_path) as archive:
        total = sum(info.file_size for info in archive.infolist())
    if total > MAX_HEAD_UNCOMPRESSED_BYTES:
        raise ValueError(
            f"head.pt uncompressed size {total} exceeds {MAX_HEAD_UNCOMPRESSED_BYTES} bytes"
        )


def _check_safetensors_header(adapter_path: Path, expected_rank: int) -> int:
    """Validate adapter_model.safetensors header contains only bounded 2D LoRA A/B weights.

    Reads only the safetensors JSON header (no tensor data allocation) so
    backbone/embedding smuggling or rank-override weights are rejected before
    PEFT loads the file.

    Args:
        adapter_path: Path to the staged `adapter_model.safetensors` file.
        expected_rank: Validated LoRA rank `r` from `adapter_config.json`.

    Returns:
        Count of validated LoRA tensors in the archive.

    Raises:
        ValueError: The safetensors header is malformed, contains non-LoRA
            tensors, or has tensor dimensions inconsistent with `expected_rank`.
    """
    file_size = adapter_path.stat().st_size
    if file_size < 8:
        raise ValueError("adapter_model.safetensors is truncated")
    with adapter_path.open("rb") as handle:
        (header_len,) = struct.unpack("<Q", handle.read(8))
        if (
            header_len == 0
            or header_len > MAX_SAFETENSORS_HEADER_BYTES
            or 8 + header_len > file_size
        ):
            raise ValueError(f"invalid safetensors header length: {header_len}")
        header = json.loads(
            handle.read(header_len).decode("utf-8"),
            parse_constant=_reject_json_constant,
        )
    if not isinstance(header, dict):
        raise TypeError("safetensors header is not an object")
    data_len = file_size - 8 - header_len
    tensor_count = 0
    for key, entry in header.items():
        if key == "__metadata__":
            continue
        if not key.endswith((".lora_A.weight", ".lora_B.weight")):
            raise ValueError(f"non-LoRA tensor in adapter_model.safetensors: {key!r}")
        if not isinstance(entry, dict):
            raise TypeError(f"invalid safetensors entry for {key!r}")
        shape = entry.get("shape")
        if (
            not isinstance(shape, list)
            or len(shape) != 2
            or not all(_is_plain_int(d) and d > 0 for d in shape)
        ):
            raise ValueError(f"invalid LoRA tensor shape for {key!r}: {shape!r}")
        if min(shape) > expected_rank:
            raise ValueError(
                f"LoRA tensor {key!r} rank {min(shape)} exceeds configured r={expected_rank}"
            )
        if max(shape) > MAX_SAFETENSORS_DIM:
            raise ValueError(
                f"LoRA tensor {key!r} dimension {max(shape)} exceeds {MAX_SAFETENSORS_DIM}"
            )
        offsets = entry.get("data_offsets")
        if (
            not isinstance(offsets, list)
            or len(offsets) != 2
            or not all(_is_plain_int(o) for o in offsets)
            or not (0 <= offsets[0] <= offsets[1] <= data_len)
        ):
            raise ValueError(
                f"invalid safetensors data_offsets for {key!r}: {offsets!r}"
            )
        tensor_count += 1
    if tensor_count == 0:
        raise ValueError("adapter_model.safetensors contains no LoRA tensors")
    return tensor_count


def checkpoint_facts(model: Path) -> dict | None:
    """Validate staged LoRA checkpoint metadata and return JSON-safe summary facts.

    Called by `main` before running `kev.benchmark`. Enforces the pinned base,
    pinned revision, LoRA-only PEFT configuration (blocking full-weight
    `modules_to_save` smuggling, non-LoRA PEFT types/variants, and unbounded
    rank / `head_dim` OOM payloads while allowing standard LoRA `alpha_pattern`
    and bounded `rank_pattern`), supported `weights_dtype` (`'fp32'` or
    `'bf16'`), and strict scalar types so `json.dumps(..., allow_nan=False)`
    cannot blow up or emit invalid JSON.

    Args:
        model: Directory holding the staged `head.pt`, `adapter_config.json`,
            and `adapter_model.safetensors` files.

    Returns:
        Dictionary of validated scalar checkpoint facts, or `None` when the
        checkpoint violates the task's contract.
    """
    head_path = model / "head.pt"
    _check_head_archive_size(head_path)
    meta = torch.load(head_path, map_location="cpu", weights_only=True)
    adapter = json.loads(
        (model / "adapter_config.json").read_text(encoding="utf-8"),
        parse_constant=_reject_json_constant,
    )
    if not isinstance(meta, dict) or not isinstance(adapter, dict):
        print("head.pt or adapter_config.json is not a mapping", file=sys.stderr)
        return None

    base = meta.get("base")
    base_revision = meta.get("base_revision")
    weights = meta.get("weights", "lora")
    weights_dtype = meta.get("weights_dtype", "fp32")
    lora = meta.get("lora")
    head_dim = meta.get("head_dim")
    temperature = meta.get("temperature")

    peft_type = adapter.get("peft_type")
    adapter_r = adapter.get("r")
    lora_alpha = adapter.get("lora_alpha")
    bias = adapter.get("bias")
    alpha_pattern = adapter.get("alpha_pattern")
    rank_pattern = adapter.get("rank_pattern")
    modules_to_save = adapter.get("modules_to_save")
    megatron_core = adapter.get("megatron_core")

    if base != BASE or base_revision != BASE_REVISION or weights != "lora":
        print(
            f"checkpoint is not a LoRA checkpoint on {BASE}@{BASE_REVISION}: "
            f"base={base!r} base_revision={base_revision!r} weights={weights!r}",
            file=sys.stderr,
        )
        return None
    if weights_dtype not in ALLOWED_WEIGHTS_DTYPES:
        print(
            f"unsupported weights_dtype={weights_dtype!r} (expected one of {ALLOWED_WEIGHTS_DTYPES})",
            file=sys.stderr,
        )
        return None
    if peft_type != "LORA":
        print(f"unsupported peft_type={peft_type!r} (expected 'LORA')", file=sys.stderr)
        return None
    if bias not in (None, "none"):
        print(
            f"unsupported adapter_config bias={bias!r} (expected 'none')",
            file=sys.stderr,
        )
        return None
    if lora_alpha is not None and not _is_positive_finite_number(lora_alpha):
        print(f"invalid adapter_config lora_alpha={lora_alpha!r}", file=sys.stderr)
        return None
    if not _validate_alpha_pattern(alpha_pattern):
        print(
            f"invalid adapter_config alpha_pattern={alpha_pattern!r}", file=sys.stderr
        )
        return None
    rank_pattern_max = _validate_rank_pattern(rank_pattern)
    if rank_pattern_max is None:
        print(f"invalid adapter_config rank_pattern={rank_pattern!r}", file=sys.stderr)
        return None
    if modules_to_save not in (None, []):
        print(f"modules_to_save is not permitted: {modules_to_save!r}", file=sys.stderr)
        return None
    if megatron_core not in ALLOWED_MEGATRON_CORE:
        print(
            f"forbidden adapter_config megatron_core={megatron_core!r}", file=sys.stderr
        )
        return None
    for forbidden_key in FORBIDDEN_ADAPTER_KEYS:
        if adapter.get(forbidden_key):
            print(f"forbidden adapter_config field: {forbidden_key}", file=sys.stderr)
            return None
    if not _is_plain_int(adapter_r) or not (1 <= adapter_r <= MAX_LORA_RANK):
        print(f"invalid adapter rank r={adapter_r!r}", file=sys.stderr)
        return None
    if not _is_plain_int(lora) or lora != adapter_r:
        print(
            f"head.pt lora={lora!r} does not match adapter r={adapter_r!r}",
            file=sys.stderr,
        )
        return None
    if head_dim is not None and (
        not _is_plain_int(head_dim) or not (1 <= head_dim <= MAX_HEAD_DIM)
    ):
        print(f"invalid head_dim={head_dim!r}", file=sys.stderr)
        return None
    if temperature is not None and not _is_positive_finite_number(temperature):
        print(f"invalid temperature={temperature!r}", file=sys.stderr)
        return None

    max_allowed_rank = max(adapter_r, rank_pattern_max)
    tensor_count = _check_safetensors_header(
        model / "adapter_model.safetensors", max_allowed_rank
    )

    return {
        "base": base,
        "base_revision": base_revision,
        "weights": weights,
        "weights_dtype": weights_dtype,
        "peft_type": peft_type,
        "lora": lora,
        "head_dim": head_dim,
        "temperature": temperature,
        "adapter_r": adapter_r,
        "max_adapter_r": max_allowed_rank,
        "adapter_tensors": tensor_count,
        "adapter_bytes": (model / "adapter_model.safetensors").stat().st_size,
    }


def _is_infra_stderr(stderr_text: str) -> bool:
    """Return True when benchmark stderr indicates a host/infrastructure fault."""
    lowered = stderr_text.lower()
    return any(marker in lowered for marker in INFRA_ERROR_MARKERS)


def main(model: Path, out: Path) -> int:
    """Validate candidate checkpoint, benchmark released + candidate models, and return status code.

    Returns:
        `0` when all benchmarks succeed, `2` when the candidate checkpoint is
        unusable/invalid, or `3` on a verifier or host infrastructure error.
    """
    if not suites_intact():
        return 3
    try:
        facts = checkpoint_facts(model)
        record = None if facts is None else json.dumps(facts, indent=1, allow_nan=False)
    except (
        ValueError,
        TypeError,
        KeyError,
        UnicodeDecodeError,
        zipfile.BadZipFile,
        RuntimeError,
        EOFError,
    ) as exc:
        print(
            f"cannot read the checkpoint: {type(exc).__name__}: {exc}", file=sys.stderr
        )
        return 2
    except OSError as exc:
        print(
            f"verifier I/O error reading checkpoint: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 3
    if record is None:
        return 2
    (out / "checkpoint.json").write_text(record, encoding="utf-8")
    for name in GRADED:
        code, _ = benchmark(RELEASED, name, out / f"released_{name}")
        if code != 0:
            return 3
    for name in GRADED:
        code, stderr_text = benchmark(model, name, out / name)
        if code > 0:
            # A one-off fault (disk, CUDA) should not cost a usable checkpoint its score, so a failed
            # run gets one fresh attempt; persistent host faults stay verifier errors (3).
            target = out / name
            if target.exists():
                try:
                    shutil.rmtree(target)
                except OSError as exc:
                    print(f"failed to clear retry dir {target}: {exc}", file=sys.stderr)
                    return 3
            code, stderr_text = benchmark(model, name, target)
        if (
            code < 0
        ):  # killed by a signal (out of memory, infrastructure): not the checkpoint's fault
            return 3
        if code != 0:
            return 3 if _is_infra_stderr(stderr_text) else 2
    return 0


def benchmark(run: Path, name: str, out: Path) -> tuple[int, str]:
    """Run `kev.benchmark` for one suite and return `(returncode, stderr)`."""
    suite, split = SUITES[name]
    command = [
        sys.executable,
        "-I",
        "-m",
        "kev.benchmark",
        "--run",
        str(run),
        "--suite",
        suite,
        "--out",
        str(out),
        "--device",
        "cuda",
    ]
    command += ["--allow-test"] if split == "test" else ["--split", split]
    print("running", " ".join(command), flush=True)
    proc = subprocess.run(command, check=False, capture_output=True, text=True)
    if proc.stdout:
        sys.stdout.write(proc.stdout)
        sys.stdout.flush()
    if proc.stderr:
        sys.stderr.write(proc.stderr)
        sys.stderr.flush()
    if proc.returncode != 0:
        print(
            f"kev.benchmark exited {proc.returncode} on {name} for {run}",
            file=sys.stderr,
        )
    return proc.returncode, proc.stderr


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
