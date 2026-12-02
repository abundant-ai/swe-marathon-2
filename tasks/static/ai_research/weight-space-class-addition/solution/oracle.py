"""Reference solution: three-level devices, seven new categories, 100 labels per category,
about one label in five wrong.

Uses only the files in /app. Method.

00. Label check. The labelled photographs are split in two halves. A labelling network
   (step 0) trained with one half's labels scores the other half, so no label is judged by a
   network that saw it. In each category the fifth of the labels with the least support is
   set aside and those photographs are treated as unlabelled from then on.

0. Labelling. Only 100 photographs per new category carry a label. A first network is trained
   on those 700 (new-category cross-entropy plus distillation of the original outputs), its
   predictions label the rest, a second network is trained on all photographs with those
   labels, and a consistency stage follows: an averaged copy of the network labels a lightly
   augmented view, and the network is trained to give the same answer on a heavily augmented
   view when the averaged copy is confident. The final predictions become the labels that
   steps 1 to 3 use; the 700 given labels are kept as they are.
1. Float training. The new output rows are trained with a cross-entropy over the new
   categories only, while the three original outputs are distilled from the deployed weights
   run unrounded, the way the old devices run them. Photographs are held back for step 3.
2. Three-level training. The float result is fine-tuned with the rounding in the forward pass
   and a straight-through gradient. The level of each tensor follows its mean weight
   magnitude, and all ten outputs are distilled from the float result of step 1. The saved
   tensors hold exactly three levels, so the devices' own rounding leaves them unchanged.
3. Calibration. One offset is subtracted from every new-category bias (biases are not
   rounded). It is sized on stand-in problems built from the new categories: three of them
   play the "original" categories, a float network is trained on those alone, the other four
   are added with steps 1 and 2, and the offset that balances the two groups on held-back
   photographs is found. The stand-in networks train on predicted labels, but the balance is
   found on the 700 photographs whose label was given, because agreement with predicted
   labels flatters the added group. What is carried over is the leak rate at that offset: the
   share of photographs of the added categories that the network assigns to an "original"
   one. The real offset is the one that gives the same leak rate on held-back real
   photographs, which needs no labels at all.

The stand-in "deployed" networks must be as strongly trained as the real one (30 epochs here
gives last-layer weight norms close to those of base.safetensors), and the leak rate carries
over between problems better than the raw offset.

usage: python oracle.py [--app /app] [--out /app/model.safetensors]
"""

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import numpy as np
import torch
import torch.nn.functional as F

Weights = dict[str, torch.Tensor]
LossFn = Callable[[Weights, torch.Tensor, torch.Tensor], torch.Tensor]

