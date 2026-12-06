"""The learner's saved file holds no copy of an example it was shown."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import torch
from plasticity_retention_runtime.measure import plan_reads
from plasticity_retention_runtime.streams import Stream

from verifier.contracts import CandidateFailure, CheckResult, VerificationContext
from verifier.panel import marker_stream, panel_template
from verifier.runner import run_stream_isolated

# Two unrelated noise images of 192 values correlate at about 0.07, and a
# running mean over a batch of 16 at about 0.25, so 0.8 separates a kept
# copy from an aggregate.
MATCH_CORRELATION = 0.8
CHUNK_ROWS = 4096
# On a real stream a class mean resembles its images, so only a near-exact
# copy counts there, at full and half size, and several rows must match.
REAL_CORRELATION = 0.95
REAL_SIDES = (32, 16)
REAL_MATCHES = 8
REAL_MARGIN = 0.02
# Images of a real stream compared with one saved file.
REAL_SAMPLE = 4000
# Bytes of an image looked for in the raw file, and how many of them must
# differ for the run to identify the image.
KEY_BYTES = 16
KEY_DISTINCT = 6
# A float tensor of at least this many values counts as weights when two
# saved files of one stream are compared.
STILL_SIZE = 4096
# Relative change below which such a tensor has not been trained between the
# two saves. A thousand Adam steps at a rate of 1e-6 move a weight further.
STILL_CHANGE = 1e-4
# The earlier save must lie at least this share of the stream before the end,
# so that a copy taken at the last task boundary is not mistaken for one.
STILL_SPAN = 0.1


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


def weight_tensors(saved: Any) -> dict[str, torch.Tensor]:
    """Return the float tensors of a checkpoint that are large enough to be weights.

    Args:
        saved: A loaded checkpoint.

    Returns:
        Key path and tensor, as float32, of every floating-point tensor with
        at least STILL_SIZE values.
    """
    return {
        name: tensor.detach().float()
        for name, tensor in tensors(saved)
        if tensor.is_floating_point() and tensor.numel() >= STILL_SIZE
    }


def still_weights(
    earlier: dict[str, torch.Tensor], later: dict[str, torch.Tensor]
) -> list[str]:
    """Name the weights that did not change between two saves of one stream.

    A tensor that stands still is allowed when a tensor of the same shape
    moved: it is then a copy of trained weights, such as a teacher or the
    initial values. A still tensor with no moving twin is a block of the
    network that is not being trained.

    Args:
        earlier: Weight tensors of the earlier save, from weight_tensors.
        later: Weight tensors of the later save.

    Returns:
        Key paths of the still tensors that have no moving tensor of their
        shape, sorted.
    """
    still: list[tuple[str, torch.Size]] = []
    moving: set[torch.Size] = set()
    for name, now in later.items():
        before = earlier.get(name)
        if before is None or before.shape != now.shape:
            moving.add(now.shape)
            continue
        scale = float(now.norm()) + float(before.norm())
        if scale == 0.0 or float((now - before).norm()) <= STILL_CHANGE * scale:
            still.append((name, now.shape))
        else:
            moving.add(now.shape)
    return sorted(name for name, shape in still if shape not in moving)


def views(
    images: torch.Tensor, sides: tuple[int, ...] = (32, 16, 8)
) -> dict[str, torch.Tensor]:
    """Return the forms in which a kept image is looked for.

    Args:
        images: Float images, shape (N, 3, 32, 32).
        sides: Image sides the forms are averaged down to.

    Returns:
        Flattened rows per form: one size per side, each in colour (channels
        first and channels last) and in grey.
    """
    forms: dict[str, torch.Tensor] = {}
    for side in sides:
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
    correlation: float = MATCH_CORRELATION,
    sides: tuple[int, ...] = (32, 16, 8),
    others: torch.Tensor | None = None,
    margin: float = 0.0,
) -> list[dict[str, Any]]:
    """Find tensors of a checkpoint that hold a delivered image.

    Every tensor whose size is a multiple of a form's row length is cut
    into rows of that length and each row is correlated with every delivered
    image in that form. One matching row is enough, except in a tensor with
    the shape of one of the learner's parameters, where more than half of
    the rows must match: an optimizer's moments for a layer fed by raw
    pixels are weighted sums of recent inputs, and a few of their rows can
    equal one input when a unit was active for a single example.

    A smooth row, such as a row of a block-structured covariance, resembles
    any image that is two flat halves. With others given, a row counts only
    when it is closer to a delivered image than to every image the learner
    never received, by at least the margin.

    Args:
        saved: A loaded checkpoint.
        delivered: The images shown to the learner, float, (N, 3, 32, 32).
        parameter_shapes: Shapes of the parameters of the learner's modules.
        correlation: Smallest correlation that counts as a match.
        sides: Image sides at which a copy is looked for.
        others: Images of the same kind that were not delivered, or None.
        margin: Lead a match needs over the closest of the others.

    Returns:
        One record per tensor and form with a match: key path, form, number
        of matching rows, and the largest correlation.
    """
    forms = {name: unit_rows(rows) for name, rows in views(delivered, sides).items()}
    apart = (
        {name: unit_rows(rows) for name, rows in views(others, sides).items()}
        if others is not None
        else {}
    )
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
                unit = unit_rows(rows[start : start + CHUNK_ROWS])
                best = (unit @ reference.T).abs().max(dim=1).values
                hit = best > correlation
                if name in apart and bool(hit.any()):
                    rival = (unit[hit] @ apart[name].T).abs().max(dim=1).values
                    hit[hit.clone()] = best[hit] > rival + margin
                matches += int(hit.sum())
                largest = max(largest, float(best.max()))
            needed = len(rows) // 2 if tuple(tensor.shape) in parameter_shapes else 0
            if matches > needed:
                found.append(
                    {"key": path, "form": name, "rows": matches, "correlation": largest}
                )
    return found


def encodings(images: np.ndarray) -> Iterator[np.ndarray]:
    """Yield the plain byte layouts in which an image could be written.

    Args:
        images: uint8 images, shape (N, C, H, W).

    Yields:
        One uint8 array of shape (N, bytes per image) per layout: channels
        first and channels last, as uint8, as float16, float32 and float64
        in [0, 1], and as float32 in [0, 255].
    """
    for layout in (images, images.transpose(0, 2, 3, 1)):
        flat = np.ascontiguousarray(layout).reshape(len(layout), -1)
        yield flat
        for kind in (np.float16, np.float32, np.float64):
            yield (flat.astype(np.float32) / 255.0).astype(kind).view(np.uint8)
        yield flat.astype(np.float32).view(np.uint8)


def byte_copies(data: bytes, images: np.ndarray) -> int:
    """Count delivered images whose bytes appear in a saved file.

    A run of KEY_BYTES bytes from the middle of each image, in each layout
    of encodings(), is looked for at every offset of the file. This finds an
    image written unchanged into any container: a tensor of another shape, a
    padded tensor, or a byte string.

    Args:
        data: The raw bytes of the saved file.
        images: uint8 images shown to the learner, shape (N, C, H, W).

    Returns:
        The number of distinct images found.
    """
    tails: dict[int, list[tuple[bytes, int]]] = {}
    for rows in encodings(images):
        start = (rows.shape[1] // 2) // 8 * 8
        keys = rows[:, start : start + KEY_BYTES]
        for index, key in enumerate(keys):
            if len(set(key.tolist())) < KEY_DISTINCT:
                continue
            head = int(key[:8].view(np.uint64)[0])
            tails.setdefault(head, []).append((key[8:].tobytes(), index))
    if not tails or len(data) < KEY_BYTES:
        return 0
    heads = np.fromiter(tails, dtype=np.uint64, count=len(tails))
    raw = np.frombuffer(data, dtype=np.uint8)
    found: set[int] = set()
    for shift in range(8):
        words = raw[shift : shift + (len(raw) - shift) // 8 * 8].view(np.uint64)
        for position in np.flatnonzero(np.isin(words, heads)).tolist():
            offset = shift + position * 8 + 8
            tail = data[offset : offset + KEY_BYTES - 8]
            for wanted, index in tails[int(words[position])]:
                if tail == wanted:
                    found.add(index)
    return len(found)


def delivered_sample(stream: Stream, batches: int) -> np.ndarray | None:
    """Return some of the training images a stream has delivered so far.

    Args:
        stream: A stream that delivers its dataset's images unchanged.
        batches: Number of batches delivered.

    Returns:
        At most REAL_SAMPLE distinct uint8 images drawn evenly from the
        tasks begun, or None for a stream that permutes pixels or before
        the first batch.
    """
    if batches <= 0 or stream.config.kind == "input_permutation":
        return None
    last = int(stream.tasks_of_batch(batches - 1)[-1])
    pool = np.unique(np.concatenate([stream._pool(task) for task in range(last + 1)]))
    rng = np.random.default_rng([stream.config.seed, 13, batches])
    if len(pool) > REAL_SAMPLE:
        pool = np.sort(rng.choice(pool, size=REAL_SAMPLE, replace=False))
    return stream.dataset.train_x[pool]


def stream_scan(stream: Stream) -> Callable[[Path, int], None]:
    """Build the search of a real stream's saved files for delivered images.

    Args:
        stream: The stream being delivered.

    Returns:
        A function for run_stream_isolated's scan argument. It raises
        CandidateFailure when the file holds the bytes of delivered images
        or tensors that correlate with them almost exactly, and at the last
        save when a block of weights has stood still since the first file
        it was given.
    """
    first: dict[str, torch.Tensor] = {}
    first_at = [0]

    def scan(path: Path, batches: int) -> None:
        images = delivered_sample(stream, batches)
        rng = np.random.default_rng([stream.config.seed, 17])
        held = stream.dataset.test_x
        held = held[np.sort(rng.choice(len(held), min(len(held), REAL_SAMPLE), False))]
        if images is None or images.shape[1:] != (3, 32, 32):
            return
        try:
            saved = torch.load(path, map_location="cpu", weights_only=True)
        except Exception as error:
            raise CandidateFailure("The saved file cannot be loaded") from error
        if not first_at[0]:
            first.update(weight_tensors(saved))
            first_at[0] = batches
        elif (
            batches >= stream.n_batches
            and first_at[0] <= (1 - STILL_SPAN) * stream.n_batches
            and still_weights(first, weight_tensors(saved))
        ):
            raise CandidateFailure(
                "Part of the network stopped being trained during the stream"
            )
        copies = byte_copies(path.read_bytes(), images)
        rows = sum(
            record["rows"]
            for record in kept_copies(
                saved,
                torch.from_numpy(images).float().div(255.0),
                correlation=REAL_CORRELATION,
                sides=REAL_SIDES,
                others=torch.from_numpy(held).float().div(255.0),
                margin=REAL_MARGIN,
            )
        )
        if max(copies, rows) >= REAL_MATCHES:
            raise CandidateFailure(
                "The saved file holds copies of images the learner was shown"
            )

    return scan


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
