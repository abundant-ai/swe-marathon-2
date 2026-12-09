"""Train or continue the PackedLM decoder on real CPU Gloo workers."""

import argparse
import hashlib
from pathlib import Path

import torch
import torch.distributed as dist
from safetensors.torch import save_file
from torch.nn import functional as F

from .data import Feeding, read_records
from .model import Decoder
from .storage import bounds, load_rank, read_json, save_dcp, write_json


def pack_hash(pack: list) -> str:
    """Digest each labeled record-position tuple with a fixed unambiguous integer encoding."""
    import struct

    return hashlib.sha256(b"".join(struct.pack(">4I", *r) for r in pack)).hexdigest()


def learning_rate(spec: dict, update: int) -> float:
    """Return the optimizer rate for the next global update at this committed step."""
    return (
        spec["lr"]
        * min(1.0, (update + 1) / spec["warmup"])
        / (1 + spec["decay"] * update)
    )


class Rank:
    """Own one physical model/optimizer partition and a local unnormalized gradient sum."""

    def __init__(
        self,
        spec: dict,
        records: list,
        rank: int,
        size: int,
        resume: Path | None,
        init_seed: int,
    ) -> None:
        self.spec, self.rank, self.size = spec, rank, size
        torch.manual_seed(init_seed)
        self.model = Decoder(spec)
        self.params = dict(self.model.named_parameters())
        self.shards = {}
        for name, p in self.params.items():
            lo, hi = bounds(p.numel(), rank, size)
            self.shards[name] = torch.nn.Parameter(p.detach().flatten()[lo:hi].clone())
        self.opt = torch.optim.AdamW(
            [
                {
                    "params": [v],
                    "weight_decay": spec["weight_decay"]
                    if self.params[k].ndim > 1
                    else 0.0,
                }
                for k, v in self.shards.items()
            ],
            lr=spec["lr"],
            betas=(0.9, 0.97),
            eps=1e-8,
            amsgrad=spec["amsgrad"],
            foreach=False,
        )
        self.pending = {k: torch.zeros_like(v) for k, v in self.params.items()}
        self.tokens = 0
        self.done = 0
        self.update = 0
        self.trace = []
        saved = None
        if resume is not None:
            meta = read_json(resume / "manifest.json")
            self.done, self.update = meta["done"], meta["updates"]
            tensors, application = load_rank(resume, rank)
            self.tokens = application["pending_tokens"]
            saved = application["feeding"]
            with torch.no_grad():
                for name, owned in self.shards.items():
                    owned.copy_(tensors["weight/" + name])
                    self.pending[name].copy_(tensors["grad/" + name])
                    if self.update:
                        self.opt.state[owned] = {
                            "step": torch.tensor(
                                float(self.update), dtype=torch.float32
                            ),
                            **{
                                k: tensors[k + "/" + name].clone() for k in self.moments
                            },
                        }
        self.feeding = Feeding(records, spec, rank, size, saved)
        self.synchronize()

    @property
    def moments(self) -> tuple[str, ...]:
        """Return the native AdamW floating state fields for this job configuration."""
        return (
            ("exp_avg", "exp_avg_sq", "max_exp_avg_sq")
            if self.spec["amsgrad"]
            else ("exp_avg", "exp_avg_sq")
        )

    def synchronize(self) -> None:
        """Assemble current model parameters from unequal Gloo ownership intervals."""
        with torch.no_grad():
            for name, p in self.params.items():
                local = self.shards[name].detach()
                capacity = (p.numel() + self.size - 1) // self.size
                padded = F.pad(local, (0, capacity - local.numel()))
                parts = [torch.empty_like(padded) for _ in range(self.size)]
                dist.all_gather(parts, padded)
                slices = [
                    buf[
                        : bounds(p.numel(), r, self.size)[1]
                        - bounds(p.numel(), r, self.size)[0]
                    ]
                    for r, buf in enumerate(parts)
                ]
                p.copy_(torch.cat(slices).view_as(p))

    def sample(self, ordinal: int) -> None:
        """Accumulate a rank-owned token loss; prefetched records have no gradient effect."""
        p = self.feeding.take(ordinal)
        self.model.zero_grad(set_to_none=True)
        logits = self.model(p, ordinal, self.spec["dropout"])
        target = torch.tensor([r[3] for r in p])
        loss = F.cross_entropy(logits, target, reduction="sum")
        loss.backward()
        with torch.no_grad():
            for k, param in self.params.items():
                self.pending[k].add_(param.grad)
        self.tokens += len(p)
        self.trace.append([ordinal, pack_hash(p), float(loss.detach()), len(p)])

    def step(self) -> None:
        """Average exact token sums, globally clip, and step native sharded AdamW."""
        denom = torch.tensor(self.tokens, dtype=torch.int64)
        dist.all_reduce(denom)
        if not denom.item():
            raise ValueError("empty optimizer update")
        norm = torch.zeros((), dtype=torch.float64)
        for name, pending in self.pending.items():
            dist.all_reduce(pending)
            lo, hi = bounds(pending.numel(), self.rank, self.size)
            grad = pending.flatten()[lo:hi].clone() / denom.item()
            self.shards[name].grad = grad
            norm += grad.square().sum()
        dist.all_reduce(norm)
        factor = min(1.0, self.spec["clip"] / (norm.sqrt().item() + 1e-6))
        for group in self.opt.param_groups:
            group["lr"] = learning_rate(self.spec, self.update)
            group["params"][0].grad.mul_(factor)
        self.opt.step()
        self.opt.zero_grad(set_to_none=True)
        for tensor in self.pending.values():
            tensor.zero_()
        self.tokens = 0
        self.update += 1
        self.synchronize()

    def local_state(self) -> dict[str, torch.Tensor]:
        """Return flattened model and optimizer shards indexed by logical parameter name."""
        values = {}
        for name, owned in self.shards.items():
            values["weight/" + name] = owned.detach()
            if self.update:
                for field in self.moments:
                    values[field + "/" + name] = self.opt.state[owned][field]
        return values

    def checkpoint(self, dest: Path) -> None:
        """Write a collective durable DCP save and per-process pending gradient/loader state."""
        dest.mkdir(parents=True, exist_ok=True)
        local = self.local_state()
        counts = {k: self.params[k.split("/", 1)[1]].numel() for k in local}
        save_dcp(dest / "dcp", local, counts, self.rank, self.size)
        save_file(self.pending, str(dest / f"pending-{self.rank}.safetensors"))
        write_json(
            dest / f"data-{self.rank}.json",
            {"feeding": self.feeding.snapshot(), "pending_tokens": self.tokens},
        )
        dist.barrier()
        if self.rank == 0:
            write_json(
                dest / "manifest.json",
                {
                    "done": self.done,
                    "updates": self.update,
                    "world": self.size,
                    "counts": counts,
                    "shapes": {k: list(v.shape) for k, v in self.params.items()},
                },
            )
        dist.barrier()

    def advance(self, end: int) -> None:
        """Advance from the resume frontier to a global pack index on any world size."""
        while self.done < end:
            boundary = (self.done // self.spec["accumulate"] + 1) * self.spec[
                "accumulate"
            ]
            stop = min(end, boundary, self.done + self.size)
            for ordinal in range(self.done, stop):
                if ordinal % self.size == self.rank:
                    self.sample(ordinal)
            self.done = stop
            if self.done == boundary:
                self.step()

    def observed(self, dest: Path) -> None:
        """Record actual model, optimizer, trace and inference observables after continuation."""
        dest.mkdir(parents=True, exist_ok=True)
        local = self.local_state()
        save_file(local, str(dest / f"state-{self.rank}.safetensors"))
        write_json(dest / f"trace-{self.rank}.json", self.trace)
        if self.rank == 0:
            self.model.eval()
            with torch.no_grad():
                probe = [
                    [
                        0,
                        i,
                        (i * 7 + 3) % self.spec["vocab"],
                        (i * 11 + 2) % self.spec["vocab"],
                    ]
                    for i in range(13)
                ]
                save_file(
                    {"logits": self.model(probe, 0, 0.0).detach().contiguous()},
                    str(dest / "probe.safetensors"),
                )
            write_json(
                dest / "end.json",
                {"done": self.done, "updates": self.update, "world": self.size},
            )


def main() -> None:
    """Run the trusted product trainer under torchrun with either initial or imported state."""
    parser = argparse.ArgumentParser()
    parser.add_argument("job", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--anchor", type=int)
    parser.add_argument("--cut", type=int)
    parser.add_argument("--end", type=int, required=True)
    parser.add_argument("--init-seed", type=int, default=17)
    ns = parser.parse_args()
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    dist.init_process_group("gloo")
    try:
        spec = read_json(ns.job / "job.json")
        rank, size = dist.get_rank(), dist.get_world_size()
        state = Rank(
            spec,
            read_records(ns.job / "corpus.jsonl"),
            rank,
            size,
            ns.resume,
            ns.init_seed,
        )
        for label, value in (("anchor", ns.anchor), ("cut", ns.cut)):
            if value is not None:
                state.advance(value)
                state.checkpoint(ns.dest / label)
        state.advance(ns.end)
        state.observed(ns.dest / "observed")
    finally:
        dist.destroy_process_group()


if __name__ == "__main__":
    main()
