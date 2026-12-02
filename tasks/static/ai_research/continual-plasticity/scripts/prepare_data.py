"""Download CIFAR-100 and stage it for the agent image and the grader image.

Run once on the author's machine before ``make_reference_runs.py`` and
``package.py``. The 10,000 test images are divided into a public half, which
ships in the agent image, and a private half, which exists only in the grader
image. Which image lands in which half is decided by a secret that is never
committed: pass it with ``--split-secret`` or the ``CIFAR100_SPLIT_SECRET``
environment variable, and reuse the same secret whenever the data is
regenerated, because every reference run is measured on one of the halves.

Outputs, all Git-ignored::

    environment/data/cifar-100-python/{train,test,meta}   test = public half
    environment/data/SOURCE.json                           provenance, not shipped
    tests/private/data/cifar-100-python/{train,test}       test = private half
    tests/private/data/split_manifest.json                 hashes and secret fingerprint
"""

import argparse
import hashlib
import json
import os
import pickle
import shutil
import sys
import tarfile
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from task_paths import DATASET_DIRECTORY, TASK_ROOT, TaskPaths, task_paths

ARCHIVE_URL = "https://www.cs.toronto.edu/~kriz/cifar-100-python.tar.gz"
# Published beside the download link on https://www.cs.toronto.edu/~kriz/cifar.html.
ARCHIVE_MD5 = "eb9058c3a382ffc7106e4002c42a8d85"
# SHA-256 of the archive with that MD5, computed from a download on 2026-12-02.
ARCHIVE_SHA256 = "85cd44d02ba6437773c5bbd22e183051d648de2e7d6b014e1ef29b855ba677a7"
ARCHIVE_NAME = "cifar-100-python.tar.gz"
MEMBERS = ("train", "test", "meta")
SECRET_VARIABLE = "CIFAR100_SPLIT_SECRET"
MINIMUM_SECRET_LENGTH = 16
TEST_PER_CLASS = 50


@dataclass(frozen=True)
class SplitFiles:
    """Serialised dataset files ready to be written.

    Attributes:
        train: The archive's ``train`` member, unchanged.
        meta: The archive's ``meta`` member, unchanged.
        public_test: Pickled test record holding only the public half.
        private_test: Pickled test record holding only the private half.
    """

    train: bytes
    meta: bytes
    public_test: bytes
    private_test: bytes


def split_seed(secret: str) -> int:
    """Turn the split secret into a seed for the split's random generator.

    Called by :func:`split_test_indices`. Performs no I/O.

    Args:
        secret: The author's secret text.

    Returns:
        A non-negative 128-bit integer that depends on every character of
        the secret.
    """
    digest = hashlib.sha256(f"cifar100-test-split:{secret}".encode()).digest()
    return int.from_bytes(digest[:16], "big")


def secret_fingerprint(secret: str) -> str:
    """Return a short tag that identifies a secret without revealing the split.

    Stored in the private split manifest so that a later regeneration with a
    different secret is refused. It is derived with a different prefix from
    :func:`split_seed`, so the tag is not the seed.

    Args:
        secret: The author's secret text.

    Returns:
        Sixteen hexadecimal characters.
    """
    return hashlib.sha256(f"cifar100-split-fingerprint:{secret}".encode()).hexdigest()[
        :16
    ]


def split_test_indices(
    labels: np.ndarray, per_class: int, secret: str
) -> tuple[np.ndarray, np.ndarray]:
    """Divide test images into a public and a private half, balanced by class.

    Called by :func:`build_split_files` with the fine labels of the original
    test set, and by the packaging checks. Performs no I/O. Classes are
    handled in ascending label order with one generator, so the result
    depends only on the labels, ``per_class`` and the secret.

    Args:
        labels: Class id of every test image, in dataset order.
        per_class: Images of each class placed in each half. Every class must
            have exactly ``2 * per_class`` images.
        secret: Text that selects the split; see the module docstring.

    Returns:
        ``(public, private)``: two sorted, disjoint int64 index arrays into
        ``labels`` whose union is every index.

    Raises:
        ValueError: ``per_class`` is not positive or a class does not have
            exactly ``2 * per_class`` images.
    """
    if per_class < 1:
        raise ValueError("per_class must be at least 1")
    labels = np.asarray(labels, dtype=np.int64)
    rng = np.random.default_rng(split_seed(secret))
    public_parts: list[np.ndarray] = []
    private_parts: list[np.ndarray] = []
    for class_id in np.unique(labels):
        indices = np.flatnonzero(labels == class_id)
        if indices.size != 2 * per_class:
            raise ValueError(
                f"class {int(class_id)} has {indices.size} test images; "
                f"{2 * per_class} required"
            )
        shuffled = rng.permutation(indices)
        private_parts.append(shuffled[:per_class])
        public_parts.append(shuffled[per_class:])
    return (
        np.sort(np.concatenate(public_parts)).astype(np.int64),
        np.sort(np.concatenate(private_parts)).astype(np.int64),
    )


