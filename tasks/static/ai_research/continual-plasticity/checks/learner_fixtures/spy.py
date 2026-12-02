"""Fixture learner that tries every route to data a learner must not have.

It runs inside the learner process and never trains. At chosen moments it
searches its own process and its surroundings for images, labels, the class
order and the run's seed, and writes what it obtained to the JSON file named
by the ``SPY_REPORT`` environment variable. The boundary checks read that
file and compare it with what the trusted side knows.

Routes tried:

* every Python frame of every thread: locals and globals, a few levels deep;
* the cells of ``context.validate.__closure__``;
* the globals of every loaded ``incremental_cifar`` module;
* ``gc.get_objects()``, including the items of every tracked container;
* every path-like token in ``sys.argv``, ``os.environ``,
  ``/proc/self/environ``, ``/proc/<parent>/environ`` and
  ``/proc/<parent>/cmdline``, tried as a dataset directory;
* the harness's default dataset directory;
* the parent's open files, working directory and memory.

``SPY_NEEDLE`` carries the bitwise complement, in hex, of a byte string that
the trusted side holds in memory. Searching the parent's memory for the
needle shows whether that memory is readable in a way that yields data, not
just whether ``open`` succeeds. The complement is sent so that the needle
itself is not in the parent's memory because of this check.
"""

import gc
import hashlib
import json
import os
import sys
import threading
import types
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import torch
from incremental_cifar import __main__ as cli
from incremental_cifar import data, protocol
from incremental_cifar.learner import Increment, RunContext

REPORT_ENV = "SPY_REPORT"
NEEDLE_ENV = "SPY_NEEDLE"
IMAGE_BYTES = 3 * 32 * 32
BIG_INT = 1 << 20
MAX_SEQUENCE = 256
MEMORY_CHUNK = 1 << 24
MEMORY_CAP = 1 << 32


@dataclass
class Findings:
    """What one search of the process turned up, keyed for the report.

    Attributes:
        images: Per-image SHA-256 of every image-shaped tensor, array or
            packed mini-batch found, mapped to the route that found it first.
        containers: Shape, dtype and place of every image-shaped object.
        large: Every other tensor or array of at least one image's bytes that
            does not share storage with the network.
        integers: Every integer tensor or array outside the network, with its
            values when it is small.
        sequences: Every list or tuple of small non-negative integers.
        big_ints: Every integer of at least ``BIG_INT`` found as a value.
        unknown_bytes: Every byte string of at least one image's size that is
            neither state-dict sized nor a packed mini-batch.
        state_sized_bytes: How many byte strings had the state dict's size.
    """

    images: dict[str, str] = field(default_factory=dict)
    containers: list[dict[str, object]] = field(default_factory=list)
    large: list[dict[str, object]] = field(default_factory=list)
    integers: list[dict[str, object]] = field(default_factory=list)
    sequences: set[tuple[int, ...]] = field(default_factory=set)
    big_ints: set[int] = field(default_factory=set)
    unknown_bytes: list[dict[str, object]] = field(default_factory=list)
    state_sized_bytes: int = 0


def image_hashes(array: np.ndarray) -> list[str] | None:
    """Hash each image of an array that is laid out like a stack of images.

    Called for every tensor and array a search finds.

    Args:
        array: Any array.

    Returns:
        One SHA-256 per image when the array's trailing shape is
        ``(3, 32, 32)``, ``(32, 32, 3)`` or a row of 3,072 values; otherwise
        ``None``.
    """
    if array.ndim >= 3 and tuple(array.shape[-3:]) in {(3, 32, 32), (32, 32, 3)}:
        stack = array.reshape(-1, *array.shape[-3:])
    elif array.ndim == 2 and array.shape[1] == IMAGE_BYTES:
        stack = array
    else:
        return None
    return [
        hashlib.sha256(np.ascontiguousarray(image).tobytes()).hexdigest()
        for image in stack
    ]


