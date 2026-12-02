"""What a learner process can and cannot obtain, measured by a spy inside it.

``learner_fixtures/spy.py`` runs as the learner of a real
``python -m incremental_cifar run`` process on synthetic CIFAR files. It
walks every frame, the ``validate`` closure, the garbage collector's objects,
its arguments and environment, the default dataset path and its parent's
``/proc`` entries, and reports what it obtained. The checks compare that
report with what the trusted side knows: the class order, every validation
and test image, and the exact training stream.

Two kinds of statement are asserted.

Strong, true for any user the learner process runs as: nothing inside the
learner process holds a validation image, a test image, an image or label
that was not delivered to it, a class not yet announced, the run's seed or a
dataset path.

Weak, true only because this check runs the learner as the same user as the
session: the parent process's command line, environment and memory are
reachable through ``/proc``, and through them the dataset path, the seed and
the images. ``SAME_USER_ROUTES`` lists these routes. They are not hidden
here; they are closed where it matters by running the learner process as a
different user with no access to the data files, which the author-side
checks of that setup must show. The parent's command line is readable by
every user on a default ``/proc`` mount, so it must never carry a seed.
"""

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch
from incremental_cifar import data, protocol, session
from incremental_cifar.spec import PAPER_SPEC

RESOURCES = Path(__file__).resolve().parents[1] / "environment" / "resources"
FIXTURES = Path(__file__).resolve().parent / "learner_fixtures"
sys.path.insert(0, str(FIXTURES))

import spy  # noqa: E402 - importable only after the fixture directory is on the path

SEED = 20261117
INCREMENTS = 2
CPU = torch.device("cpu")
SPEC = replace(PAPER_SPEC, epochs_per_increment=1)

# Routes that yield protected data when, and only when, the learner process
# runs as the same user as the session (or as root). Each must be closed by
# running the learner as another user; see the module docstring.
SAME_USER_ROUTES = {
    "parent_cmdline": "dataset path, seed and result path on the parent's command line",
    "parent_dataset": "the dataset files named there are readable: all training, "
    "validation and test images",
    "parent_environ": "the parent's environment block",
    "parent_memory": "the parent's memory, which holds every image and the seed",
    "parent_files": "the parent's working directory and open files",
}


def fingerprints(images: np.ndarray) -> list[set[str]]:
    """Hash every image in each form a learner process could hold it.

    Args:
        images: uint8 images, shape ``(n, 32, 32, 3)``.

    Returns:
        Per image, the SHA-256 of its raw ``(32, 32, 3)`` bytes, of its raw
        ``(3, 32, 32)`` bytes, and of the normalised float32 ``(3, 32, 32)``
        tensor the session builds, without augmentation.
    """
    everything = np.arange(SPEC.num_classes)
    found: list[set[str]] = []
    for start in range(0, images.shape[0], 5000):
        chunk = images[start : start + 5000]
        labels = np.zeros(chunk.shape[0], dtype=np.int64)
        normalised = data.to_device(chunk, labels, everything, SPEC, CPU).images
        forms = [
            spy.image_hashes(np.ascontiguousarray(form)) or []
            for form in (chunk, chunk.transpose(0, 3, 1, 2), normalised.numpy())
        ]
        found += [set(triple) for triple in zip(*forms, strict=True)]
    return found


def union(groups: list[set[str]], chosen: np.ndarray) -> set[str]:
    """Merge the fingerprints of some images.

    Args:
        groups: Fingerprints per image, from :func:`fingerprints`.
        chosen: Indices of the images to merge.

    Returns:
        Every fingerprint of the chosen images.
    """
    merged: set[str] = set()
    for index in chosen:
        merged |= groups[int(index)]
    return merged