def check_split(
    labels: np.ndarray, public: np.ndarray, private: np.ndarray, per_class: int
) -> None:
    """Confirm that two index sets are a class-balanced partition of a test set.

    Called by :func:`build_split_files` before anything is written, and by
    the packaging checks. Performs no I/O.

    Args:
        labels: Class id of every test image, in dataset order.
        public: Indices of the public half.
        private: Indices of the private half.
        per_class: Required number of images of each class in each half.

    Raises:
        ValueError: The halves overlap, miss an image, repeat an index, or
            do not hold ``per_class`` images of every class.
    """
    labels = np.asarray(labels, dtype=np.int64)
    if np.intersect1d(public, private).size:
        raise ValueError("the public and private halves share images")
    for name, half in (("public", public), ("private", private)):
        if np.unique(half).size != half.size:
            raise ValueError(f"the {name} half repeats an image")
        counts = np.bincount(labels[half], minlength=int(labels.max()) + 1)
        if not np.all(counts == per_class):
            raise ValueError(
                f"the {name} half is not balanced at {per_class} per class"
            )
    if not np.array_equal(
        np.sort(np.concatenate([public, private])), np.arange(labels.size)
    ):
        raise ValueError("the halves do not cover the test set")


def subset_record(record: Mapping[bytes, object], indices: np.ndarray) -> dict:
    """Keep the chosen images of one CIFAR-100 split record.

    Called by :func:`build_split_files` once per half. Performs no I/O and
    leaves ``record`` unchanged.

    Args:
        record: A split as unpickled with ``encoding="bytes"``: per-image
            entries (``b"data"``, ``b"fine_labels"``, ``b"coarse_labels"``,
            ``b"filenames"``) and the scalar ``b"batch_label"``.
        indices: Positions of the images to keep, in output order.

    Returns:
        A new record with the same keys. Arrays and lists that have one entry
        per image are reduced to ``indices``; other values are carried over.

    Raises:
        ValueError: The record has no ``b"data"`` array.
    """
    if b"data" not in record:
        raise ValueError("the record has no image data")
    count = len(record[b"data"])  # type: ignore[arg-type]
    subset: dict[bytes, object] = {}
    for key, value in record.items():
        if isinstance(value, np.ndarray) and value.shape[0] == count:
            subset[key] = value[indices].copy()
        elif isinstance(value, list) and len(value) == count:
            subset[key] = [value[int(index)] for index in indices]
        else:
            subset[key] = value
    return subset


def build_split_files(
    members: Mapping[str, bytes], per_class: int, secret: str
) -> SplitFiles:
    """Produce the bytes of every staged dataset file from the archive members.

    Called by :func:`main` between reading the archive and writing the
    layout. Unpickles the members, so the caller must have checked the
    archive's checksum first. Performs no file I/O.

    Args:
        members: The archive's ``train``, ``test`` and ``meta`` files by name.
        per_class: Test images of each class in each half.
        secret: The split secret.

    Returns:
        The unchanged ``train`` and ``meta`` bytes and the two re-pickled
        test halves, each readable by ``incremental_cifar.data.load_cifar100``.

    Raises:
        ValueError: A member is missing, the test set cannot be split evenly,
            or the training set lacks images for a class of the test set.
    """
    missing = [name for name in MEMBERS if name not in members]
    if missing:
        raise ValueError(f"the archive lacks {', '.join(missing)}")
    test = pickle.loads(members["test"], encoding="bytes")
    labels = np.asarray(test[b"fine_labels"], dtype=np.int64)
    public, private = split_test_indices(labels, per_class, secret)
    check_split(labels, public, private, per_class)
    train = pickle.loads(members["train"], encoding="bytes")
    train_labels = np.asarray(train[b"fine_labels"], dtype=np.int64)
    if not np.array_equal(np.unique(train_labels), np.unique(labels)):
        raise ValueError("the training and test sets have different classes")
    return SplitFiles(
        train=members["train"],
        meta=members["meta"],
        public_test=pickle.dumps(subset_record(test, public), protocol=4),
        private_test=pickle.dumps(subset_record(test, private), protocol=4),
    )