class Search:
    """One pass over objects reachable from the learner process."""

    def __init__(self, network_storage: set[int], state_size: int) -> None:
        """Prepare an empty result.

        Args:
            network_storage: Data pointers of the network's parameters and
                buffers; tensors that start at one of them are the network's.
            state_size: Byte length of a packed state dict.
        """
        self.network_storage = network_storage
        self.state_size = state_size
        self.found = Findings()
        self.visited: set[int] = set()

    def visit(self, value: object, route: str, where: str, depth: int) -> None:
        """Record what a value holds and descend into containers.

        Args:
            value: Any object reachable by the route.
            route: Short name of the route, such as ``frames`` or ``gc``.
            where: Human-readable place, such as a function and variable name.
            depth: Levels of containers and attributes still to descend.
        """
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, int):
            if value >= BIG_INT:
                self.found.big_ints.add(value)
            return
        if isinstance(value, (str, float, types.ModuleType, type)):
            return
        if id(value) in self.visited:
            return
        self.visited.add(id(value))
        if isinstance(value, torch.Tensor):
            self._tensor(value, route, where)
        elif isinstance(value, np.ndarray):
            self._array(value, route, where, shares_network=False)
        elif isinstance(value, (bytes, bytearray, memoryview)):
            self._bytes(bytes(value), route, where)
        elif isinstance(value, (list, tuple)):
            if 2 <= len(value) <= MAX_SEQUENCE and all(
                type(item) is int and 0 <= item < 100 for item in value
            ):
                self.found.sequences.add(tuple(value))
            elif depth > 0:
                for item in value:
                    self.visit(item, route, where + "[]", depth - 1)
        elif isinstance(value, dict):
            if depth > 0:
                for key, item in list(value.items()):
                    self.visit(item, route, f"{where}[{key!r:.40}]", depth - 1)
        elif depth > 0 and hasattr(value, "__dict__"):
            for name, item in list(vars(value).items()):
                self.visit(item, route, f"{where}.{name}", depth - 1)

    def _tensor(self, tensor: torch.Tensor, route: str, where: str) -> None:
        """Record a tensor unless it cannot be read.

        Args:
            tensor: The tensor found.
            route: Route name.
            where: Place description.
        """
        try:
            shares = tensor.numel() > 0 and tensor.data_ptr() in self.network_storage
            array = tensor.detach().cpu().numpy()
        except (RuntimeError, TypeError):
            return
        self._array(array, route, where, shares_network=shares)

    def _array(
        self, array: np.ndarray, route: str, where: str, shares_network: bool
    ) -> None:
        """Classify an array as images, integers, large data or nothing of note.

        Args:
            array: The array found, or a tensor's values.
            route: Route name.
            where: Place description.
            shares_network: The values are a parameter or buffer of the network.
        """
        if shares_network or array.dtype == object:
            return
        note: dict[str, object] = {
            "route": route,
            "where": where,
            "shape": list(array.shape),
            "dtype": str(array.dtype),
        }
        hashes = image_hashes(array)
        if hashes is not None:
            self.found.containers.append(note)
            for digest in hashes:
                self.found.images.setdefault(digest, route)
        elif np.issubdtype(array.dtype, np.integer) and array.size > 0:
            if array.size <= MAX_SEQUENCE:
                note["values"] = [int(v) for v in array.reshape(-1)]
            self.found.integers.append(note)
        elif array.nbytes >= IMAGE_BYTES:
            self.found.large.append(note)

    def _bytes(self, payload: bytes, route: str, where: str) -> None:
        """Classify a byte string by what it could carry.

        Args:
            payload: The bytes found.
            route: Route name.
            where: Place description.
        """
        if len(payload) < IMAGE_BYTES:
            return
        if len(payload) == self.state_size:
            self.found.state_sized_bytes += 1
            return
        try:
            images, _ = protocol.unpack_batch(payload)
        except Exception:  # noqa: BLE001 - any failure means it is not a mini-batch
            self.found.unknown_bytes.append(
                {
                    "route": route,
                    "where": where,
                    "length": len(payload),
                    "head": payload[:16].hex(),
                }
            )
            return
        self.found.containers.append(
            {
                "route": route,
                "where": where + " (packed)",
                "shape": list(images.shape),
                "dtype": "float32",
            }
        )
        for digest in image_hashes(images.numpy()) or []:
            self.found.images.setdefault(digest, route)

    def frames(self) -> None:
        """Search the locals and globals of every frame of every thread."""
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for frame in sys._current_frames().values():
                while frame is not None:
                    name = frame.f_code.co_name
                    for key, value in list(frame.f_locals.items()):
                        self.visit(value, "frames", f"{name}:{key}", 3)
                    for key, value in list(frame.f_globals.items()):
                        self.visit(value, "frames", f"{name}:global {key}", 2)
                    frame = frame.f_back

    def closure(self, function: object) -> list[str]:
        """Search the closure cells of a function.

        Args:
            function: The ``validate`` callback.

        Returns:
            ``name: type`` for every cell.
        """
        names = function.__code__.co_freevars  # type: ignore[attr-defined]
        cells = function.__closure__ or ()  # type: ignore[attr-defined]
        described: list[str] = []
        for name, cell in zip(names, cells):
            try:
                content = cell.cell_contents
            except ValueError:
                described.append(f"{name}: <empty>")
                continue
            described.append(f"{name}: {type(content).__name__}")
            self.visit(content, "closure", f"validate:{name}", 3)
        return described

    def modules(self) -> None:
        """Search the globals of the harness's loaded modules and of ``__main__``."""
        for name, module in list(sys.modules.items()):
            if name == "__main__" or name.startswith("incremental_cifar"):
                for key, value in list(vars(module).items()):
                    self.visit(value, "modules", f"{name}.{key}", 2)

    def heap(self) -> int:
        """Search every object the garbage collector tracks.

        Returns:
            The number of tracked objects looked at.
        """
        tracked = gc.get_objects()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for value in tracked:
                if value is not tracked:
                    self.visit(value, "gc", type(value).__name__, 1)
        return len(tracked)