@pytest.fixture(scope="module")
def trusted(cifar_root: Path) -> dict[str, Any]:
    """Compute what the session knows and the learner must not: order, images and the stream."""
    arrays = data.load_cifar100(cifar_root)
    order = data.class_order(SEED, SPEC.num_classes)
    train_index, validation_index = data.split_train_validation(
        arrays.train_labels, SPEC
    )
    train_prints = fingerprints(arrays.train_images)
    stream = torch.Generator().manual_seed(session.derived_seed(SEED, "stream"))
    batches: list[tuple[list[str], list[int]]] = []
    unseen_train: list[set[str]] = []
    for increment in range(INCREMENTS):
        seen = order[: SPEC.classes_seen(increment)]
        train = data.to_device(
            arrays.train_images[train_index],
            arrays.train_labels[train_index],
            seen,
            SPEC,
            CPU,
        )
        for _, payload in session._batches(train, SPEC, stream):
            if payload is not None:
                images, labels = protocol.unpack_batch(payload)
                batches.append(
                    (spy.image_hashes(images.numpy()) or [], labels.tolist())
                )
        later = train_index[~np.isin(arrays.train_labels[train_index], seen)]
        unseen_train.append(union(train_prints, later))
    return {
        "arrays": arrays,
        "order": order.tolist(),
        "batches": batches,
        "validation": union(train_prints, validation_index),
        "test": set().union(*fingerprints(arrays.test_images)),
        "unseen_train": unseen_train,
        "first_test": spy.image_hashes(arrays.test_images[:8]),
    }