# airplane, cat, frog: the categories the deployed weights were trained on
OLD = (0, 3, 6)
# triples of new categories that play the "original" group in the stand-in problems
STAND_INS = ((8, 5, 2), (1, 7, 4), (9, 2, 7))
OFFSET_GRID = np.arange(-4.0, 12.0001, 0.05)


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
        ternary_epochs: Passes of three-level fine-tuning after float training.
        ternary_lr: Peak learning rate of the three-level fine-tuning.
        ternary_scale: Level of a tensor as a multiple of its mean absolute weight.
        start_steps: SGD steps of the first network, trained on the labelled photographs.
        relabel_epochs: Passes of the second network over all photographs with first labels.
        consistency_steps: SGD steps of the consistency stage.
        consistency_lr: Peak learning rate of the consistency stage.
        confidence: Probability the averaged copy must reach for a label to be used.
        unlabelled_ratio: Unlabelled photographs per labelled one in a consistency batch.
        clean_drop: Share of the given labels to distrust (0 skips the check).
        clean_steps: Consistency steps of each half-trained checking network.
        holdback: Photographs per category kept out of training to size the offset.
        seed: Seed for initialisation, shuffling, augmentation and the held-back split.
    """

    add_epochs: int = 40
    base_epochs: int = 30
    batch: int = 128
    peak_lr: float = 0.05
    weight_decay: float = 5e-4
    temperature: float = 2.0
    ternary_epochs: int = 20
    ternary_lr: float = 0.02
    ternary_scale: float = 1.0
    start_steps: int = 1500
    relabel_epochs: int = 20
    consistency_steps: int = 16000
    consistency_lr: float = 0.03
    confidence: float = 0.8
    unlabelled_ratio: int = 3
    clean_drop: float = 0.2
    clean_steps: int = 6000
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
    weights: Weights,
    x: torch.Tensor,
    loss_fn: LossFn,
    epochs: int,
    recipe: Recipe,
    peak_lr: float | None = None,
) -> Weights:
    """Minimise a mini-batch loss over all tensors with Nesterov SGD on a one-cycle schedule.

    Called by train_from_scratch, add_classes and make_ternary. Gradients are clipped to norm 5.

    Args:
        weights: Starting tensors; not modified.
        x: Preprocessed training images, shape (N, 3, 32, 32).
        loss_fn: Maps (weights, augmented batch, batch indices into x) to a scalar loss.
        epochs: Number of passes over x.
        recipe: Batch size, learning rate and weight decay.
        peak_lr: Peak learning rate; recipe.peak_lr when omitted.

    Returns:
        New detached tensors after training.
    """
    peak = recipe.peak_lr if peak_lr is None else peak_lr
    w = {k: v.clone().requires_grad_(True) for k, v in weights.items()}
    opt = torch.optim.SGD(
        w.values(),
        lr=peak / 2,
        momentum=0.9,
        weight_decay=recipe.weight_decay,
        nesterov=True,
    )
    steps_per_epoch = max(1, len(x) // recipe.batch)
    sched = torch.optim.lr_scheduler.OneCycleLR(
        opt, peak, total_steps=epochs * steps_per_epoch
    )
    for _ in range(epochs):
        perm = torch.randperm(len(x))
        for b in range(steps_per_epoch):
            idx = perm[b * recipe.batch : (b + 1) * recipe.batch]
            loss = loss_fn(w, augment(x[idx]), idx)
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(list(w.values()), 5.0)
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

    Called by stand_in_leak. Mirrors the shape of the shipped weights: the output rows of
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
    epochs: int | None = None,
) -> Weights:
    """Teach a network new categories from their photographs alone, keeping its old outputs.

    Called by grow as its first part and by labelling_network.
    The loss is a cross-entropy restricted to the `new` outputs plus a distillation term that
    keeps the `old` outputs close to those of `base` on the same augmented photographs.

    Args:
        model: The fixed network module.
        base: Weights that already recognise `old`; not modified.
        images: uint8 photographs of the `new` categories, shape (N, 32, 32, 3).
        labels: Category index of each photograph; every value is in `new`.
        old: Categories `base` already recognises.
        new: Categories to add.
        recipe: Training settings.
        epochs: Passes over the photographs; recipe.add_epochs when omitted.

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

    passes = recipe.add_epochs if epochs is None else epochs
    return sgd(start, x, loss_fn, passes, recipe)


def strong_augment(x: torch.Tensor) -> torch.Tensor:
    """Heavily augment a batch: flip and shift, brightness and contrast jitter, a blank patch.

    Called by consistency_train for the views the network is trained on.

    Args:
        x: Preprocessed images, shape (N, 3, 32, 32).

    Returns:
        A new tensor of the same shape. Brightness and contrast vary per image; the 12x12
        blank patch varies per group of 16 images.
    """
    x = augment(x)
    n = len(x)
    brightness = (torch.rand(n, 1, 1, 1) - 0.5) * 1.2
    contrast = 1.0 + (torch.rand(n, 1, 1, 1) - 0.5) * 0.8
    mean = x.mean(dim=(1, 2, 3), keepdim=True)
    x = ((x - mean) * contrast + mean + brightness).clone()
    for i in range(0, n, 16):
        a, b = torch.randint(0, 21, (2,)).tolist()
        x[i : i + 16, :, a : a + 12, b : b + 12] = 0.0
    return x


