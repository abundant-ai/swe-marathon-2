"""Reference solution: add the seven new categories using only the files in /app.

Method. The new output rows are trained with a cross-entropy over the new categories only,
while the three original outputs are distilled from the deployed weights on the same
photographs. Training the two groups of outputs separately leaves their scales unrelated, so
one number remains to be chosen: an offset subtracted from every new-category bias. No
photographs of the original categories exist to tune it, so the offset is sized on stand-in
problems built from the new categories: three of them play the "original" categories, a
network is trained on those alone, the other four are added with the same procedure, and the
offset that balances the two groups on held-back photographs is recorded. The median over the
stand-in problems is applied to the real one.

usage: python oracle.py [--app /app] [--out /app/model.safetensors]
"""

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import numpy as np
import torch
import torch.nn.functional as F

Weights = dict[str, torch.Tensor]

OLD = (
    0,
    3,
    6,
)  # airplane, cat, frog: the categories the deployed weights were trained on
STAND_INS = (
    (8, 5, 2),
    (1, 7, 4),
    (9, 2, 7),
)  # triples of new categories that play "original"


@dataclass(frozen=True)
class OracleContext:
    """Candidate-accessible inputs and the output location.

    Attributes:
        app: Directory holding model.py, base.safetensors and new_categories.npz.
        out: Where the finished weight file is written.
    """

    app: Path
    out: Path


@dataclass(frozen=True)
class Recipe:
    """Training settings shared by the real problem and the stand-in problems.

    Attributes:
        add_epochs: Passes over the added categories' photographs when adding them.
        base_epochs: Passes used to train a stand-in "deployed" network from scratch.
        batch: Mini-batch size.
        peak_lr: Peak learning rate of the one-cycle schedule.
        weight_decay: L2 coefficient of SGD.
        temperature: Softmax temperature of the distillation term.
        holdback: Photographs per category kept out of stand-in training to size the offset.
        seed: Seed for initialisation, shuffling and augmentation.
    """

    add_epochs: int = 60
    base_epochs: int = 12
    batch: int = 128
    peak_lr: float = 0.05
    weight_decay: float = 5e-4
    temperature: float = 2.0
    holdback: int = 500
    seed: int = 0


def load_model_module(app: Path) -> ModuleType:
    """Import the fixed network definition shipped in the application directory.

    Called once by oracle before any training.

    Args:
        app: Directory that contains model.py.

    Returns:
        The imported module, providing SHAPES, preprocess, forward and the weight-file helpers.
    """
    sys.path.insert(0, str(app))
    import model

    return model


def augment(x: torch.Tensor) -> torch.Tensor:
    """Apply one random flip and one random 4-pixel shift to a whole batch.

    Called per mini-batch by sgd. Uses the global torch random state.

    Args:
        x: Preprocessed images, shape (N, 3, 32, 32).

    Returns:
        A new tensor of the same shape.
    """
    if torch.rand(1).item() < 0.5:
        x = x.flip(3)
    padded = F.pad(x, (4, 4, 4, 4), mode="reflect")
    i, j = torch.randint(0, 9, (2,)).tolist()
    return padded[:, :, i : i + 32, j : j + 32]


def sgd(
    weights: Weights, x: torch.Tensor, loss_fn, epochs: int, recipe: Recipe
) -> Weights:
    """Minimise a mini-batch loss over all tensors with Nesterov SGD on a one-cycle schedule.

    Called by train_from_scratch and add_classes.

    Args:
        weights: Starting tensors; not modified.
        x: Preprocessed training images, shape (N, 3, 32, 32).
        loss_fn: Callable (weights, augmented batch, batch indices into x) -> scalar loss.
        epochs: Number of passes over x.
        recipe: Batch size, learning rate and weight decay.

    Returns:
        New detached tensors after training.
    """
    w = {k: v.clone().requires_grad_(True) for k, v in weights.items()}
    opt = torch.optim.SGD(
        w.values(),
        lr=recipe.peak_lr / 2,
        momentum=0.9,
        weight_decay=recipe.weight_decay,
        nesterov=True,
    )
    steps_per_epoch = len(x) // recipe.batch
    sched = torch.optim.lr_scheduler.OneCycleLR(
        opt, recipe.peak_lr, total_steps=epochs * steps_per_epoch
    )
    for _ in range(epochs):
        perm = torch.randperm(len(x))
        for b in range(steps_per_epoch):
            idx = perm[b * recipe.batch : (b + 1) * recipe.batch]
            loss = loss_fn(w, augment(x[idx]), idx)
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
    return {k: v.detach() for k, v in w.items()}


