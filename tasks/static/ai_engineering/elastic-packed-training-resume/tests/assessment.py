"""Measure trusted continuation outputs against an independently optimized dense trajectory."""

import math
from pathlib import Path

import torch
from packedlm.storage import read_json
from safetensors.torch import load_file

FIELDS = ("lineage", "losses", "weights_and_logits", "optimizer")


def close(actual: torch.Tensor, expected: torch.Tensor) -> bool:
    """Apply the operator's documented per-element FP64 tolerance."""
    return (
        actual.shape == expected.shape
        and actual.dtype == expected.dtype
        and torch.isfinite(actual).all().item()
        and torch.allclose(actual, expected, rtol=1e-8, atol=1e-9)
    )


def compare(observed: Path, reference: Path, frontier: int, cut: int) -> dict:
    """Compare actual consumed rows, loss trajectory, model, optimizer and probe outputs."""
    meta = read_json(observed / "end.json")
    truth = read_json(reference / "truth.json")
    targets = load_file(str(reference / "truth.safetensors"))
    pieces = [
        load_file(str(observed / f"state-{r}.safetensors"))
        for r in range(meta["world"])
    ]
    traces = sorted(
        row
        for r in range(meta["world"])
        for row in read_json(observed / f"trace-{r}.json")
    )
    want = truth["traces"][frontier:]
    lineage = len(traces) == len(want) and all(
        a[:2] == b[:2] and a[3] == b[3] for a, b in zip(traces, want)
    )
    losses = lineage and all(
        math.isfinite(a[2]) and abs(a[2] - b[2]) <= 1e-9 + 1e-8 * abs(b[2])
        for a, b in zip(traces, want)
    )
    states = {
        key: close(torch.cat([piece[key] for piece in pieces]), value)
        for key, value in targets.items()
        if key != "probe"
    }
    weights = all(m for k, m in states.items() if k.startswith("weight/"))
    probe = close(
        load_file(str(observed / "probe.safetensors"))["logits"], targets["probe"]
    )
    opt = meta["updates"] == truth["updates"] and all(
        m for k, m in states.items() if not k.startswith("weight/")
    )
    return {
        "lineage": lineage,
        "losses": losses,
        "weights_and_logits": weights and probe,
        "optimizer": opt,
        "replayed_training_tokens": sum(r[3] for r in traces if r[0] < cut),
        "consumed_training_tokens": sum(r[3] for r in traces),
    }


def aggregate(rows: list[dict], planned: int) -> tuple[dict, dict]:
    """Summarize fixed complete-job and component counts, preserving raw work telemetry."""
    if len(rows) != planned or planned <= 0:
        raise RuntimeError("incomplete trusted workload")
    counts = {k: sum(bool(r[k]) for r in rows) for k in FIELDS}
    full = sum(all(r[k] for k in FIELDS) for r in rows)
    w = {"lineage": 0.20, "losses": 0.30, "weights_and_logits": 0.25, "optimizer": 0.25}
    formula = {"name": "packedlm-continuation-components", "version": 1, "weights": w}
    raw = {
        "score_raw": full / planned,
        "passed": full,
        "total": planned,
        "attempted": sum(r["attempted"] for r in rows),
        "components": {k: {"passed": v, "total": planned} for k, v in counts.items()},
        "formula": formula,
    }
    return raw, {
        "formula": formula,
        "reward": sum(w[k] * counts[k] for k in FIELDS) / planned,
        "jobs": rows,
    }