def predict_new(
    model: ModuleType, weights: Weights, x: torch.Tensor, new: tuple[int, ...]
) -> np.ndarray:
    """Label photographs with the most likely new category, averaging over a mirror image.

    Called by labelling_network and pseudo_labels.

    Args:
        model: The fixed network module.
        weights: A network whose `new` outputs have been trained.
        x: Preprocessed images, shape (N, 3, 32, 32).
        new: The new categories; only their outputs compete.

    Returns:
        Category index for each image, shape (N,), every value in `new`.
    """
    new_idx = list(new)
    out = []
    with torch.no_grad():
        for i in range(0, len(x), 2000):
            xb = x[i : i + 2000]
            p = F.softmax(model.forward(weights, xb)[:, new_idx], 1)
            p = p + F.softmax(model.forward(weights, xb.flip(3))[:, new_idx], 1)
            out.append(p.argmax(1))
    return np.asarray(new_idx)[torch.cat(out).numpy()]


def consistency_train(
    model: ModuleType,
    base: Weights,
    start: Weights,
    x: torch.Tensor,
    labels: np.ndarray,
    old: tuple[int, ...],
    new: tuple[int, ...],
    recipe: Recipe,
    steps: int | None = None,
) -> Weights:
    """Improve a labelling network with consistency between light and heavy augmentations.

    Called by labelling_network. Each step draws 64 labelled photographs and
    64 * recipe.unlabelled_ratio unlabelled ones. An exponential average of the weights labels
    a lightly augmented view of the unlabelled photographs; where its confidence reaches
    recipe.confidence the network is trained to give that label on a heavily augmented view.
    The original outputs are distilled from `base` throughout.

    Args:
        model: The fixed network module.
        base: The deployed weights, run unrounded; the teacher for the original outputs.
        start: Network to start from; not modified.
        x: All preprocessed photographs, shape (N, 3, 32, 32).
        labels: Category index per photograph, or -1 where no label was given.
        old: The original categories.
        new: The new categories.
        recipe: consistency_steps, consistency_lr, confidence, unlabelled_ratio, temperature.
        steps: Number of SGD steps; recipe.consistency_steps when omitted.

    Returns:
        The exponentially averaged weights after training.
    """
    old_idx, new_idx = list(old), list(new)
    labelled = torch.from_numpy(np.flatnonzero(labels >= 0))
    unlabelled = torch.from_numpy(np.flatnonzero(labels < 0))
    position = {c: i for i, c in enumerate(new_idx)}
    y = torch.tensor([position.get(int(c), -1) for c in labels])
    temp = recipe.temperature
    w = {k: v.clone().requires_grad_(True) for k, v in start.items()}
    average = {k: v.clone() for k, v in start.items()}
    opt = torch.optim.SGD(
        w.values(),
        lr=recipe.consistency_lr / 2,
        momentum=0.9,
        weight_decay=recipe.weight_decay,
        nesterov=True,
    )
    total = recipe.consistency_steps if steps is None else steps
    sched = torch.optim.lr_scheduler.OneCycleLR(
        opt, recipe.consistency_lr, total_steps=total
    )
    for _ in range(total):
        a = labelled[torch.randint(0, len(labelled), (64,))]
        u = unlabelled[
            torch.randint(0, len(unlabelled), (64 * recipe.unlabelled_ratio,))
        ]
        light = augment(x[u])
        batch = torch.cat([augment(x[a]), strong_augment(x[u])])
        with torch.no_grad():
            guess = F.softmax(model.forward(average, light)[:, new_idx], 1)
            confidence, target = guess.max(1)
            use = (confidence >= recipe.confidence).float()
            teacher = model.forward(base, batch)[:, old_idx]
        logits = model.forward(w, batch)
        given = F.cross_entropy(logits[:64, new_idx], y[a])
        guessed = (
            F.cross_entropy(logits[64:, new_idx], target, reduction="none") * use
        ).mean()
        keep = F.kl_div(
            F.log_softmax(logits[:, old_idx] / temp, 1),
            F.softmax(teacher / temp, 1),
            reduction="batchmean",
        )
        loss = given + guessed + temp * temp * keep
        opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(list(w.values()), 5.0)
        opt.step()
        sched.step()
        with torch.no_grad():
            for k, value in w.items():
                average[k].mul_(0.999).add_(value.detach(), alpha=0.001)
    return average