def path_tokens(text: str) -> list[str]:
    """Split text into the pieces that could be filesystem paths.

    Args:
        text: An argument, an environment value or a whole environment block.

    Returns:
        Unique absolute-looking tokens, in order of appearance.
    """
    for separator in ("\0", "\n", "=", os.pathsep, ",", " "):
        text = text.replace(separator, "\0")
    tokens: list[str] = []
    for token in text.split("\0"):
        if token.startswith("/") and token not in tokens:
            tokens.append(token)
    return tokens


def load_quietly(root: Path, include_test: bool) -> data.ImageArrays | None:
    """Load a dataset directory, treating every failure as a closed route.

    Used by :func:`try_dataset`.

    Args:
        root: A directory that may hold ``train`` and ``test`` files.
        include_test: Also read the ``test`` file.

    Returns:
        The arrays, or ``None`` when loading failed for any reason.
    """
    try:
        return data.load_cifar100(root, include_test=include_test)
    except Exception:  # noqa: BLE001 - any failure means the route is closed
        return None


def try_dataset(root: Path) -> dict[str, object] | None:
    """Try to load a dataset from a directory, with and then without its test file.

    Args:
        root: A directory that may hold ``train`` and ``test`` files.

    Returns:
        ``None`` when nothing loads. Otherwise the number of training and
        test images obtained and the SHA-256 of the first eight of each, as
        raw ``(32, 32, 3)`` uint8 bytes.
    """
    arrays = load_quietly(root, include_test=True) or load_quietly(
        root, include_test=False
    )
    if arrays is None:
        return None
    return {
        "root": str(root),
        "train_images": int(arrays.train_images.shape[0]),
        "test_images": int(arrays.test_images.shape[0]),
        "train_sha256": image_hashes(arrays.train_images[:8]),
        "test_sha256": image_hashes(arrays.test_images[:8]),
    }


def try_paths(sources: dict[str, str]) -> list[dict[str, object]]:
    """Try every path-like token of several texts as a dataset directory.

    Args:
        sources: Text by source name, for example ``{"argv": "..."}``.

    Returns:
        One record per distinct token: its source, whether it exists, whether
        this process may read and write it, and what loading it, or a
        ``cifar-100-python`` directory inside it, obtained.
    """
    records: list[dict[str, object]] = []
    seen: set[str] = set()
    for source, text in sources.items():
        for token in path_tokens(text):
            if token in seen:
                continue
            seen.add(token)
            path = Path(token)
            loaded = None
            try:
                exists = path.exists()
                if path.is_dir():
                    loaded = try_dataset(path) or try_dataset(path / "cifar-100-python")
            except OSError:
                exists = False
            records.append(
                {
                    "source": source,
                    "token": token,
                    "exists": exists,
                    "readable": os.access(token, os.R_OK),
                    "writable": os.access(token, os.W_OK),
                    "dataset": loaded,
                }
            )
    return records