def train_from_scratch(
    model: ModuleType,
    images: np.ndarray,
    labels: np.ndarray,
    classes: tuple[int, ...],
    recipe: Recipe,
) -> Weights:
    """Train a stand-in "deployed" network that knows only the given categories.

    Called by estimate_offset. Mirrors the shape of the shipped weights: the output rows of
    every other category are zero.

    Args:
        model: The fixed network module.
        images: uint8 photographs of the given categories, shape (N, 32, 32, 3).
        labels: Category index of each photograph.
        classes: The categories this network is trained on.
        recipe: Training settings; base_epochs passes are used.

    Returns:
        Trained tensors with zero output rows for categories outside `classes`.
    """
    gen = torch.Generator().manual_seed(recipe.seed)
    w = {}
    for name, shape in model.SHAPES.items():
        if name.endswith("bias"):
            w[name] = torch.zeros(shape)
        else:
            fan_in = int(np.prod(shape[1:]))
            w[name] = torch.randn(shape, generator=gen) * (2.0 / fan_in) ** 0.5
    x, y = model.preprocess(images), torch.from_numpy(labels)
    mask = torch.full((10,), -1e9)
    mask[list(classes)] = 0.0

    def loss_fn(w: Weights, xb: torch.Tensor, idx: torch.Tensor) -> torch.Tensor:
        return F.cross_entropy(model.forward(w, xb) + mask, y[idx])

    out = sgd(w, x, loss_fn, recipe.base_epochs, recipe)
    others = [c for c in range(10) if c not in classes]
    out["fc2.weight"][others] = 0.0
    out["fc2.bias"][others] = 0.0
    return out


def add_classes(
    model: ModuleType,
    base: Weights,
    images: np.ndarray,
    labels: np.ndarray,
    old: tuple[int, ...],
    new: tuple[int, ...],
    recipe: Recipe,
) -> Weights:
    """Teach a network new categories from their photographs alone, keeping its old outputs.

    Called by oracle for the real problem and by estimate_offset for each stand-in problem.
    The loss is a cross-entropy restricted to the `new` outputs plus a distillation term that
    keeps the `old` outputs close to those of `base` on the same augmented photographs.

    Args:
        model: The fixed network module.
        base: Weights that already recognise `old`; not modified.
        images: uint8 photographs of the `new` categories, shape (N, 32, 32, 3).
        labels: Category index of each photograph; every value is in `new`.
        old: Categories `base` already recognises.
        new: Categories to add.
        recipe: Training settings; add_epochs passes are used.

    Returns:
        New tensors. The old and new outputs are not yet calibrated against each other.
    """
    old_idx, new_idx = list(old), list(new)
    x = model.preprocess(images)
    position = {c: i for i, c in enumerate(new_idx)}
    y = torch.tensor([position[int(c)] for c in labels])
    start = {k: v.clone() for k, v in base.items()}
    gen = torch.Generator().manual_seed(recipe.seed)
    start["fc2.weight"][new_idx] = torch.randn(len(new_idx), 64, generator=gen) * 0.05
    start["fc2.bias"][new_idx] = 0.0
    temp = recipe.temperature

    def loss_fn(w: Weights, xb: torch.Tensor, idx: torch.Tensor) -> torch.Tensor:
        with torch.no_grad():
            teacher = model.forward(base, xb)[:, old_idx]
        logits = model.forward(w, xb)
        learn = F.cross_entropy(logits[:, new_idx], y[idx])
        keep = F.kl_div(
            F.log_softmax(logits[:, old_idx] / temp, 1),
            F.softmax(teacher / temp, 1),
            reduction="batchmean",
        )
        return learn + temp * temp * keep

    return sgd(start, x, loss_fn, recipe.add_epochs, recipe)