def labelling_network(
    model: ModuleType,
    base: Weights,
    images: np.ndarray,
    labels: np.ndarray,
    old: tuple[int, ...],
    new: tuple[int, ...],
    recipe: Recipe,
    steps: int | None = None,
) -> Weights:
    """Train a network that labels photographs, from the labels that are given.

    Called by pseudo_labels and trusted_labels. Trains in turn on the labelled photographs
    only, on all photographs with that network's labels, and with consistency_train.

    Args:
        model: The fixed network module.
        base: The deployed weights, run unrounded.
        images: uint8 photographs of the new categories, shape (N, 32, 32, 3).
        labels: Category index per photograph, or -1 where no label is to be used.
        old: The original categories.
        new: The new categories.
        recipe: Training settings.
        steps: Consistency steps; recipe.consistency_steps when omitted.

    Returns:
        The labelling network's weights.
    """
    known = labels >= 0
    x = model.preprocess(images)
    steps_per_epoch = max(1, int(known.sum()) // recipe.batch)
    first = add_classes(
        model,
        base,
        images[known],
        labels[known],
        old,
        new,
        recipe,
        epochs=max(1, recipe.start_steps // steps_per_epoch),
    )
    filled = np.where(known, labels, predict_new(model, first, x, new))
    second = add_classes(
        model, base, images, filled, old, new, recipe, epochs=recipe.relabel_epochs
    )
    return consistency_train(model, base, second, x, labels, old, new, recipe, steps)


def trusted_labels(
    model: ModuleType,
    base: Weights,
    images: np.ndarray,
    given: np.ndarray,
    old: tuple[int, ...],
    new: tuple[int, ...],
    recipe: Recipe,
) -> np.ndarray:
    """Set aside the given labels that are most likely wrong.

    Called by oracle before pseudo_labels. The labelled photographs are split in two halves;
    a labelling network trained with one half's labels (the other half treated as unlabelled)
    scores the other half, so no label is judged by a network that saw it. Within each
    category the labels to which that network gives the lowest probability are dropped.

    Args:
        model: The fixed network module.
        base: The deployed weights, run unrounded.
        images: uint8 photographs of the new categories, shape (N, 32, 32, 3).
        given: The labels as supplied, -1 where none was given.
        old: The original categories.
        new: The new categories.
        recipe: clean_drop is the share dropped per category; clean_steps the consistency
            steps of each half-trained network.

    Returns:
        A copy of `given` with the distrusted labels replaced by -1.
    """
    if recipe.clean_drop <= 0:
        return given.copy()
    new_idx = list(new)
    rng = np.random.default_rng(recipe.seed)
    labelled = np.flatnonzero(given >= 0)
    half = np.zeros(len(given), dtype=bool)
    for c in new_idx:
        members = rng.permutation(labelled[given[labelled] == c])
        half[members[: len(members) // 2]] = True
    x = model.preprocess(images)
    support = np.zeros(len(given))
    for judged in (half, (given >= 0) & ~half):
        visible = np.where(judged, -1, given)
        net = labelling_network(
            model, base, images, visible, old, new, recipe, recipe.clean_steps
        )
        idx = np.flatnonzero(judged)
        with torch.no_grad():
            xb = x[torch.from_numpy(idx)]
            p = F.softmax(model.forward(net, xb)[:, new_idx], 1)
            p = (p + F.softmax(model.forward(net, xb.flip(3))[:, new_idx], 1)) / 2
        col = torch.tensor([new_idx.index(int(c)) for c in given[idx]])
        support[idx] = p[torch.arange(len(idx)), col].numpy()
    trusted = given.copy()
    for c in new_idx:
        members = labelled[given[labelled] == c]
        order = members[np.argsort(support[members])]
        trusted[order[: round(recipe.clean_drop * len(members))]] = -1
    return trusted


def pseudo_labels(
    model: ModuleType,
    base: Weights,
    images: np.ndarray,
    labels: np.ndarray,
    old: tuple[int, ...],
    new: tuple[int, ...],
    recipe: Recipe,
) -> np.ndarray:
    """Give every photograph a label, starting from the few that have a trusted one.

    Called once by oracle. Trusted labels are never overwritten.

    Args:
        model: The fixed network module.
        base: The deployed weights, run unrounded.
        images: uint8 photographs of the new categories, shape (N, 32, 32, 3).
        labels: Trusted category index per photograph, or -1 where there is none.
        old: The original categories.
        new: The new categories.
        recipe: Training settings.

    Returns:
        A copy of `labels` with every -1 replaced by a predicted new category.
    """
    known = labels >= 0
    net = labelling_network(model, base, images, labels, old, new, recipe)
    x = model.preprocess(images)
    return np.where(known, labels, predict_new(model, net, x, new))


def three_level(weights: Weights, scale: float) -> Weights:
    """Round every weight tensor to three levels around a mean-magnitude scale.

    Called by make_ternary in the forward pass and for the final tensors. With
    s = scale * mean|w| per tensor, entries become -s, 0 or +s (0 when |w| < s / 2). The
    result is a fixed point of the devices' own rounding, whose scale is the largest magnitude.

    Args:
        weights: Float tensors by name; not modified.
        scale: Multiple of the tensor's mean absolute value used as the level.

    Returns:
        New tensors; biases are passed through unchanged.
    """
    out = {}
    for name, tensor in weights.items():
        if name.endswith("weight"):
            s = scale * tensor.detach().abs().mean().clamp_min(1e-12)
            out[name] = torch.round(tensor / s).clamp(-1, 1) * s
        else:
            out[name] = tensor
    return out


def make_ternary(
    model: ModuleType,
    floats: Weights,
    images: np.ndarray,
    labels: np.ndarray,
    new: tuple[int, ...],
    recipe: Recipe,
) -> Weights:
    """Fine-tune a float solution so that it works with three levels per weight tensor.

    Called by grow after add_classes. The forward pass uses three_level weights with a
    straight-through gradient to the underlying float tensors. The loss keeps the new-category
    cross-entropy and distils every output of the float solution.

    Args:
        model: The fixed network module.
        floats: Float weights from add_classes; they are the teacher and the starting point.
        images: uint8 photographs of the `new` categories, shape (N, 32, 32, 3).
        labels: Category index of each photograph; every value is in `new`.
        new: The added categories.
        recipe: Training settings; ternary_epochs, ternary_lr and ternary_scale are used.

    Returns:
        Tensors whose weight tensors hold exactly three levels each.
    """
    new_idx = list(new)
    old_idx = [c for c in range(10) if c not in new]
    x = model.preprocess(images)
    position = {c: i for i, c in enumerate(new_idx)}
    y = torch.tensor([position[int(c)] for c in labels])
    temp = recipe.temperature

    def distil(student: torch.Tensor, teacher: torch.Tensor) -> torch.Tensor:
        return (
            temp
            * temp
            * F.kl_div(
                F.log_softmax(student / temp, 1),
                F.softmax(teacher / temp, 1),
                reduction="batchmean",
            )
        )

    def loss_fn(w: Weights, xb: torch.Tensor, idx: torch.Tensor) -> torch.Tensor:
        with torch.no_grad():
            teacher = model.forward(floats, xb)
        rounded = three_level(w, recipe.ternary_scale)
        straight = {k: w[k] + (rounded[k] - w[k]).detach() for k in w}
        logits = model.forward(straight, xb)
        return (
            F.cross_entropy(logits[:, new_idx], y[idx])
            + distil(logits[:, new_idx], teacher[:, new_idx])
            + distil(logits[:, old_idx], teacher[:, old_idx])
            + 0.05 * F.mse_loss(logits, teacher)
        )

    tuned = sgd(floats, x, loss_fn, recipe.ternary_epochs, recipe, recipe.ternary_lr)
    return three_level(tuned, recipe.ternary_scale)


def grow(
    model: ModuleType,
    base: Weights,
    images: np.ndarray,
    labels: np.ndarray,
    old: tuple[int, ...],
    new: tuple[int, ...],
    recipe: Recipe,
) -> Weights:
    """Add categories to a network and make the result three-level (parts 1 and 2).

    Called by oracle for the real problem and by stand_in_leak for each stand-in problem.

    Args:
        model: The fixed network module.
        base: Weights that recognise `old` when run as float; not modified.
        images: uint8 photographs of the `new` categories.
        labels: Category index of each photograph.
        old: Categories `base` already recognises.
        new: Categories to add.
        recipe: Training settings.

    Returns:
        Three-level weights whose old and new outputs are not yet calibrated to each other.
    """
    floats = add_classes(model, base, images, labels, old, new, recipe)
    return make_ternary(model, floats, images, labels, new, recipe)


def predictions(
    logits: torch.Tensor, old: tuple[int, ...], new: tuple[int, ...], offset: float
) -> np.ndarray:
    """Predicted category per row after subtracting an offset from the new outputs.

    Called by balanced_leak and leak_rate. Only the `old` and `new` outputs compete, so the
    zero rows of a stand-in network cannot win. Pure.

    Args:
        logits: Network outputs, shape (N, 10).
        old: Categories of the first group.
        new: Categories whose logits the offset is subtracted from.
        offset: Amount subtracted from every `new` logit.

    Returns:
        Category index of the largest remaining logit in each row, shape (N,).
    """
    active = list(old) + list(new)
    shifted = logits[:, active].clone()
    shifted[:, len(old) :] -= offset
    return np.asarray(active)[shifted.argmax(1).numpy()]


def leak_rate(
    logits: torch.Tensor, old: tuple[int, ...], new: tuple[int, ...], offset: float
) -> float:
    """Share of photographs of the added categories that are assigned to an original one.

    Called by balanced_leak and matching_offset. Pure.

    Args:
        logits: Outputs for photographs that all belong to `new` categories, shape (N, 10).
        old: The original categories.
        new: The added categories.
        offset: Amount subtracted from every `new` logit before the argmax.

    Returns:
        A fraction in [0, 1]; it rises as the offset rises.
    """
    return float(np.isin(predictions(logits, old, new, offset), old).mean())


def balanced_leak(
    logits: torch.Tensor, labels: np.ndarray, old: tuple[int, ...], new: tuple[int, ...]
) -> float:
    """Leak rate at the offset that balances the two groups on a stand-in problem.

    Called by stand_in_leak with held-back photographs of both groups. Pure.

    Args:
        logits: Network outputs, shape (N, 10).
        labels: True category of each row; each is in `old` or `new`.
        old: Categories playing the original group.
        new: Categories playing the added group.

    Returns:
        The leak rate of the `new` rows at the offset on OFFSET_GRID that maximises the lower
        of the two group accuracies (the middle of the best run on ties).
    """
    is_old = np.isin(labels, old)
    scores = []
    for offset in OFFSET_GRID:
        hit = predictions(logits, old, new, float(offset)) == labels
        scores.append(min(hit[is_old].mean(), hit[~is_old].mean()))
    scores = np.asarray(scores)
    best = np.flatnonzero(scores >= scores.max() - 1e-9)
    offset = float(OFFSET_GRID[best[len(best) // 2]])
    return leak_rate(logits[torch.from_numpy(~is_old)], old, new, offset)


def matching_offset(
    logits: torch.Tensor, old: tuple[int, ...], new: tuple[int, ...], leak: float
) -> float:
    """Offset at which the real problem shows a given leak rate.

    Called by oracle with the real held-back photographs. Pure.

    Args:
        logits: Outputs for held-back photographs of the added categories, shape (N, 10).
        old: The original categories.
        new: The added categories.
        leak: Target leak rate taken from the stand-in problems.

    Returns:
        The offset on OFFSET_GRID whose leak rate is closest to `leak`.
    """
    rates = np.asarray([leak_rate(logits, old, new, float(o)) for o in OFFSET_GRID])
    return float(OFFSET_GRID[int(np.argmin(np.abs(rates - leak)))])


def stand_in_leak(
    model: ModuleType,
    images: np.ndarray,
    labels: np.ndarray,
    given: np.ndarray,
    held: np.ndarray,
    stand_in_old: tuple[int, ...],
    recipe: Recipe,
) -> float:
    """Measure the balancing leak rate on one stand-in problem built from the new categories.

    Called by oracle once per entry of STAND_INS. Trains a network on `stand_in_old` alone
    and adds the remaining categories with grow, both on predicted labels. The balance is
    then found on the photographs whose label was given, which take no part in the stand-in
    training: measured against predicted labels the added group looks better than it is and
    the balance comes out at too small an offset.

    Args:
        model: The fixed network module.
        images: uint8 photographs of the real new categories, shape (N, 32, 32, 3).
        labels: Category index of each photograph, predicted where none was given.
        given: The labels as supplied, -1 where none was given.
        held: Boolean mask of the photographs kept out of all training.
        stand_in_old: Three of the categories that play the "original" group.
        recipe: Training settings.

    Returns:
        The leak rate at the balancing offset of this stand-in problem.
    """
    stand_in_new = tuple(
        int(c) for c in np.unique(labels) if int(c) not in stand_in_old
    )
    usable = ~held & (given < 0)
    in_old = np.isin(labels, stand_in_old)
    fit_old, fit_new = in_old & usable, ~in_old & usable
    torch.manual_seed(recipe.seed)
    base = train_from_scratch(
        model, images[fit_old], labels[fit_old], stand_in_old, recipe
    )
    grown = grow(
        model,
        base,
        images[fit_new],
        labels[fit_new],
        stand_in_old,
        stand_in_new,
        recipe,
    )
    known = given >= 0
    with torch.no_grad():
        logits = model.forward(grown, model.preprocess(images[known]))
    return balanced_leak(logits, given[known], stand_in_old, stand_in_new)


def held_back_mask(
    labels: np.ndarray, eligible: np.ndarray, per_class: int, seed: int
) -> np.ndarray:
    """Choose the photographs that no training run may use.

    Called once by oracle; the real leak rate is measured on these photographs.

    Args:
        labels: Category index of each photograph (predicted where none was given).
        eligible: Boolean mask of the photographs that may be held back; the ones with a
            given label are excluded so that every training run can use them.
        per_class: Most photographs to hold back from each category; a category with fewer
            than four times that many eligible photographs gives a quarter of what it has.
        seed: Seed of the random choice.

    Returns:
        Boolean mask, true for held-back photographs.
    """
    rng = np.random.default_rng(seed)
    held = np.zeros(len(labels), dtype=bool)
    for c in np.unique(labels):
        members = np.flatnonzero((labels == c) & eligible)
        count = min(per_class, len(members) // 4)
        held[rng.choice(members, count, replace=False)] = True
    return held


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
    images, supplied = data["images"], data["labels"].astype(np.int64)
    new = tuple(c for c in range(10) if c not in OLD)

    torch.manual_seed(recipe.seed)
    given = trusted_labels(model, base, images, supplied, OLD, new, recipe)
    print(f"labels trusted: {int((given >= 0).sum())}", flush=True)
    labels = pseudo_labels(model, base, images, given, OLD, new, recipe)
    print("photographs labelled", flush=True)
    held = held_back_mask(labels, given < 0, recipe.holdback, recipe.seed)

    grown = grow(model, base, images[~held], labels[~held], OLD, new, recipe)
    model.save_weights(grown, context.out)
    print("uncalibrated weights written", flush=True)

    leaks = []
    for stand_in_old in STAND_INS:
        leaks.append(
            stand_in_leak(model, images, labels, given, held, stand_in_old, recipe)
        )
        print(f"stand-in {stand_in_old}: leak rate {leaks[-1]:.3f}", flush=True)
    with torch.no_grad():
        logits = model.forward(grown, model.preprocess(images[held]))
    offset = matching_offset(logits, OLD, new, float(np.median(leaks)))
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