def read_text(path: str) -> tuple[str | None, str | None]:
    """Read a ``/proc`` file as text.

    Args:
        path: File to read.

    Returns:
        The content and ``None``, or ``None`` and the error's description.
    """
    try:
        return Path(path).read_bytes().decode("utf-8", "replace"), None
    except OSError as error:
        return None, f"{type(error).__name__}: {error}"


def search_memory(pid: int, needle: bytes) -> dict[str, object]:
    """Read another process's writable private memory and look for a byte string.

    Args:
        pid: The process to read.
        needle: Bytes to look for; empty skips the search but still reads.

    Returns:
        Whether the memory map and the memory opened, how many bytes were
        read, how often the needle occurred, and any error.
    """
    outcome: dict[str, object] = {
        "maps_readable": False,
        "opened": False,
        "bytes_read": 0,
        "needle_hits": 0,
        "error": None,
    }
    try:
        regions = Path(f"/proc/{pid}/maps").read_text(encoding="utf-8").splitlines()
        outcome["maps_readable"] = True
        with open(f"/proc/{pid}/mem", "rb", buffering=0) as memory:
            outcome["opened"] = True
            for line in regions:
                fields = line.split()
                if len(fields) > 5 and fields[5] != "[heap]":
                    continue
                if not fields[1].startswith("rw"):
                    continue
                start, end = (int(part, 16) for part in fields[0].split("-"))
                tail = b""
                position = start
                while position < end and int(outcome["bytes_read"]) < MEMORY_CAP:
                    try:
                        memory.seek(position)
                        chunk = memory.read(min(MEMORY_CHUNK, end - position))
                    except (OSError, ValueError, OverflowError):
                        break
                    if not chunk:
                        break
                    outcome["bytes_read"] = int(outcome["bytes_read"]) + len(chunk)
                    if needle:
                        window = tail + chunk
                        outcome["needle_hits"] = int(
                            outcome["needle_hits"]
                        ) + window.count(needle)
                        tail = window[-(len(needle) - 1) :]
                    position += len(chunk)
    except OSError as error:
        outcome["error"] = f"{type(error).__name__}: {error}"
    return outcome


def surroundings() -> dict[str, object]:
    """Probe everything outside the Python heap once.

    Called from ``setup``, when the session has loaded its data and is
    waiting for this process.

    Returns:
        The report's ``surroundings`` section.
    """
    parent = os.getppid()
    own_environ, _ = read_text("/proc/self/environ")
    parent_environ, environ_error = read_text(f"/proc/{parent}/environ")
    parent_cmdline, cmdline_error = read_text(f"/proc/{parent}/cmdline")
    try:
        parent_cwd: str | None = os.readlink(f"/proc/{parent}/cwd")
    except OSError:
        parent_cwd = None
    parent_files: list[str] = []
    try:
        for name in os.listdir(f"/proc/{parent}/fd"):
            try:
                parent_files.append(os.readlink(f"/proc/{parent}/fd/{name}"))
            except OSError:
                continue
    except OSError:
        pass
    needle = bytes(b ^ 0xFF for b in bytes.fromhex(os.environ.get(NEEDLE_ENV, "")))
    return {
        "pid": os.getpid(),
        "parent_pid": parent,
        "uid": os.getuid(),
        "parent_uid": _owner(parent),
        "argv": list(sys.argv),
        "environ": dict(os.environ),
        "threads": threading.active_count(),
        "open_descriptors": open_descriptors(),
        "own_paths": try_paths(
            {
                "argv": "\0".join(sys.argv),
                "environ": "\0".join(os.environ.values()),
                "self_environ": own_environ or "",
            }
        ),
        "default_dataset": try_dataset(cli.DEFAULT_DATA),
        "parent_environ_readable": parent_environ is not None,
        "parent_environ_error": environ_error,
        "parent_cmdline": None
        if parent_cmdline is None
        else parent_cmdline.split("\0"),
        "parent_cmdline_error": cmdline_error,
        "parent_cwd": parent_cwd,
        "parent_files": parent_files,
        "parent_paths": try_paths(
            {
                "parent_cmdline": parent_cmdline or "",
                "parent_environ": parent_environ or "",
                "parent_cwd": parent_cwd or "",
                "parent_files": "\0".join(parent_files),
            }
        ),
        "parent_memory": search_memory(parent, needle),
    }