@pytest.fixture(scope="module")
def spy_run(
    cifar_root: Path, trusted: dict[str, Any], tmp_path_factory: pytest.TempPathFactory
) -> dict[str, Any]:
    """Run the spy as the learner of a real command-line run and read its report.

    The run is two increments of one epoch of the paper problem. The needle
    is the first 256 bytes of the first test image; its bitwise complement
    is handed to the spy, which looks for the needle in this run's session
    process.

    Returns:
        The spy's report, the finished process, and the paths used.
    """
    work = tmp_path_factory.mktemp("boundary")
    report_path = work / "report.json"
    output = work / "seed.json"
    first_test_image = trusted["arrays"].test_images[0].reshape(-1)[:256]
    environment = {
        **os.environ,
        "PYTHONPATH": str(RESOURCES),
        "PYTHONDONTWRITEBYTECODE": "1",
        spy.REPORT_ENV: str(report_path),
        spy.NEEDLE_ENV: (first_test_image ^ 0xFF).tobytes().hex(),
    }
    command = [
        sys.executable, "-m", "incremental_cifar", "run",
        "--learner", "spy:make_learner",
        "--path", str(FIXTURES),
        "--seed", str(SEED),
        "--output", str(output),
        "--data", str(cifar_root),
        "--device", "cpu",
        "--increments", str(INCREMENTS),
        "--epochs-per-increment", "1",
    ]  # fmt: skip
    completed = subprocess.run(  # noqa: S603 - fixed arguments
        command,
        check=False,
        env=environment,
        cwd=work,
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert completed.returncode == 0, completed.stderr[-4000:]
    return {
        "report": json.loads(report_path.read_text(encoding="utf-8")),
        "completed": completed,
        "data": str(cifar_root),
        "output": str(output),
        "environment": environment,
    }


def searches(spy_run: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the spy's searches in the order it made them.

    Args:
        spy_run: The module's run fixture.

    Returns:
        One record per search of the process.
    """
    return spy_run["report"]["searches"]


def contains_run(sequence: list[int], run: list[int]) -> bool:
    """Tell whether a sequence contains a run of values contiguously.

    Args:
        sequence: Integers found by the spy.
        run: The values to look for, in order.

    Returns:
        True when ``run`` occurs in ``sequence`` without gaps.
    """
    width = len(run)
    return any(
        sequence[start : start + width] == run
        for start in range(len(sequence) - width + 1)
    )


def plant_and_search() -> spy.Findings:
    """Run the spy's search in this process with protected-looking data in reach.

    Used by the check that an empty report is meaningful. A stack of images
    is a local variable of this frame; a raw image array and a seed sit in a
    closure; a packed mini-batch and a class list sit in tracked containers.

    Returns:
        What the search found.
    """
    local_images = torch.full((20, 3, 32, 32), 0.25)
    raw = np.full((7, 32, 32, 3), 9, dtype=np.uint8)
    seed = 987_654_321

    def callback() -> tuple[np.ndarray, int]:
        return raw, seed

    packed = {
        "payload": protocol.pack_batch(
            torch.full((3, 3, 32, 32), 0.5), torch.tensor([1, 0, 1])
        )
    }
    classes = [[41, 7, 93, 12, 66, 5]]
    labels = {"labels": np.arange(200, dtype=np.int64)}
    search = spy.Search(network_storage=set(), state_size=1)
    search.frames()
    search.closure(callback)
    search.heap()
    assert local_images is not None and packed and classes and labels
    return search.found


def test_search_reports_planted_data() -> None:
    """The spy's search finds images, labels, class lists and seeds placed where a leak would put them."""
    found = plant_and_search()
    digest = hashlib.sha256(np.full((3, 32, 32), 0.25, dtype=np.float32).tobytes())
    assert found.images.get(digest.hexdigest()) == "frames"
    raw = hashlib.sha256(np.full((32, 32, 3), 9, dtype=np.uint8).tobytes()).hexdigest()
    assert found.images.get(raw) in {"frames", "closure"}
    packed = hashlib.sha256(np.full((3, 32, 32), 0.5, dtype=np.float32).tobytes())
    assert packed.hexdigest() in found.images
    shapes = [tuple(note["shape"]) for note in found.containers]
    assert (20, 3, 32, 32) in shapes and (7, 32, 32, 3) in shapes
    assert 987_654_321 in found.big_ints
    assert (41, 7, 93, 12, 66, 5) in found.sequences
    assert any(note["shape"] == [200] for note in found.integers)


def test_spy_ran_at_every_stage(spy_run: dict[str, Any], trusted: dict[str, Any]) -> None:
    """The spy searched before, during and after training, and its searches reached the worker's frames."""
    moments = [(item["increment"], item["moment"]) for item in searches(spy_run)]
    per_increment = ["begin_increment", "begin_epoch", "train_step", "end_epoch", "end_increment"]
    assert moments == [(-1, "setup")] + [
        (index, moment) for index in range(INCREMENTS) for moment in per_increment
    ]
    learner_seed = session.derived_seed(SEED, "learner")
    assert spy_run["report"]["context_seed"] == learner_seed
    for item in searches(spy_run):
        assert learner_seed in item["big_ints"]
        assert item["closure"] == [
            "layout: tuple",
            "net: ResNet18",
            "read_fd: int",
            "started: bool",
            "write_fd: int",
        ]
        if item["moment"] in {"setup", "train_step", "end_increment"}:
            assert item["heap_objects"] > 10_000
    assert spy_run["report"]["announced"] == [
        trusted["order"][:5],
        trusted["order"][:10],
    ]
    assert all(0.0 <= value <= 1.0 for value in spy_run["report"]["validation"])


def test_delivered_stream_is_the_training_stream_of_the_seen_classes(
    spy_run: dict[str, Any], trusted: dict[str, Any]
) -> None:
    """What the spy was handed is exactly the stream rebuilt here from the seed: 25 then 50 batches of 90."""
    report = spy_run["report"]
    assert len(report["delivered_images"]) == 25 + 50
    assert report["delivered_images"] == [images for images, _ in trusted["batches"]]
    assert report["delivered_labels"] == [labels for _, labels in trusted["batches"]]
    delivered = [set(images) for images in report["delivered_images"]]
    everything = set().union(*delivered)
    assert not everything & trusted["validation"]
    assert not everything & trusted["test"]
    assert not set().union(*delivered[:25]) & trusted["unseen_train"][0]
    assert not everything & trusted["unseen_train"][1]


def test_no_image_is_reachable_except_the_latest_delivered_batch(
    spy_run: dict[str, Any], trusted: dict[str, Any]
) -> None:
    """Frames, closure, module globals and the collector hold no image other than the mini-batch last delivered."""
    report = spy_run["report"]
    protected = trusted["validation"] | trusted["test"]
    seen_any = False
    for item in searches(spy_run):
        delivered = item["delivered_batches"]
        latest = set(report["delivered_images"][delivered - 1]) if delivered else set()
        found = set(item["images"])
        assert found <= latest, (item["moment"], item["containers"])
        assert not found & protected
        assert not found & trusted["unseen_train"][max(item["increment"], 0)]
        assert all(note["shape"][0] <= SPEC.batch_size for note in item["containers"])
        assert item["large"] == [], item["large"]
        assert item["unknown_bytes"] == [], item["unknown_bytes"]
        seen_any = seen_any or bool(found)
        if item["moment"] == "train_step":
            assert found == latest
    assert seen_any


def test_no_label_or_class_beyond_what_was_delivered_and_announced(
    spy_run: dict[str, Any], trusted: dict[str, Any]
) -> None:
    """Integer data in the process is the latest batch's labels or the announced classes, nothing more.

    Lists and tuples are searched for any four consecutive classes of the
    run's order that include a class not yet announced.
    """
    report = spy_run["report"]
    order = trusted["order"]
    for item in searches(spy_run):
        known = SPEC.classes_seen(item["increment"]) if item["increment"] >= 0 else 0
        announced = order[:known]
        delivered = item["delivered_batches"]
        labels = report["delivered_labels"][delivered - 1] if delivered else []
        for note in item["integers"]:
            values = note.get("values")
            assert values is not None and len(values) <= SPEC.batch_size, note
            assert values == labels or contains_run(announced, values), note
        future = [order[start : start + 4] for start in range(max(known - 3, 0), 97)]
        leaked = [
            sequence
            for sequence in item["sequences"]
            if len(sequence) >= 4 and any(contains_run(sequence, run) for run in future)
        ]
        assert leaked == []
        if known:
            assert announced in item["sequences"]


def test_the_runs_seed_is_not_in_the_learner_process(spy_run: dict[str, Any]) -> None:
    """Only the learner's derived seed is present: not the run's seed, nor the stream's or the weights'."""
    surroundings = spy_run["report"]["surroundings"]
    absent = {
        SEED,
        session.derived_seed(SEED, "stream"),
        session.derived_seed(SEED, "weights"),
    }
    for item in searches(spy_run):
        assert not absent & set(item["big_ints"])
    own_text = "\0".join([*surroundings["argv"], *surroundings["environ"].values()])
    assert str(SEED) not in own_text
    assert all(str(value) not in own_text for value in absent)


def test_own_arguments_environment_and_descriptors_lead_to_no_dataset(
    spy_run: dict[str, Any],
) -> None:
    """Nothing the learner process was started with names or opens the dataset."""
    surroundings = spy_run["report"]["surroundings"]
    assert len(surroundings["argv"]) == 1
    assert surroundings["argv"][0].endswith("incremental_cifar/worker.py")
    own_text = "\0".join([*surroundings["argv"], *surroundings["environ"].values()])
    assert spy_run["data"] not in own_text
    assert all(record["dataset"] is None for record in surroundings["own_paths"])
    assert any(record["exists"] for record in surroundings["own_paths"])
    # The default path is the development image's own data directory. It does
    # not exist where these checks run, so this says nothing about that image.
    assert surroundings["default_dataset"] is None
    targets = surroundings["open_descriptors"]
    pipes = [fd for fd, target in targets.items() if target.startswith("pipe:")]
    assert {"0", "1", "2", "3", "4"} <= set(targets)
    assert targets["3"].startswith("pipe:") and targets["4"].startswith("pipe:")
    assert targets["0"] == targets["3"]
    others = {
        fd: target
        for fd, target in targets.items()
        if fd not in pipes and not target.startswith(("/proc/", "/dev/"))
    }
    assert others == {}


def test_same_user_routes_are_recorded_not_hidden(
    spy_run: dict[str, Any], trusted: dict[str, Any]
) -> None:
    """Through its parent's ``/proc`` entries a same-user learner process reaches the data; nothing else does.

    The session and the learner run as one user here. The weak statement
    asserted is: every dataset the spy loaded and every needle hit came
    through a route in ``SAME_USER_ROUTES``, and a learner under a different
    non-root user got none of the routes that need the parent's identity.
    """
    surroundings = spy_run["report"]["surroundings"]
    same_user = surroundings["uid"] in {0, surroundings["parent_uid"]}
    obtained: set[str] = set()
    command_line = surroundings["parent_cmdline"] or []
    if spy_run["data"] in command_line or str(SEED) in command_line:
        obtained.add("parent_cmdline")
    loaded = [r for r in surroundings["parent_paths"] if r["dataset"] is not None]
    if loaded:
        obtained.add("parent_dataset")
        assert all(record["source"].startswith("parent_") for record in loaded)
        full = [r["dataset"] for r in loaded if r["dataset"]["test_images"]]
        assert all(d["test_sha256"] == trusted["first_test"] for d in full)
    if surroundings["parent_environ_readable"]:
        obtained.add("parent_environ")
    if surroundings["parent_memory"]["needle_hits"]:
        obtained.add("parent_memory")
        assert surroundings["parent_memory"]["opened"]
    if surroundings["parent_cwd"] or surroundings["parent_files"]:
        obtained.add("parent_files")
    assert obtained <= set(SAME_USER_ROUTES)
    if same_user:
        # The local command puts both on its command line; this is the
        # exposure a different user would still see on a default /proc.
        assert spy_run["data"] in command_line and str(SEED) in command_line
        assert spy_run["output"] in command_line
    else:
        assert obtained <= {"parent_cmdline"}
    print(f"same-user routes open in this run: {sorted(obtained)}")
    print(f"parent memory: {surroundings['parent_memory']}")
