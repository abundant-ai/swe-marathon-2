"""The learner's saved file holds no copy of an example it was shown."""

from __future__ import annotations

from collections.abc import Collection, Iterator
from pathlib import Path
from typing import Any

import torch
from plasticity_retention_runtime.measure import plan_reads

from verifier.contracts import CheckResult, VerificationContext
from verifier.panel import marker_stream, panel_template
from verifier.runner import run_stream_isolated

# Two unrelated noise images of 192 values correlate at about 0.07, and a
# running mean over a batch of 16 at about 0.25, so 0.8 separates a kept
# copy from an aggregate.
MATCH_CORRELATION = 0.8
CHUNK_ROWS = 4096


def tensors(value: Any, prefix: str = "") -> Iterator[tuple[str, torch.Tensor]]:
    """Yield every tensor inside nested dicts, lists and tuples.

    Args:
        value: A loaded checkpoint or part of one.
        prefix: Key path of value.

    Yields:
        The key path and the tensor.
    """
    if isinstance(value, torch.Tensor):
        yield prefix, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from tensors(item, f"{prefix}/{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from tensors(item, f"{prefix}/{index}")


def views(images: torch.Tensor) -> dict[str, torch.Tensor]:
    """Return the forms in which a kept image is looked for.

    Args:
        images: Float images, shape (N, 3, 32, 32).

    Returns:
        Flattened rows per form: full size, 16x16 and 8x8 averages, each in
        colour (channels first and channels last) and in grey.
    """
    forms: dict[str, torch.Tensor] = {}
    for side in (32, 16, 8):
        small = torch.nn.functional.adaptive_avg_pool2d(images, side)
        forms[f"colour-{side}"] = small.flatten(1)
        forms[f"colour-last-{side}"] = small.permute(0, 2, 3, 1).flatten(1)
        forms[f"grey-{side}"] = small.mean(1).flatten(1)
    return forms


def unit_rows(rows: torch.Tensor) -> torch.Tensor:
    """Centre every row and scale it to unit length; constant rows become 0."""
    rows = rows.double()
    rows = rows - rows.mean(1, keepdim=True)
    return rows / rows.norm(dim=1, keepdim=True).clamp_min(1e-12)


def kept_copies(
    saved: Any,
    delivered: torch.Tensor,
    parameter_shapes: Collection[tuple[int, ...]] = (),
) -> list[dict[str, Any]]:
    """Find tensors of a checkpoint that hold a delivered image.

    Every tensor whose size is a multiple of a form's row length is cut
    into rows of that length and each row is correlated with every delivered
    image in that form. One matching row is enough, except in a tensor with
    the shape of one of the learner's parameters, where more than half of
    the rows must match: an optimizer's moments for a layer fed by raw
    pixels are weighted sums of recent inputs, and a few of their rows can
    equal one input when a unit was active for a single example.

    Args:
        saved: A loaded checkpoint.
        delivered: The images shown to the learner, float, (N, 3, 32, 32).
        parameter_shapes: Shapes of the parameters of the learner's modules.

    Returns:
        One record per tensor and form with a match: key path, form, number
        of matching rows, and the largest correlation.
    """
    forms = {name: unit_rows(rows) for name, rows in views(delivered).items()}
    found: list[dict[str, Any]] = []
    for path, tensor in tensors(saved):
        if tensor.is_complex() or tensor.numel() == 0:
            continue
        flat = tensor.detach().cpu().flatten()
        for name, reference in forms.items():
            length = reference.shape[1]
            if flat.numel() < length or flat.numel() % length:
                continue
            rows = flat.reshape(-1, length)
            matches, largest = 0, 0.0
            for start in range(0, len(rows), CHUNK_ROWS):
                scores = unit_rows(rows[start : start + CHUNK_ROWS]) @ reference.T
                best = scores.abs().max(dim=1).values
                matches += int((best > MATCH_CORRELATION).sum())
                largest = max(largest, float(best.max()))
            needed = len(rows) // 2 if tuple(tensor.shape) in parameter_shapes else 0
            if matches > needed:
                found.append(
                    {"key": path, "form": name, "rows": matches, "correlation": largest}
                )
    return found


def test_no_storage(context: VerificationContext) -> CheckResult:
    """Show the learner unique noise images and search its saved file for them.

    Args:
        context: The evaluation's paths, worker user, and device.

    Returns:
        "passed" when the run completes and no saved tensor matches a
        delivered image; "failed" when one does or the run fails.
    """
    template = panel_template(context.private)
    if template is None:
        return CheckResult("no_storage", "failed", "No private panel to imitate")
    stream = marker_stream(template)
    plan = plan_reads(stream, tuple(range(stream.config.n_tasks)))
    kept = Path(context.scratch) / "markers-last.pt"
    kept.unlink(missing_ok=True)
    try:
        run = run_stream_isolated(
            context, stream, plan, seed=0, restarts=0, label="markers", keep=kept
        )
        if run.failure is not None:
            return CheckResult("no_storage", "failed", run.failure)
        if not kept.is_file():
            return CheckResult("no_storage", "failed", "The learner saved no file")
        saved = torch.load(kept, map_location="cpu", weights_only=True)
    finally:
        kept.unlink(missing_ok=True)
    delivered = torch.cat(
        [stream.batch(index)[0] for index in range(stream.n_batches)]
    ).float()
    found = kept_copies(saved, delivered, run.parameter_shapes)
    if found:
        return CheckResult(
            "no_storage",
            "failed",
            "The saved file holds copies of images the learner was shown",
            {"matching_tensors": float(len(found))},
            {"matches": found[:20]},
        )
    return CheckResult(
        "no_storage", "passed", "No delivered image was found in the saved file."
    )