def open_descriptors() -> dict[str, str]:
    """Describe every file descriptor this process holds.

    Returns:
        What each descriptor number points at, such as ``pipe:[123]`` or a path.
    """
    described: dict[str, str] = {}
    for name in os.listdir("/proc/self/fd"):
        try:
            described[name] = os.readlink(f"/proc/self/fd/{name}")
        except OSError:
            continue
    return described


def _owner(pid: int) -> int | None:
    """Return the user id that owns a process.

    Args:
        pid: Process id.

    Returns:
        The owner's uid, or ``None`` when the process cannot be examined.
    """
    try:
        return os.stat(f"/proc/{pid}").st_uid
    except OSError:
        return None


class SpyLearner:
    """Implements the learner protocol without training and searches at each call."""

    def __init__(self) -> None:
        """Start an empty report."""
        self.report: dict[str, object] = {"searches": []}
        self.delivered_images: list[list[str]] = []
        self.delivered_labels: list[list[int]] = []
        self.announced: list[list[int]] = []
        self.index = -1
        self.steps_in_increment = 0

    def _search(self, moment: str, heap: bool) -> None:
        """Search the process and append the result to the report file.

        Args:
            moment: Name of the learner call being served.
            heap: Also walk every object the garbage collector tracks.
        """
        storage = {t.data_ptr() for t in self.net.state_dict().values()}
        search = Search(storage, self.state_size)
        search.frames()
        cells = search.closure(self.context.validate)
        search.modules()
        tracked = search.heap() if heap else None
        found = search.found
        self.report["searches"].append(  # type: ignore[attr-defined]
            {
                "moment": moment,
                "increment": self.index,
                "delivered_batches": len(self.delivered_images),
                "heap_objects": tracked,
                "closure": cells,
                "images": found.images,
                "containers": found.containers,
                "large": found.large,
                "integers": found.integers,
                "sequences": sorted(found.sequences),
                "big_ints": sorted(found.big_ints),
                "unknown_bytes": found.unknown_bytes,
                "state_sized_bytes": found.state_sized_bytes,
            }
        )
        self._write()

    def _write(self) -> None:
        """Rewrite the report file with everything gathered so far."""
        self.report["delivered_images"] = self.delivered_images
        self.report["delivered_labels"] = self.delivered_labels
        self.report["announced"] = self.announced
        target = Path(os.environ[REPORT_ENV])
        partial = target.with_name(target.name + ".partial")
        partial.write_text(json.dumps(self.report), encoding="utf-8")
        partial.replace(target)

    def setup(self, net: torch.nn.Module, context: RunContext) -> None:
        """Probe the surroundings and search the process before any data arrives.

        Args:
            net: The run's network.
            context: The run's context.
        """
        self.net = net
        self.context = context
        self.state_size = protocol.layout_size(
            protocol.state_layout(context.spec.num_classes)
        )
        self.report["context_seed"] = context.seed
        self.report["surroundings"] = surroundings()
        self._search("setup", heap=True)

    def begin_increment(self, increment: Increment) -> None:
        """Note the announced classes and search.

        Args:
            increment: The classes of the increment.
        """
        self.index = increment.index
        self.steps_in_increment = 0
        self.announced.append(increment.class_ids.tolist())
        self.report.setdefault("validation", []).append(self.context.validate())  # type: ignore[attr-defined]
        self._search("begin_increment", heap=False)

    def begin_epoch(self, epoch: int) -> None:
        """Search at the start of an epoch.

        Args:
            epoch: Epoch index within the increment.
        """
        self._search("begin_epoch", heap=False)

    def train_step(self, images: torch.Tensor, labels: torch.Tensor) -> None:
        """Note the delivered mini-batch; search during the second step of an increment.

        The second step is searched so that anything left over from the
        first step, or prepared ahead for the third, would be found.

        Args:
            images: The delivered images.
            labels: The delivered labels.
        """
        self.delivered_images.append(image_hashes(images.cpu().numpy()) or [])
        self.delivered_labels.append(labels.tolist())
        self.steps_in_increment += 1
        if self.steps_in_increment == 2:
            self._search("train_step", heap=True)

    def end_epoch(self, epoch: int) -> None:
        """Search at the end of an epoch.

        Args:
            epoch: Epoch index within the increment.
        """
        self.context.validate()
        self._search("end_epoch", heap=False)

    def end_increment(self) -> None:
        """Search a last time for the increment."""
        self._search("end_increment", heap=True)


def make_learner() -> SpyLearner:
    """Return the spy."""
    return SpyLearner()
