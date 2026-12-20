"""Trusted product I/O for sharded optimizer tensors and portable rank checkpoints."""

import json
from pathlib import Path

import torch
import torch.distributed.checkpoint as dcp
from safetensors.torch import load_file, save_file
from torch.distributed._shard.sharded_tensor import Shard, init_from_local_shards


def bounds(n: int, rank: int, size: int) -> tuple[int, int]:
    """Return the contiguous flattened interval assigned to one physical rank."""
    return n * rank // size, n * (rank + 1) // size


def write_json(path: Path, value: object) -> None:
    """Write one UTF-8 JSON product record."""
    path.write_text(json.dumps(value, separators=(",", ":")) + "\n")


def read_json(path: Path) -> dict:
    """Read a product manifest or rank loader state."""
    return json.loads(path.read_bytes())


def save_dcp(
    dest: Path,
    local: dict[str, torch.Tensor],
    counts: dict[str, int],
    rank: int,
    size: int,
) -> None:
    """Collectively persist actual sharded model weights and optimizer moments using DCP."""
    state = {}
    for key, value in local.items():
        lo, _ = bounds(counts[key], rank, size)
        item = Shard.from_tensor_and_offsets(value.detach().contiguous(), [lo], rank)
        state[key] = init_from_local_shards([item], counts[key])
    dcp.save(state, checkpoint_id=dest)


def full_tensors(path: Path, meta: dict) -> dict[str, torch.Tensor]:
    """Materialize full public tensor values from an actual DCP snapshot on a single reader."""
    state = {k: torch.empty(n, dtype=torch.float64) for k, n in meta["counts"].items()}
    dcp.load(state, checkpoint_id=path, no_dist=True)
    return state


def save_rank(
    dest: Path, rank: int, local: dict, pending: dict, loader: dict, ntokens: int
) -> None:
    """Write portable non-executable named tensors and the receiving rank's application state."""
    save_file(
        {
            **{k: v.detach().contiguous() for k, v in local.items()},
            **{"grad/" + k: v.detach().contiguous() for k, v in pending.items()},
        },
        str(dest / f"rank-{rank}.safetensors"),
    )
    write_json(
        dest / f"rank-{rank}.json", {"feeding": loader, "pending_tokens": ntokens}
    )


def load_rank(source: Path, rank: int) -> tuple[dict, dict]:
    """Read a target worker's non-executable portable state."""
    return load_file(str(source / f"rank-{rank}.safetensors")), read_json(
        source / f"rank-{rank}.json"
    )
