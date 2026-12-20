"""Run true distributed continuation and publish one fixed-denominator protected score."""

import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import torch
from safetensors import SafetensorError
from safetensors.torch import load as load_tensors

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from assessment import FIELDS, aggregate, compare
from boundary import BadCheckpoint, checked_file, convert, handover, oom_events
from jobs import prepare
from packedlm.data import Feeding, read_records
from packedlm.launcher import train
from packedlm.storage import bounds, read_json, save_rank, write_json
from reference import dense_packs, exact

BANK_SHA = "1551be18d8c8fa57d485291d35c4a6aead6e38d933b912a541b6894296363468"
JOBS = 12
FILES = ("score_raw.json", "metrics.json", "reward.txt")


def json_record(path: Path, size: int) -> dict:
    """Decode candidate JSON with exact object keys and duplicate-key rejection."""

    def object_value(pairs: list) -> dict:
        row = dict(pairs)
        if len(row) != len(pairs):
            raise BadCheckpoint("duplicate JSON keys")
        return row

    try:
        value = json.loads(checked_file(path, size), object_pairs_hook=object_value)
    except (ValueError, RecursionError, UnicodeError) as exc:
        raise BadCheckpoint("invalid JSON") from exc
    if type(value) is not dict:
        raise BadCheckpoint("expected JSON object")
    return value


def verify_feeding(
    feeding: dict,
    records: list,
    spec: dict,
    rank: int,
    size: int,
    done: int,
    end: int,
    want: list,
) -> None:
    """Check submitted actual loader state can emit every required destination pack, safely.

    A separate trusted cursor will be used for training after this equivalence check. The
    physical source index is checked before invoking TorchData to bound invalid input work.
    """
    if (
        type(feeding) is not dict
        or set(feeding) != {"loader", "queue"}
        or type(feeding["loader"]) is not dict
        or type(feeding["queue"]) is not list
    ):
        raise BadCheckpoint("loader application shape")
    if len(feeding["queue"]) > spec["prefetch"]:
        raise BadCheckpoint("oversized queue")
    old = feeding["loader"]
    ds = old.get("dataset_state", old.get("_dataset_state"))
    if (
        type(ds) is not dict
        or set(ds) != {"ordinal", "record", "offset"}
        or any(type(v) is not int or v < 0 for v in ds.values())
    ):
        raise BadCheckpoint("malformed physical cursor")
    if (
        ds["record"] > len(records)
        or ds["ordinal"] > len(want)
        or (ds["record"] == len(records) and ds["offset"] != 0)
        or (
            ds["record"] < len(records)
            and ds["offset"] >= len(records[ds["record"]]) - 1
        )
    ):
        raise BadCheckpoint("physical cursor outside corpus")
    try:
        reader = Feeding(records, spec, rank, size, feeding)
        for idx in range(done, end):
            if idx % size == rank:
                actual = reader.take(idx)
                if actual != want[idx] or any(
                    type(n) is not int for r in actual for n in r
                ):
                    raise BadCheckpoint("target pack differs")
    except (
        ValueError,
        IndexError,
        TypeError,
        KeyError,
        AssertionError,
        StopIteration,
    ) as exc:
        raise BadCheckpoint("unusable destination loader") from exc


