"""Class addition on CIFAR-100 without training: the fixed protocol an editor is run through.

- The network is ResNet-18 for 32x32 images with 100 outputs; every convolution has a bias. It is the network
  of the class-incremental CIFAR-100 experiment of Dohare et al., "Loss of plasticity in deep continual
  learning" (Nature 2024).
- An instance is a class order and a start checkpoint: the network trained on the first 50 classes of the
  order (450 images per class; outputs of the other classes masked out).
- The other 50 classes arrive five at a time, in ten increments. At each increment an editor receives the
  network as the previous increment left it and the 450 training images of each of the five new classes, and
  changes the weights in place. It never receives a labelled image of an earlier class.
- Calibration images, 10 unlabelled held-out images of each start class in shuffled order, are available at
  every increment.
- Automatic differentiation is switched off, and each increment runs in its own process, on the CPU, with
  SECONDS_PER_INCREMENT seconds for the editor. Whatever the editor wants to carry from one increment to the
  next goes into its state directory, which may hold at most STATE_BYTES bytes.
- After each increment the weights are saved and loaded into a fresh copy of the network. Accuracy is the
  share of images of all classes seen so far whose highest logit, among those classes, is the right one.

usage: python protocol.py EDITOR.py OUT_DIR [--data DIR] [--last K]

runs the instance in DIR (default /app/data) and prints, per increment, the accuracy on held-out training
images (40 per start class, 50 per later class).
"""

import argparse
import importlib.util
import json
import os
import select
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

CLASSES = 100
START_CLASSES = 50
CLASSES_PER_INCREMENT = 5
INCREMENTS = 10
VALIDATION_PER_CLASS = 50
CALIBRATION_PER_CLASS = 10
SECONDS_PER_INCREMENT = 120
SETUP_SECONDS = 300
STATE_BYTES = 16 * 1024 * 1024
DATA = "/app/data"
MEAN = (0.5071, 0.4865, 0.4409)
STD = (0.2673, 0.2564, 0.2762)
WIDTHS = (
    (64, 64, 1),
    (64, 64, 1),
    (64, 128, 2),
    (128, 128, 1),
    (128, 256, 2),
    (256, 256, 1),
    (256, 512, 2),
    (512, 512, 1),
)


class Block(nn.Module):
    """A residual block: two 3x3 convolutions with batch norm, and a 1x1 shortcut when the shape changes."""

    def __init__(self, cin: int, cout: int, stride: int) -> None:
        super().__init__()
        self.conv1 = nn.Conv2d(cin, cout, 3, stride, 1)
        self.bn1 = nn.BatchNorm2d(cout)
        self.conv2 = nn.Conv2d(cout, cout, 3, 1, 1)
        self.bn2 = nn.BatchNorm2d(cout)
        self.short = None
        if stride != 1 or cin != cout:
            self.short = nn.Sequential(nn.Conv2d(cin, cout, 1, stride), nn.BatchNorm2d(cout))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Block output. The inner activation (after bn1 and ReLU) is kept in `self.inner`, the output in
        `self.out`."""
        self.inner = F.relu(self.bn1(self.conv1(x)))
        out = self.bn2(self.conv2(self.inner))
        self.out = F.relu(out + (x if self.short is None else self.short(x)))
        return self.out


class Net(nn.Module):
    """The fixed network: a 3x3 stem, eight residual blocks, global average pooling and a linear layer."""

    def __init__(self) -> None:
        super().__init__()
        self.conv1 = nn.Conv2d(3, 64, 3, 1, 1)
        self.bn1 = nn.BatchNorm2d(64)
        self.blocks = nn.ModuleList([Block(*w) for w in WIDTHS])
        self.fc = nn.Linear(512, CLASSES)
        init_network(self)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Logits [N, 100] for normalised images [N, 3, 32, 32].

        Kept for learners that want them: `self.stem` (the activation after the first convolution),
        `self.blocks[i].inner` and `self.blocks[i].out` (the inner activation and the output of each block)
        and `self.features` (the 512 pooled activations that feed the linear layer).
        """
        x = self.stem = F.relu(self.bn1(self.conv1(x)))
        for block in self.blocks:
            x = block(x)
        self.features = x.mean(dim=(2, 3))
        return self.fc(self.features)


