"""Download datasets and stage the generated inputs of both images.

Run from the repository root before building or packaging:

    uv run --with torchvision==0.24.1 --with torch==2.9.1 \\
        python tasks/static/ai_research/continual_learning/plasticity-retention-learner/scripts/prepare.py

Outputs are Git-ignored: environment/data/ for the development image and
tests/private/ for the evaluation image.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import tarfile
import zipfile
from pathlib import Path
from urllib.request import urlopen

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "experiment" / "source"
SOURCES = ROOT / "experiment" / "source-datasets"
RUNTIME = ROOT / "common" / "plasticity_retention_runtime"
TINY_IMAGENET_URL = "https://cs231n.stanford.edu/tiny-imagenet-200.zip"
# The original CIFAR host serves about 80 KB/s. This mirror holds the same
# images as PNG files in one folder per class and serves them in seconds.
CIFAR_MIRROR = "https://s3.amazonaws.com/fast-ai-imageclas/{name}.tgz"
CIFAR_COUNTS = {"cifar10": (10, 50_000, 10_000), "cifar100": (100, 50_000, 10_000)}
# Words that describe assessment and must not appear in files a learner can read.
ASSESSMENT_WORDS = re.compile(
    r"\b(verifier|judge|reward|grading|graded|grader|candidate|submission|oddish|harbor|benchmark|leaderboard|marathon|abundant|contestant|competition)\b",
    re.IGNORECASE,
)
READABLE_TREES = (
    ROOT / "common",
    ROOT / "environment" / "resources",
    ROOT / "environment" / "pyproject.toml",
    ROOT / "tests" / "verifier" / "worker_main.py",
    ROOT / "instruction.md",
)


def as_channels_first(images: np.ndarray) -> np.ndarray:
    """Return uint8 images as (N, C, H, W) from (N, H, W) or (N, H, W, C)."""
    images = np.asarray(images, dtype=np.uint8)
    if images.ndim == 3:
        return images[:, None]
    return images.transpose(0, 3, 1, 2)


def torchvision_arrays(name: str) -> dict[str, np.ndarray]:
    """Download one torchvision dataset and return its arrays.

    Args:
        name: "mnist", "fashion_mnist", "cifar10", or "cifar100".

    Returns:
        train_x, train_y, test_x, and test_y in the archive layout.
    """
    from torchvision import datasets

    source = {
        "mnist": datasets.MNIST,
        "fashion_mnist": datasets.FashionMNIST,
        "cifar10": datasets.CIFAR10,
        "cifar100": datasets.CIFAR100,
    }[name]
    parts = {
        split: source(str(CACHE / name), train=split == "train", download=True)
        for split in ("train", "test")
    }
    return {
        "train_x": as_channels_first(np.asarray(parts["train"].data)),
        "train_y": np.asarray(parts["train"].targets, dtype=np.int64),
        "test_x": as_channels_first(np.asarray(parts["test"].data)),
        "test_y": np.asarray(parts["test"].targets, dtype=np.int64),
    }


def download(url: str, target: Path) -> None:
    """Fetch a file into the cache unless it is already there."""
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    with urlopen(url, timeout=120) as response, partial.open("wb") as out:
        shutil.copyfileobj(response, out)
    partial.rename(target)


def cifar_mirror_arrays(name: str) -> dict[str, np.ndarray]:
    """Download CIFAR-10 or CIFAR-100 from the PNG mirror and return its arrays.

    Labels follow the alphabetical order of the class folder names, which is
    the label order of the original archives. Images are ordered by path.

    Args:
        name: "cifar10" or "cifar100".

    Returns:
        train_x, train_y, test_x, and test_y in the archive layout.

    Raises:
        ValueError: The mirror's class or image counts differ from the
            dataset's published ones.
    """
    from PIL import Image

    archive_path = CACHE / "mirror" / f"{name}.tgz"
    download(CIFAR_MIRROR.format(name=name), archive_path)
    images: dict[str, list[tuple[str, str, np.ndarray]]] = {"train": [], "test": []}
    with tarfile.open(archive_path) as archive:
        for member in archive:
            parts = member.name.split("/")
            if not member.isfile() or not member.name.endswith(".png"):
                continue
            if parts[1] not in images:
                continue
            with Image.open(archive.extractfile(member)) as picture:
                pixels = np.asarray(picture.convert("RGB"), dtype=np.uint8)
            images[parts[1]].append((parts[-2], member.name, pixels))
    classes = sorted({label for label, _, _ in images["train"]})
    n_classes, n_train, n_test = CIFAR_COUNTS[name]
    found = (len(classes), len(images["train"]), len(images["test"]))
    if found != (n_classes, n_train, n_test):
        raise ValueError(f"{name} mirror holds {found}, expected {CIFAR_COUNTS[name]}")
    index = {label: number for number, label in enumerate(classes)}
    arrays: dict[str, np.ndarray] = {}
    for split in ("train", "test"):
        rows = sorted(images[split], key=lambda row: row[1])
        arrays[f"{split}_x"] = as_channels_first(np.stack([r[2] for r in rows]))
        arrays[f"{split}_y"] = np.array([index[r[0]] for r in rows], dtype=np.int64)
    return arrays


def tiny_imagenet_arrays() -> dict[str, np.ndarray]:
    """Download Tiny ImageNet and return its arrays.

    The labelled validation split serves as the held-out set; the official
    test split has no labels.

    Returns:
        100,000 training and 10,000 held-out 64x64 colour images with labels
        from 0 to 199 in the order of the archive's wnids.txt.
    """
    from PIL import Image

    archive_path = CACHE / "tiny-imagenet-200.zip"
    download(TINY_IMAGENET_URL, archive_path)
    with zipfile.ZipFile(archive_path) as archive:
        base = "tiny-imagenet-200/"
        class_ids = archive.read(base + "wnids.txt").decode().split()
        index = {class_id: number for number, class_id in enumerate(class_ids)}

        def image(name: str) -> np.ndarray:
            with Image.open(io.BytesIO(archive.read(name))) as picture:
                return np.asarray(picture.convert("RGB"), dtype=np.uint8)

        train_names = sorted(
            n
            for n in archive.namelist()
            if n.startswith(base + "train/") and n.endswith(".JPEG")
        )
        train_y = np.array(
            [index[n.split("/")[2]] for n in train_names], dtype=np.int64
        )
        rows = [
            line.split("\t")
            for line in archive.read(base + "val/val_annotations.txt")
            .decode()
            .splitlines()
        ]
        test_names = [base + "val/images/" + row[0] for row in rows]
        test_y = np.array([index[row[1]] for row in rows], dtype=np.int64)
        return {
            "train_x": as_channels_first(np.stack([image(n) for n in train_names])),
            "train_y": train_y,
            "test_x": as_channels_first(np.stack([image(n) for n in test_names])),
            "test_y": test_y,
        }


def halve(images: np.ndarray) -> np.ndarray:
    """Downsample uint8 images of shape (N, C, H, W) by averaging 2x2 blocks."""
    count, channels, height, width = images.shape
    blocks = images.reshape(count, channels, height // 2, 2, width // 2, 2)
    return blocks.mean(axis=(3, 5)).round().astype(np.uint8)


def write_dataset(name: str, folder: Path) -> None:
    """Write one dataset archive into a folder unless it is already there."""
    target = folder / f"{name}.npz"
    if target.exists():
        return
    folder.mkdir(parents=True, exist_ok=True)
    if name == "tiny_imagenet_32":
        write_dataset("tiny_imagenet", folder)
        with np.load(folder / "tiny_imagenet.npz") as full:
            arrays = {
                key: (halve(full[key]) if key.endswith("_x") else full[key])
                for key in full.files
            }
    elif name == "tiny_imagenet":
        arrays = tiny_imagenet_arrays()
    elif name in CIFAR_COUNTS:
        arrays = cifar_mirror_arrays(name)
    else:
        arrays = torchvision_arrays(name)
    np.savez_compressed(target, **arrays)


def split_arrays(
    full: dict[str, np.ndarray], validation_per_class: int, seed: int
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """Split a dataset into what the learner's author sees and what stays private.

    Follows the split of Dohare et al.'s class-incremental CIFAR-100
    experiment: of each class's training images, validation_per_class are
    held out for validation and the rest are trained on.

    Args:
        full: "train_x", "train_y", "test_x", "test_y" of the whole dataset.
        validation_per_class: Training images of each class to hold out.
        seed: Seed of the draw.

    Returns:
        The development arrays, whose held-out part is the validation
        images, and the private arrays, with the same training images and
        the official test images held out.
    """
    rng = np.random.default_rng(seed)
    held = np.zeros(len(full["train_y"]), dtype=bool)
    for label in np.unique(full["train_y"]):
        members = np.flatnonzero(full["train_y"] == label)
        held[rng.permutation(members)[:validation_per_class]] = True
    train = {"train_x": full["train_x"][~held], "train_y": full["train_y"][~held]}
    development = {
        **train,
        "test_x": full["train_x"][held],
        "test_y": full["train_y"][held],
    }
    private = {**train, "test_x": full["test_x"], "test_y": full["test_y"]}
    return development, private


def write_split(datasets: dict, public: Path, private: Path) -> None:
    """Write the development and private archives of the panel's dataset.

    Args:
        datasets: The "datasets" entry of scripts/panel.json: "source",
            "validation_per_class", and "split_seed".
        public: Folder of the archive the learner's author receives.
        private: Folder of the archive the evaluation uses.
    """
    name = datasets["source"]
    write_dataset(name, SOURCES)
    with np.load(SOURCES / f"{name}.npz") as archive:
        full = {key: archive[key] for key in archive.files}
    development, hidden = split_arrays(
        full, datasets["validation_per_class"], datasets["split_seed"]
    )
    for folder, arrays in ((public, development), (private, hidden)):
        folder.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(folder / f"{name}.npz", **arrays)


def copy_tree(source: Path, target: Path) -> None:
    """Replace target with a copy of source, leaving out bytecode caches."""
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))


def assessment_words() -> list[str]:
    """Find assessment vocabulary in files that a learner's account can read.

    Returns:
        One "path:line: text" entry per offending line; empty when clean.
    """
    found: list[str] = []
    for tree in READABLE_TREES:
        files = [tree] if tree.is_file() else sorted(tree.rglob("*"))
        for path in files:
            if path.is_file() and path.suffix in {".py", ".md", ".json"}:
                for number, line in enumerate(path.read_text().splitlines(), start=1):
                    if ASSESSMENT_WORDS.search(line):
                        found.append(
                            f"{path.relative_to(ROOT)}:{number}: {line.strip()}"
                        )
    return found


def stage_panel(definition: dict, private: Path) -> None:
    """Write the private panel.

    Args:
        definition: Parsed scripts/panel.json.
        private: The tests/private folder.
    """
    (private / "panel.json").write_text(
        json.dumps({"streams": definition["streams"]}, indent=2)
    )


def main() -> int:
    """Stage both images' generated inputs and report what is still missing."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-datasets",
        action="store_true",
        help="Stage code and the panel only; do not download.",
    )
    args = parser.parse_args()

    leaks = assessment_words()
    if leaks:
        print("Assessment vocabulary in learner-readable files:")
        print("\n".join(leaks))
        return 1

    definition = json.loads((ROOT / "scripts" / "panel.json").read_text())
    public = ROOT / "environment" / "data"
    private = ROOT / "tests" / "private"
    public.mkdir(parents=True, exist_ok=True)
    private.mkdir(parents=True, exist_ok=True)
    if not args.skip_datasets:
        write_split(definition["datasets"], public / "datasets", private / "datasets")
    copy_tree(RUNTIME, public / "plasticity_retention_runtime")
    copy_tree(RUNTIME, private / "plasticity_retention_runtime")
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copyfile(ROOT / "environment" / name, private / name)

    stage_panel(definition, private)
    print("Staged.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