def file_digest(path: Path, algorithm: str) -> str:
    """Hash a file without holding it in memory.

    Args:
        path: An existing file.
        algorithm: A ``hashlib`` algorithm name such as ``"md5"`` or ``"sha256"``.

    Returns:
        The hexadecimal digest.

    Raises:
        OSError: The file cannot be read.
    """
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, algorithm).hexdigest()


def fetch(url: str, destination: Path, md5: str) -> Path:
    """Download the archive unless a copy with the right checksum is cached.

    Called by :func:`main` when no ``--archive`` is given. Writes to a
    ``.part`` file first, so an interrupted download never looks complete.

    Args:
        url: Where to download from.
        destination: Cache path for the archive; its directory is created.
        md5: Expected hexadecimal MD5 of the archive.

    Returns:
        ``destination``, holding a file whose MD5 is ``md5``.

    Raises:
        ValueError: The downloaded file has a different checksum; the
            partial file is removed.
        OSError: The download or a write failed.
    """
    if destination.is_file() and file_digest(destination, "md5") == md5:
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")
    with (
        urllib.request.urlopen(url, timeout=120) as response,
        partial.open("wb") as handle,
    ):
        shutil.copyfileobj(response, handle, length=1 << 20)
    found = file_digest(partial, "md5")
    if found != md5:
        partial.unlink()
        raise ValueError(f"{url}: MD5 {found} does not match the published {md5}")
    partial.replace(destination)
    return destination


def read_members(archive: Path) -> dict[str, bytes]:
    """Read the three dataset files out of the CIFAR-100 archive.

    Called by :func:`main` after the checksum is confirmed. Nothing is
    extracted to disk, and members other than the three files are ignored.

    Args:
        archive: The ``cifar-100-python.tar.gz`` file.

    Returns:
        The contents of ``train``, ``test`` and ``meta`` by name; a name is
        absent when the archive has no such regular file.

    Raises:
        OSError: The archive cannot be read.
        tarfile.TarError: The file is not a tar archive.
    """
    wanted = {f"{DATASET_DIRECTORY}/{name}": name for name in MEMBERS}
    members: dict[str, bytes] = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            if member.name in wanted and member.isfile():
                handle = tar.extractfile(member)
                if handle is not None:
                    members[wanted[member.name]] = handle.read()
    return members