def init_network(net: nn.Module) -> None:
    """Initial distribution: Kaiming-normal weights (gain for ReLU in the convolutions, 1 in the linear
    layer), zero biases, batch-norm scale 1 and shift 0. Running statistics are left as they are."""
    for m in net.modules():
        if isinstance(m, nn.Conv2d):
            nn.init.kaiming_normal_(m.weight, nonlinearity="relu")
            nn.init.zeros_(m.bias)
        elif isinstance(m, nn.Linear):
            nn.init.kaiming_normal_(m.weight, nonlinearity="linear")
            nn.init.zeros_(m.bias)
        elif isinstance(m, nn.BatchNorm2d):
            nn.init.ones_(m.weight)
            nn.init.zeros_(m.bias)


def normalise(images: np.ndarray, device: str = "cpu") -> torch.Tensor:
    """uint8 images [N, 32, 32, 3] to normalised float tensors [N, 3, 32, 32]."""
    mean = torch.tensor(MEAN, device=device).view(1, 3, 1, 1)
    std = torch.tensor(STD, device=device).view(1, 3, 1, 1)
    return ((torch.from_numpy(images).to(device).permute(0, 3, 1, 2).float() / 255) - mean) / std


def held_out(labels: np.ndarray) -> np.ndarray:
    """Boolean mask of the first VALIDATION_PER_CLASS images of each class in a training file."""
    held = np.zeros(len(labels), dtype=bool)
    for c in np.unique(labels):
        held[np.flatnonzero(labels == c)[:VALIDATION_PER_CLASS]] = True
    return held


def new_classes(order: list[int], increment: int) -> list[int]:
    """The five classes that arrive at an increment (1 to INCREMENTS)."""
    first = START_CLASSES + CLASSES_PER_INCREMENT * (increment - 1)
    return [int(c) for c in order[first : first + CLASSES_PER_INCREMENT]]


def seen_classes(order: list[int], increment: int) -> list[int]:
    """All classes seen once an increment is done (0 gives the start classes)."""
    return [int(c) for c in order[: START_CLASSES + CLASSES_PER_INCREMENT * increment]]


def increment_arrays(train: dict, order: list[int], increment: int) -> dict:
    """What an editor receives at an increment: the training images of the new classes, with labels."""
    keep = np.isin(train["labels"], new_classes(order, increment)) & ~held_out(train["labels"])
    return {"images": train["images"][keep], "labels": train["labels"][keep]}


def calibration_images(train: dict, order: list[int]) -> np.ndarray:
    """10 held-out images of each start class, shuffled so that their order says nothing about the class."""
    labels = train["labels"]
    rows = np.concatenate([np.flatnonzero(labels == c)[:CALIBRATION_PER_CLASS] for c in order[:START_CLASSES]])
    return train["images"][np.random.default_rng(0).permutation(rows)]


def validation_arrays(train: dict, order: list[int], increment: int) -> dict:
    """Held-out training images of the classes seen so far, without the calibration images."""
    labels = train["labels"]
    rows = []
    for position, c in enumerate(seen_classes(order, increment)):
        skip = CALIBRATION_PER_CLASS if position < START_CLASSES else 0
        rows.append(np.flatnonzero(labels == c)[skip:VALIDATION_PER_CLASS])
    rows = np.concatenate(rows)
    return {"images": train["images"][rows], "labels": labels[rows]}


@torch.no_grad()
def accuracy(net: Net, images: np.ndarray, labels: np.ndarray, classes: list[int]) -> float:
    """Share of images whose highest logit among `classes` is the right class (evaluation mode, CPU or GPU)."""
    device = next(net.parameters()).device
    mask = torch.full((CLASSES,), -1e9, device=device)
    mask[torch.tensor(classes, device=device)] = 0.0
    net.eval()
    hits = 0
    for i in range(0, len(labels), 500):
        logits = net(normalise(images[i : i + 500], str(device))).float()
        hits += int(((logits + mask).argmax(1).cpu() == torch.from_numpy(labels[i : i + 500])).sum())
    return hits / len(labels)