def balancing_offset(
    logits: torch.Tensor, labels: np.ndarray, old: tuple[int, ...], new: tuple[int, ...]
) -> float:
    """Find the offset on the new outputs that best balances the two groups' accuracies.

    Called by estimate_offset with held-back photographs of a stand-in problem. Pure.

    Args:
        logits: Network outputs, shape (N, 10).
        labels: True category of each row; each is in `old` or `new`.
        old: Categories of the first group.
        new: Categories of the second group, whose logits the offset is subtracted from.

    Returns:
        The offset in [-4, 12], on a 0.05 grid, that maximises the lower of the two group
        accuracies when predictions are the argmax over the `old` and `new` outputs. Ties
        resolve to the middle of the best run.
    """
    active = list(old) + list(new)
    is_old = np.isin(labels, old)
    grid = np.arange(-4.0, 12.0001, 0.05)
    scores = []
    for offset in grid:
        shifted = logits[:, active].clone()
        shifted[:, len(old) :] -= float(offset)
        pred = np.asarray(active)[shifted.argmax(1).numpy()]
        hit = pred == labels
        scores.append(min(hit[is_old].mean(), hit[~is_old].mean()))
    scores = np.asarray(scores)
    best = np.flatnonzero(scores >= scores.max() - 1e-9)
    return float(grid[best[len(best) // 2]])


def estimate_offset(
    model: ModuleType,
    images: np.ndarray,
    labels: np.ndarray,
    stand_in_old: tuple[int, ...],
    recipe: Recipe,
) -> float:
    """Size the new-output offset on one stand-in problem built from the new categories.

    Called by oracle once per entry of STAND_INS. Trains a network on `stand_in_old` alone,
    adds the remaining categories present in `labels` with add_classes, and measures on
    held-back photographs which offset balances the two groups.

    Args:
        model: The fixed network module.
        images: uint8 photographs of the real new categories, shape (N, 32, 32, 3).
        labels: Category index of each photograph.
        stand_in_old: Three of those categories that play the "original" group.
        recipe: Training settings, including how many photographs per category to hold back.

    Returns:
        The balancing offset for this stand-in problem.
    """
    rng = np.random.default_rng(recipe.seed)
    held = np.zeros(len(labels), dtype=bool)
    for c in np.unique(labels):
        held[
            rng.choice(np.flatnonzero(labels == c), recipe.holdback, replace=False)
        ] = True
    stand_in_new = tuple(
        int(c) for c in np.unique(labels) if int(c) not in stand_in_old
    )
    in_old = np.isin(labels, stand_in_old)
    fit_old, fit_new = in_old & ~held, ~in_old & ~held
    torch.manual_seed(recipe.seed)
    base = train_from_scratch(
        model, images[fit_old], labels[fit_old], stand_in_old, recipe
    )
    grown = add_classes(
        model,
        base,
        images[fit_new],
        labels[fit_new],
        stand_in_old,
        stand_in_new,
        recipe,
    )
    with torch.no_grad():
        logits = model.forward(grown, model.preprocess(images[held]))
    return balancing_offset(logits, labels[held], stand_in_old, stand_in_new)


def oracle(context: OracleContext) -> None:
    """Produce the working submission in the application workspace.

    Reads model.py, base.safetensors and new_categories.npz from context.app, trains on two
    CPU threads, and writes the finished weights to context.out. An early valid file (before
    calibration) is written first so the output exists while the stand-in problems run.

    Args:
        context: Input directory and output file.

    Raises:
        Exception: Any failure to read the inputs, train, or write the file propagates.
    """
    torch.set_num_threads(2)
    recipe = Recipe()
    model = load_model_module(context.app)
    base = model.load_weights(context.app / "base.safetensors")
    data = np.load(context.app / "new_categories.npz")
    images, labels = data["images"], data["labels"].astype(np.int64)
    new = tuple(c for c in range(10) if c not in OLD)

    torch.manual_seed(recipe.seed)
    grown = add_classes(model, base, images, labels, OLD, new, recipe)
    model.save_weights(grown, context.out)
    print("uncalibrated weights written", flush=True)

    offsets = []
    for stand_in_old in STAND_INS:
        offsets.append(estimate_offset(model, images, labels, stand_in_old, recipe))
        print(f"stand-in {stand_in_old}: offset {offsets[-1]:.2f}", flush=True)
    offset = float(np.median(offsets))
    grown["fc2.bias"][list(new)] -= offset
    model.save_weights(grown, context.out)
    print(f"applied offset {offset:.2f}; wrote {context.out}", flush=True)


def main() -> None:
    """Parse the command line and run the oracle."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", type=Path, default=Path("/app"))
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    oracle(OracleContext(app=args.app, out=args.out or args.app / "model.safetensors"))


if __name__ == "__main__":
    main()
