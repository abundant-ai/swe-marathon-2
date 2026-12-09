"""Independent dense continuation truth, without distributed shards, DCP or StatefulDataLoader."""

import hashlib
import struct
from itertools import pairwise
from pathlib import Path

import torch
from packedlm.model import Decoder
from packedlm.storage import write_json
from safetensors.torch import save_file
from torch.nn import functional as F


def dense_packs(records: list, width: int):
    """Pack consecutive adjacent-token pairs with source record and within-record position."""
    batch = []
    for doc, record in enumerate(records):
        for pos, (x, y) in enumerate(pairwise(record)):
            batch.append([doc, pos, x, y])
            if len(batch) == width:
                yield batch
                batch = []
    if batch:
        yield batch


def exact(job: Path, spec: dict, init_seed: int, end: int, output: Path) -> None:
    """Independently optimize full-shaped parameters, recording losses, corpus identities and state."""
    import json

    torch.manual_seed(init_seed)
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    records = [json.loads(x) for x in (job / "corpus.jsonl").read_text().splitlines()]
    model = Decoder(spec)
    optim = torch.optim.AdamW(
        [
            {"params": [p], "weight_decay": spec["weight_decay"] if p.ndim > 1 else 0.0}
            for p in model.parameters()
        ],
        lr=spec["lr"],
        betas=(0.9, 0.97),
        eps=1e-8,
        foreach=False,
        amsgrad=spec["amsgrad"],
    )
    traces = []
    tokens = 0
    step = 0
    for index, pack in enumerate(dense_packs(records, spec["pack"])):
        if index == end:
            break
        pred = model(pack, index, spec["dropout"])
        loss = F.cross_entropy(
            pred, torch.LongTensor([v[3] for v in pack]), reduction="sum"
        )
        loss.backward()
        tokens += len(pack)
        traces.append(
            [
                index,
                hashlib.sha256(
                    b"".join(struct.pack(">4I", *p) for p in pack)
                ).hexdigest(),
                float(loss.detach()),
                len(pack),
            ]
        )
        if (index + 1) % spec["accumulate"] == 0:
            for p in model.parameters():
                p.grad.div_(tokens)
            torch.nn.utils.clip_grad_norm_(
                model.parameters(), spec["clip"], foreach=False
            )
            for group in optim.param_groups:
                group["lr"] = (
                    spec["lr"]
                    * min(1.0, (step + 1) / spec["warmup"])
                    / (1 + step * spec["decay"])
                )
            optim.step()
            optim.zero_grad(set_to_none=True)
            step += 1
            tokens = 0
    if len(traces) != end or tokens:
        raise ValueError("trusted terminal cut must be a complete update")
    output.mkdir(parents=True, exist_ok=True)
    tensors = {}
    for name, p in model.named_parameters():
        tensors["weight/" + name] = p.detach().flatten().clone()
        for field, v in optim.state[p].items():
            if field != "step":
                tensors[field + "/" + name] = v.detach().flatten().clone()
            elif v.item() != step:
                raise ValueError("unexpected dense optimizer step")
    with torch.no_grad():
        probe = [
            [0, i, (i * 7 + 3) % spec["vocab"], (i * 11 + 2) % spec["vocab"]]
            for i in range(13)
        ]
        tensors["probe"] = model(probe, 0, 0.0).detach().contiguous()
    save_file(tensors, str(output / "truth.safetensors"))
    write_json(output / "truth.json", {"traces": traces, "updates": step})