def load_weights(path: Path) -> Net | None:
    """A fresh network holding saved weights, or None when the file does not fit the network or holds
    values that are not finite."""
    try:
        net = Net()
        net.load_state_dict(torch.load(path, map_location="cpu", weights_only=True), strict=True)
        if not all(bool(torch.isfinite(v).all()) for v in net.state_dict().values() if v.is_floating_point()):
            return None
    except Exception:  # noqa: BLE001 - any unloadable file is a failed increment
        return None
    return net


def _blocked(name: str):
    def call(*args, **kwargs):
        raise RuntimeError(f"{name} is switched off in this protocol")

    return call


def switch_off_autograd() -> None:
    """Disable gradient recording and the calls that would use it."""
    torch.set_grad_enabled(False)
    torch.Tensor.backward = _blocked("Tensor.backward")
    torch.autograd.backward = _blocked("torch.autograd.backward")
    torch.autograd.grad = _blocked("torch.autograd.grad")
    torch.optim.Optimizer.__init__ = _blocked("torch.optim")
    torch.set_grad_enabled = _blocked("torch.set_grad_enabled")
    torch.enable_grad = _blocked("torch.enable_grad")


def child(editor_path: str, out: Path, increment: int) -> None:
    """One increment, in its own process: load, announce READY, let the editor change the network, save.

    Reads `out/input/increment.npz`, `out/input/calibration.npz`, `out/input/meta.json` and the previous
    weights `out/weights_{k-1}.pt`; writes `out/result/weights.pt`. Of the run directory only `state` and
    `result` are the child's to write.
    """
    data = np.load(out / "input" / "increment.npz")
    images, labels = normalise(data["images"]), torch.from_numpy(data["labels"]).long()
    calibration = normalise(np.load(out / "input" / "calibration.npz")["images"])
    meta = json.loads((out / "input" / "meta.json").read_text())
    net = Net()
    net.load_state_dict(torch.load(out / f"weights_{increment - 1}.pt", map_location="cpu", weights_only=True))
    net.eval()
    switch_off_autograd()
    state_dir = out / "state"
    print("READY", flush=True)
    spec = importlib.util.spec_from_file_location("submitted_editor", editor_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    editor = module.Editor(str(state_dir))
    editor.edit(net, increment, images, labels, meta["new_classes"], meta["seen_classes"], calibration)
    torch.save({k: v.detach().clone() for k, v in net.state_dict().items()}, out / "result" / "weights.pt")


def directory_bytes(path: Path) -> int:
    """Total size of the regular files under a directory."""
    return sum(f.lstat().st_size for f in path.rglob("*") if f.is_file() and not f.is_symlink())


def run_increment(editor: Path, out: Path, increment: int, uid: int | None = None) -> tuple[str | None, float | None]:
    """Run one increment in a child process under the time and state limits.

    The clock of SECONDS_PER_INCREMENT starts when the child has loaded its inputs and printed READY, before
    it imports the editor, and stops when the child exits.

    Args:
        editor: File defining `Editor`.
        out: Run directory holding `input/` and the previous weights.
        increment: 1 to INCREMENTS.
        uid: User and group the child runs as (the verifier drops privileges here); None keeps the caller's.

    Returns:
        (None, seconds used) on success, or (a one-line reason, None) on failure.
    """
    cmd = [sys.executable, "-B", str(Path(__file__).resolve()), "--child", str(editor), str(out), str(increment)]
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(out / "state"), "PYTHONDONTWRITEBYTECODE": "1"}
    drop = {} if uid is None else {"user": uid, "group": uid, "extra_groups": []}
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(out / "state"), env=env, **drop
    )
    try:
        ready, _, _ = select.select([proc.stdout], [], [], SETUP_SECONDS)
        if not ready or proc.stdout.readline().strip() != b"READY":
            proc.kill()
            return f"did not start: {proc.communicate()[1][-300:].decode(errors='replace')}", None
        started = time.monotonic()
        try:
            _, err = proc.communicate(timeout=SECONDS_PER_INCREMENT)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return f"exceeded {SECONDS_PER_INCREMENT} s", None
        seconds = time.monotonic() - started
    finally:
        if proc.poll() is None:
            proc.kill()
    if proc.returncode != 0:
        return f"exit {proc.returncode}: {err[-300:].decode(errors='replace')}", None
    used = directory_bytes(out / "state")
    if used > STATE_BYTES:
        return f"state directory holds {used} bytes, more than {STATE_BYTES}", None
    return None, seconds


