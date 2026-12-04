"""Recover a sharded PackedLM checkpoint with PyTorch DCP and a rebuilt data frontier."""

import argparse
from pathlib import Path

import torch
from packedlm.data import Feeding, read_records
from packedlm.storage import bounds, full_tensors, read_json, save_rank, write_json
from safetensors.torch import load_file


def convert(source: Path, dest: Path, size: int, mode: str = "cut") -> None:
    """Reshard the selected durable state and restore all pending token gradients.

    Application data is recomputable from immutable records. Completed model work is retained
    in cut mode. Anchor mode exercises the lawful rollback/replay control.
    """
    spec = read_json(source / "job.json")
    checkpoint = source / mode
    meta = read_json(checkpoint / "manifest.json")
    weights = full_tensors(checkpoint / "dcp", meta)
    pending = {
        k: torch.zeros(shape, dtype=torch.float64)
        for k, shape in meta["shapes"].items()
    }
    tokens = 0
    for rank in range(meta["world"]):
        saved = load_file(str(checkpoint / f"pending-{rank}.safetensors"))
        for name, tensor in saved.items():
            pending[name] += tensor
        tokens += read_json(checkpoint / f"data-{rank}.json")["pending_tokens"]
    records = read_records(source / "corpus.jsonl")
    dest.mkdir(parents=True, exist_ok=True)
    for rank in range(size):
        feeding = Feeding(records, spec, rank, size)
        for index in range(rank, meta["done"], size):
            feeding.take(index)
        local = {}
        for key, value in weights.items():
            lo, hi = bounds(value.numel(), rank, size)
            local[key] = value[lo:hi].clone()
        # The subsequent reduction sums these full-shaped accumulators once.
        gradients = (
            pending
            if rank == 0
            else {k: torch.zeros_like(v) for k, v in pending.items()}
        )
        save_rank(
            dest, rank, local, gradients, feeding.snapshot(), tokens if rank == 0 else 0
        )
    write_json(
        dest / "manifest.json",
        {"done": meta["done"], "updates": meta["updates"], "world": size},
    )


def main() -> None:
    """Convert from source directory to the operator's portable target checkpoint."""
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("size", type=int)
    parser.add_argument("--from-anchor", action="store_true")
    ns = parser.parse_args()
    convert(ns.source, ns.target, ns.size, "anchor" if ns.from_anchor else "cut")


if __name__ == "__main__":
    main()