def normalize(src: Path, delivered: Path, out: Path, case: dict) -> int:
    """Validate untrusted numerical data, then write a fresh trusted equivalent target checkpoint."""
    spec = case["job"]
    size = case["new"]
    manifest = json_record(delivered / "manifest.json", 16384)
    if set(manifest) != {"world", "done", "updates"} or any(
        type(v) is not int for v in manifest.values()
    ):
        raise BadCheckpoint("target manifest")
    done = manifest["done"]
    if (
        done not in (case["cut"], case["anchor"])
        or manifest["world"] != size
        or manifest["updates"] != done // spec["accumulate"]
    ):
        raise BadCheckpoint("unsupported recovery frontier")
    info = read_json(
        src / ("cut" if done == case["cut"] else "anchor") / "manifest.json"
    )
    records = read_records(src / "corpus.jsonl")
    want = list(dense_packs(records, spec["pack"]))
    out.mkdir()
    for rank in range(size):
        expected = {}
        for k, n in info["counts"].items():
            lo, hi = bounds(n, rank, size)
            expected[k] = [hi - lo]
        expected.update({"grad/" + k: sh for k, sh in info["shapes"].items()})
        cap = 2**20 + 8 * sum(__import__("math").prod(sh) for sh in expected.values())
        raw = checked_file(delivered / f"rank-{rank}.safetensors", cap)
        try:
            tensors = load_tensors(raw)
        except (ValueError, SafetensorError, RuntimeError) as exc:
            raise BadCheckpoint("bad safetensors") from exc
        if set(tensors) != set(expected) or any(
            t.dtype != torch.float64
            or list(t.shape) != expected[k]
            or not torch.isfinite(t).all().item()
            for k, t in tensors.items()
        ):
            raise BadCheckpoint("invalid tensor names, values, types or sizes")
        app = json_record(delivered / f"rank-{rank}.json", 4 * 2**20)
        if (
            set(app) != {"feeding", "pending_tokens"}
            or type(app["pending_tokens"]) is not int
            or not 0 <= app["pending_tokens"] <= spec["accumulate"] * spec["pack"]
        ):
            raise BadCheckpoint("invalid target application state")
        verify_feeding(
            app["feeding"], records, spec, rank, size, done, case["end"], want
        )
        canonical = Feeding(records, spec, rank, size)
        for i in range(rank, done, size):
            canonical.take(i)
        save_rank(
            out,
            rank,
            {k: v for k, v in tensors.items() if not k.startswith("grad/")},
            {k[5:]: v for k, v in tensors.items() if k.startswith("grad/")},
            canonical.snapshot(),
            app["pending_tokens"],
        )
    supplied = sum(
        read_json(out / f"rank-{r}.json")["pending_tokens"] for r in range(size)
    )
    if supplied != sum(
        len(p) for p in want[done // spec["accumulate"] * spec["accumulate"] : done]
    ):
        raise BadCheckpoint("wrong pending token total")
    write_json(out / "manifest.json", manifest)
    return done


def evaluate(case: dict, root: Path, program: Path, deadline: float) -> dict:
    """Construct a private real training incident, convert it, and observe continuation outcomes."""
    out = {k: False for k in FIELDS}
    out.update(id=case["id"], attempted=True)
    src = root / "source"
    prepare(case, src)
    before = oom_events()
    train(
        case["old"],
        [
            str(src),
            str(src),
            "--anchor",
            str(case["anchor"]),
            "--cut",
            str(case["cut"]),
            "--end",
            str(case["end"]),
            "--init-seed",
            str(case["init_seed"]),
        ],
        root / "original.log",
        deadline,
    )
    (src / "observed").rename(root / "original-observed")
    exact(src, case["job"], case["init_seed"], case["end"], root / "reference")
    base = compare(root / "original-observed", root / "reference", 0, 0)
    if not all(base[k] for k in FIELDS):
        raise RuntimeError(
            "uninterrupted native trajectory disagrees with independent dense reference"
        )
    start = time.monotonic()
    if deadline - start < 245:
        raise RuntimeError("insufficient verifier time for a complete conversion")
    if not convert(
        src, root / "delivered", program, case["new"], root / "candidate.log", 245
    ):
        return dict(out, status="converter_refused")
    seconds = time.monotonic() - start
    try:
        done = normalize(src, root / "delivered", root / "portable", case)
    except BadCheckpoint as exc:
        return dict(
            out, status="target_invalid", reason=str(exc), converter_seconds=seconds
        )
    started = time.monotonic()
    train(
        case["new"],
        [
            str(src),
            str(root / "resumed"),
            "--resume",
            str(root / "portable"),
            "--end",
            str(case["end"]),
        ],
        root / "resumed.log",
        deadline,
    )
    if oom_events() != before:
        raise RuntimeError("native workload cgroup OOM")
    out.update(
        compare(root / "resumed/observed", root / "reference", done, case["cut"])
    )
    out.update(
        status="evaluated",
        converter_seconds=seconds,
        continuation_seconds=time.monotonic() - started,
        frontier=done,
    )
    return out


def clear(fd: int) -> None:
    """Remove only known stale files relative to a trusted bound score directory."""
    for base in FILES:
        for name in (base, base + ".tmp"):
            try:
                os.unlink(name, dir_fd=fd)
            except FileNotFoundError:
                pass


def publish(fd: int, raw: dict, metrics: dict) -> None:
    """Publish reward last and roll back on any catchable partial write or rename failure."""
    try:
        for name, body in zip(
            FILES,
            (json.dumps(raw), json.dumps(metrics), str(metrics["reward"])),
            strict=True,
        ):
            part = os.open(
                name + ".tmp", os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600, dir_fd=fd
            )
            with os.fdopen(part, "w") as f:
                f.write(body + "\n")
            os.replace(name + ".tmp", name, src_dir_fd=fd, dst_dir_fd=fd)
    except BaseException:
        clear(fd)
        raise


def evaluate_all() -> tuple[dict, dict]:
    """Complete every fixed job and close scratch before returning raw and shaped results."""
    deadline = time.monotonic() + 3 * 60 * 60
    cases_data = (ROOT / "private/suite.json").read_bytes()
    if hashlib.sha256(cases_data).hexdigest() != BANK_SHA:
        raise RuntimeError("private job hash mismatch")
    cases = json.loads(cases_data)
    if len(cases) != JOBS or len({c["id"] for c in cases}) != JOBS:
        raise RuntimeError("incomplete fixed jobs")
    with tempfile.TemporaryDirectory(prefix="packed-recovery-") as work:
        workspace = Path(work)
        program = workspace / "submitted"
        program.mkdir()
        valid = handover(Path("/var/lib/packed-handover/transfer.json"), program)
        rows = []
        for case in cases:
            if valid:
                with tempfile.TemporaryDirectory(dir=workspace) as sub:
                    rows.append(evaluate(case, Path(sub), program, deadline))
            else:
                rows.append(
                    dict(
                        id=case["id"],
                        attempted=False,
                        status="source_refused",
                        **dict.fromkeys(FIELDS, False),
                    )
                )
    return aggregate(rows, JOBS)