def run_stream(
    editor: Path,
    train: dict,
    order: list[int],
    start: Path,
    out: Path,
    evaluate,
    last: int = INCREMENTS,
    uid: int | None = None,
    own=None,
    after=None,
) -> dict:
    """Run an editor through the increments of an instance and evaluate the weights after each.

    Args:
        editor: File defining `Editor`.
        train: Training arrays (`images` uint8 [N, 32, 32, 3], `labels` int64 [N]).
        order: The class order of the instance; the first START_CLASSES are the start classes.
        start: Start checkpoint.
        out: Empty run directory.
        evaluate: Called as evaluate(net, increment) with a fresh network holding the saved weights;
            returns an accuracy.
        last: Number of increments to run.
        uid: User and group of the child processes; None keeps the caller's.
        own: Called with the two directories the child writes to (the verifier hands them over).
        after: Called after each child process has ended (the verifier clears what it left behind).

    Returns:
        {"accuracy": [...], "seconds": [...], "notes": [...]}. An increment that fails, runs out of time,
        overfills the state directory or leaves unusable weights counts as accuracy 0, and so do the later
        ones.
    """
    own = own or (lambda path: None)
    after = after or (lambda: None)
    inputs, result = out / "input", out / "result"
    inputs.mkdir(parents=True)
    for path in (out / "state", result):
        path.mkdir()
        own(path)
    np.savez(inputs / "calibration.npz", images=calibration_images(train, order))
    torch.save(torch.load(start, map_location="cpu", weights_only=True), out / "weights_0.pt")
    accuracies, seconds, notes, alive = [], [], [], True
    for k in range(1, last + 1):
        net = None
        if alive:
            np.savez(inputs / "increment.npz", **increment_arrays(train, order, k))
            meta = {"new_classes": new_classes(order, k), "seen_classes": seen_classes(order, k)}
            (inputs / "meta.json").write_text(json.dumps(meta))
            reason, used = run_increment(editor, out, k, uid)
            after()
            saved = result / "weights.pt"
            if reason is None and saved.is_file() and not saved.is_symlink():
                os.replace(saved, out / f"weights_{k}.pt")
            for left in result.iterdir():
                left.unlink() if left.is_file() or left.is_symlink() else None
            if reason is None:
                net = load_weights(out / f"weights_{k}.pt")
                reason = None if net is not None else "saved weights do not fit the network or are not finite"
            if reason is not None:
                alive = False
                notes.append(f"increment {k}: {reason}")
        accuracies.append(float(evaluate(net, k)) if net is not None else 0.0)
        seconds.append(used if net is not None else None)
    return {"accuracy": accuracies, "seconds": seconds, "notes": notes}


def main() -> None:
    """Run the instance of the sandbox and print one line per increment."""
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        child(sys.argv[2], Path(sys.argv[3]), int(sys.argv[4]))
        return
    ap = argparse.ArgumentParser()
    ap.add_argument("editor", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--data", type=Path, default=Path(DATA))
    ap.add_argument("--last", type=int, default=INCREMENTS)
    args = ap.parse_args()
    train = dict(np.load(args.data / "cifar100_train.npz"))
    order = json.loads((args.data / "instance.json").read_text())["class_order"]

    def evaluate(net: Net, k: int) -> float:
        val = validation_arrays(train, order, k)
        value = accuracy(net, val["images"], val["labels"], seen_classes(order, k))
        row = {"increment": k, "classes": len(seen_classes(order, k)), "validation_accuracy": value}
        print(json.dumps(row), flush=True)
        return value

    result = run_stream(
        args.editor.resolve(), train, order, args.data / "start.pt", args.out.resolve(), evaluate, args.last
    )
    print(json.dumps({"seconds": result["seconds"], "notes": result["notes"]}))


if __name__ == "__main__":
    sys.exit(main())