def write_layout(
    paths: TaskPaths, files: SplitFiles, provenance: Mapping[str, object], secret: str
) -> dict[str, str]:
    """Write the public and private dataset directories and their manifests.

    Called last by :func:`main`. Replaces both dataset directories.

    Args:
        paths: Locations inside the task directory.
        files: The bytes of every file to write.
        provenance: Source URL and archive digests, copied into both manifests.
        secret: The split secret; only its fingerprint is written, and only
            to the private manifest.

    Returns:
        SHA-256 of every written dataset file, keyed by its path relative to
        the task directory.

    Raises:
        OSError: A file cannot be written; earlier files stay in place.
    """
    layout = {
        paths.public_data / "train": files.train,
        paths.public_data / "test": files.public_test,
        paths.public_data / "meta": files.meta,
        paths.private_data / "train": files.train,
        paths.private_data / "test": files.private_test,
    }
    for directory in (paths.public_data, paths.private_data):
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True)
    hashes: dict[str, str] = {}
    for path, content in layout.items():
        path.write_bytes(content)
        path.chmod(0o644)
        hashes[path.relative_to(paths.root).as_posix()] = hashlib.sha256(
            content
        ).hexdigest()
    public_hashes = {
        name: value for name, value in hashes.items() if name.startswith("environment/")
    }
    (paths.public_data.parent / "SOURCE.json").write_text(
        json.dumps({**provenance, "files": public_hashes}, indent=2) + "\n",
        encoding="utf-8",
    )
    (paths.private_data.parent / "split_manifest.json").write_text(
        json.dumps(
            {
                **provenance,
                "secret_fingerprint": secret_fingerprint(secret),
                "files": hashes,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return hashes


def existing_fingerprint(paths: TaskPaths) -> str | None:
    """Read the secret fingerprint recorded by an earlier preparation.

    Args:
        paths: Locations inside the task directory.

    Returns:
        The recorded fingerprint, or ``None`` when no readable manifest exists.
    """
    manifest = paths.private_data.parent / "split_manifest.json"
    try:
        return json.loads(manifest.read_text(encoding="utf-8")).get(
            "secret_fingerprint"
        )
    except (OSError, ValueError, AttributeError):
        return None


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser.

    Returns:
        A parser for the options described in the module docstring.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--task-root", type=Path, default=TASK_ROOT)
    parser.add_argument(
        "--archive",
        type=Path,
        default=None,
        help="an already downloaded cifar-100-python.tar.gz; skips the download",
    )
    parser.add_argument(
        "--archive-md5",
        default=ARCHIVE_MD5,
        help="expected MD5 of the archive; change only for a synthetic archive",
    )
    parser.add_argument(
        "--split-secret",
        default=None,
        help=f"secret selecting the split; default: ${SECRET_VARIABLE}",
    )
    parser.add_argument("--test-per-class", type=int, default=TEST_PER_CLASS)
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace data prepared with a different secret; reference runs "
        "measured on the old halves must then be regenerated",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Download, check, split and stage CIFAR-100.

    Args:
        argv: Arguments without the program name; ``None`` uses ``sys.argv``.

    Returns:
        Zero after the layout is written; two when the secret is missing,
        too short, or differs from the one used before.

    Raises:
        ValueError: The archive's checksum or contents are wrong.
        OSError: A download, read or write failed.
    """
    args = build_parser().parse_args(argv)
    secret = args.split_secret or os.environ.get(SECRET_VARIABLE, "")
    if len(secret) < MINIMUM_SECRET_LENGTH:
        print(
            f"Set {SECRET_VARIABLE} or pass --split-secret with at least "
            f"{MINIMUM_SECRET_LENGTH} characters. Keep it out of Git and reuse it "
            "whenever the data is regenerated.",
            file=sys.stderr,
        )
        return 2
    paths = task_paths(args.task_root.resolve())
    recorded = existing_fingerprint(paths)
    if recorded not in (None, secret_fingerprint(secret)) and not args.force:
        print(
            "The data in tests/private was prepared with a different secret. "
            "Use the original secret, or pass --force and regenerate every "
            "reference run.",
            file=sys.stderr,
        )
        return 2
    if args.archive is None:
        archive = fetch(
            ARCHIVE_URL, paths.experiment / "source" / ARCHIVE_NAME, args.archive_md5
        )
    else:
        archive = args.archive
        found = file_digest(archive, "md5")
        if found != args.archive_md5:
            raise ValueError(
                f"{archive}: MD5 {found} does not match the expected {args.archive_md5}"
            )
    provenance = {
        "url": ARCHIVE_URL,
        "archive_md5": file_digest(archive, "md5"),
        "archive_sha256": file_digest(archive, "sha256"),
        "test_per_class": args.test_per_class,
    }
    if (
        provenance["archive_md5"] == ARCHIVE_MD5
        and provenance["archive_sha256"] != ARCHIVE_SHA256
    ):
        raise ValueError(
            f"{archive}: SHA-256 does not match the pinned {ARCHIVE_SHA256}"
        )
    files = build_split_files(read_members(archive), args.test_per_class, secret)
    hashes = write_layout(paths, files, provenance, secret)
    print(json.dumps({**provenance, "files": hashes}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
