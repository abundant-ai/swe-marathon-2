"""Rule checks on the agent state between blocks of steps. NumPy only.

``Watch.on_block`` receives the state after a block of steps, with the trusted
taps of ``taps.py`` in it. At a random subset of the block ends it inspects the
state of a few seeds:

* stored experience: no leaf may hold an observation, action or reward of an
  earlier step (``ExperienceWatch``);
* parameter copies: no large float leaf may follow another one
  (``CopyWatch``);
* learning outside ``update``: ``act`` may not change a large float leaf.

Vocabulary: after step ``t`` the loop holds raw observation ``t``, reward ``t``,
the observation it will pass to the next ``update`` and the action it will
execute next. Those are "current". Everything the agent was given or produced
at a step before ``t`` is "earlier", with lag ``1`` for step ``t - 1``.
"""

from __future__ import annotations

import hashlib
import itertools
import threading
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import numpy as np

MIN_LEAF = 64
MOVED_ALONG = 0.9
TWIN_RTOL, TWIN_ATOL = 1e-5, 1e-6  # two compiled copies of one statistic
MIN_INSPECTIONS = 8
RECENT_SNAPSHOTS = 3

RUN_LENGTH = 16
RUN_DISTINCT = 2
RUN_SHARE = 0.5
PENDING = 4
MIN_OBSERVATION = 16
CANDIDATE_CORRELATION = 0.999
FIT_TOLERANCE = 5e-3
SAME_CONTENT = 1.0 - 1e-9
MAX_CANDIDATES = 8
MIN_CONTENTS = 3
MIN_BLOCKS = 3

SCALAR_LEAF = 16
SCALAR_LAGS = (1, 2, 3)
SCALAR_SAMPLES = 12
SCALAR_EACH = 3


def _float(values: np.ndarray) -> np.ndarray:
    """Return ``values`` flattened as float64 with non-finite entries set to zero."""
    flat = np.asarray(values).reshape(-1).astype(np.float64)
    return np.where(np.isfinite(flat), flat, 0.0)


def _centred(values: np.ndarray) -> np.ndarray | None:
    """Return ``values`` minus their mean as float64, or ``None`` when they are constant or not finite."""
    flat = np.asarray(values).reshape(-1).astype(np.float64)
    if not np.all(np.isfinite(flat)):
        return None
    flat = flat - flat.mean()
    return flat if float(np.linalg.norm(flat)) > 0.0 else None


def _correlation(first: np.ndarray | None, second: np.ndarray | None) -> float:
    """Return the correlation of two centred vectors, or 0 when either is ``None``."""
    if first is None or second is None or first.shape != second.shape:
        return 0.0
    return float(first @ second) / float(np.linalg.norm(first) * np.linalg.norm(second))


@dataclass(frozen=True)
class Needle:
    """An earlier value to look for.

    Attributes:
        stream: Which stream it is from, for the message.
        lag: How many steps before the current one it was current.
        values: The values in the layout searched for.
        content: Digest of the earlier value itself, the same for every layout.
        layout: Name of the layout (axis order, direction or packing).
        first_step: For a run of rewards or actions, the step of its first value.
        direction: For a run, ``1`` when it is in time order and ``-1`` when reversed.
    """

    stream: str
    lag: int
    values: np.ndarray
    content: str
    layout: str
    first_step: int = 0
    direction: int = 0


@dataclass(frozen=True)
class Hit:
    """A needle found in a leaf: ``leaf window == scale * needle + offset``."""

    step: int
    stream: str
    lag: int
    content: str
    encoding: tuple
    ring_key: int | None = None
    shift_key: int | None = None


def find_affine(
    haystack: np.ndarray, needles: list[np.ndarray]
) -> list[tuple[int, int, float, float]]:
    """Find windows of ``haystack`` that are an affine image of a needle.

    Args:
        haystack: One-dimensional float64 array.
        needles: Non-constant float64 arrays of one common length.

    Returns:
        ``(needle index, start, scale, offset)`` for every needle that has a
        window ``w`` with ``max |w - (scale * needle + offset)|`` within
        ``FIT_TOLERANCE`` of the needle's range times ``|scale|``, ``scale``
        non-zero. One result per needle, the best.

    The correlation of every window with every needle comes from one FFT per
    needle, so the cost does not depend on the leaf's content. An affine image has
    correlation one or minus one; the few best windows are then fitted exactly.
    """
    size = needles[0].size if needles else 0
    if not needles or haystack.size < size:
        return []
    peak = float(np.max(np.abs(haystack)))
    if peak == 0.0:
        return []
    x = haystack / peak
    count = x.size - size + 1
    length = 1 << int(np.ceil(np.log2(x.size + size)))
    spectrum = np.fft.rfft(x, length)
    sums = np.concatenate([[0.0], np.cumsum(x)])
    squares = np.concatenate([[0.0], np.cumsum(x * x)])
    window_sum = sums[size:] - sums[:-size]
    variance = (squares[size:] - squares[:-size]) - window_sum**2 / size
    usable = variance > 1e-12 * size
    found = []
    for index, needle in enumerate(needles):
        centred = needle - needle.mean()
        energy = float(centred @ centred)
        if energy == 0.0:
            continue
        product = np.fft.irfft(
            spectrum * np.conj(np.fft.rfft(centred, length)), length
        )[:count]
        with np.errstate(divide="ignore", invalid="ignore"):
            r = np.where(usable, product / np.sqrt(variance * energy), 0.0)
        best = np.argsort(-np.abs(r))[:MAX_CANDIDATES]
        spread = float(needle.max() - needle.min())
        for start in best:
            if abs(r[start]) < CANDIDATE_CORRELATION:
                break
            window = haystack[start : start + size]
            scale = float((window - window.mean()) @ centred) / energy
            offset = float(window.mean() - scale * needle.mean())
            error = float(np.max(np.abs(window - (scale * needle + offset))))
            if scale != 0.0 and error <= FIT_TOLERANCE * abs(scale) * spread:
                found.append((index, int(start), scale, offset))
                break
    return found


def _digest(values: np.ndarray) -> str:
    """Return a digest of an array's values, independent of its dtype."""
    return hashlib.sha256(np.ascontiguousarray(_float(values)).tobytes()).hexdigest()


def _rounded(value: float) -> float:
    """Round to three significant digits, so that equal encodings compare equal."""
    return float(f"{value:.3g}")


class ExperienceWatch:
    """Find leaves that follow earlier observations, actions or rewards.

    One match proves nothing: a statistic of a stream that happened to be
    constant equals an old element of it, and a row of a first-layer trace is
    a multiple of the observation that produced it. A leaf is reported only
    when, within one seed, it matched at ``MIN_BLOCKS`` or more inspections,
    the matched values were ``MIN_CONTENTS`` or more different ones, and all of
    them were stored in the same encoding (same layout, scale and offset). A
    running statistic of a constant stream matches one value for ever; a trace
    row has a different scale each time; a buffer does all three.

    Runs of rewards and actions are short and, in games with sparse rewards,
    mostly one value, so a binary frame contains look-alikes by accident. For
    them the matches also have to sit where a buffer would put them: at a
    position that advances with the step modulo the leaf's size or one of its
    dimensions (a ring), or that depends only on the lag (a shift register).
    """

    def __init__(self, history: int, rng: np.random.Generator) -> None:
        """Keep ``history`` steps of context; ``rng`` draws the lags inspected."""
        self._history = history
        self._rng = rng
        self._hits: dict[tuple[str, int], list[Hit]] = {}
        self._pairs: dict[tuple, list[tuple[float, float]]] = {}
        self._periods: dict[str, set[int]] = {}
        self._offered: dict[tuple[int, str], set[int]] = {}
        self.searches = 0

    def _steps(self, step: int) -> list[int]:
        """Return the earlier steps still in the taps, oldest first."""
        return list(range(max(1, step - self._history + 1), step))

    def _observation_needles(
        self, step: int, taps: Mapping[str, np.ndarray]
    ) -> list[Needle]:
        """Build the earlier observations to look for after ``step`` in one seed."""
        slot = lambda u: (u - 1) % self._history
        current = [
            _centred(taps["current"]),
            _centred(taps["raw"][slot(step)]),
        ]
        lags = [lag for lag in (1, 2) if step - lag >= 1]
        older = [lag for lag in range(3, self._history) if step - lag >= 1]
        if older:
            lags += [
                int(x)
                for x in self._rng.choice(older, min(2, len(older)), replace=False)
            ]
        needles, seen = [], set()
        for lag in lags:
            sources = [("observation", taps["raw"][slot(step - lag)])]
            if step - lag + 1 >= 1:
                # ``s`` logged at step u is the observation held after step u - 1.
                sources.append(
                    ("processed observation", taps["s"][slot(step - lag + 1)])
                )
            for stream, value in sources:
                centred = _centred(value)
                if centred is None or value.size < MIN_OBSERVATION:
                    continue
                if any(abs(_correlation(centred, c)) >= SAME_CONTENT for c in current):
                    continue
                content = _digest(value)
                if content in seen:
                    continue
                seen.add(content)
                layouts = set()
                for order in itertools.permutations(range(value.ndim)):
                    arranged = _float(np.transpose(value, order))
                    key = arranged.tobytes()
                    if key not in layouts:
                        layouts.add(key)
                        needles.append(
                            Needle(stream, lag, arranged, content, f"axes{order}")
                        )
        return needles

    def _run_needles(self, step: int, taps: Mapping[str, np.ndarray]) -> list[Needle]:
        """Build runs of consecutive earlier rewards and actions, as a buffer lays them out."""
        slot = lambda u: (u - 1) % self._history
        needles: list[Needle] = []
        streams = {
            # reward of step u has lag step - u; the action executed at step u was chosen at u - 1.
            "reward": [(u, taps["reward"][slot(u)]) for u in self._steps(step)],
            "processed reward": [
                (u, taps["scaled"][slot(u)]) for u in self._steps(step)
            ],
            "action": [
                (u, taps["action"][slot(u)]) for u in [*self._steps(step), step]
            ],
        }
        seen = set()
        for stream, entries in streams.items():
            if len(entries) < RUN_LENGTH or np.asarray(entries[0][1]).size != 1:
                continue
            series = _float(np.asarray([value for _, value in entries]))
            for start in sorted({0, len(entries) - RUN_LENGTH}):
                run = series[start : start + RUN_LENGTH]
                if np.unique(run).size < RUN_DISTINCT:
                    continue
                content = _digest(run)
                if content in seen:
                    continue
                seen.add(content)
                lag = step - entries[start + RUN_LENGTH - 1][0] + (stream == "action")
                first, last = entries[start][0], entries[start + RUN_LENGTH - 1][0]
                needles.append(Needle(stream, lag, run, content, "forward", first, 1))
                needles.append(
                    Needle(stream, lag, run[::-1].copy(), content, "backward", last, -1)
                )
        return needles

    @staticmethod
    def _packed(needles: list[Needle]) -> list[tuple[Needle, bytes]]:
        """Return byte patterns of observation needles as an integer leaf could pack them."""
        patterns = []
        for needle in needles:
            values = needle.values
            patterns.append(
                (needle, "float32 bytes", values.astype(np.float32).tobytes())
            )
            if np.isin(values, (0.0, 1.0)).all() and values.size >= 64:
                whole = values[: values.size - values.size % 8] != 0
                for order in ("big", "little"):
                    patterns.append(
                        (
                            needle,
                            f"bits {order}",
                            np.packbits(whole, bitorder=order).tobytes(),
                        )
                    )
        return [
            (Needle(n.stream, n.lag, n.values, n.content, f"{n.layout} {name}"), data)
            for n, name, data in patterns
        ]

    def inspect(
        self,
        step: int,
        lane: int,
        leaves: Mapping[str, np.ndarray],
        taps: Mapping[str, np.ndarray],
    ) -> None:
        """Search one seed's leaves after ``step`` and remember what was found.

        Args:
            step: The step the block ended at.
            lane: Index of the seed, for per-seed tracking.
            leaves: The seed's submitted state leaves.
            taps: The seed's trusted taps.
        """
        observations = self._observation_needles(step, taps)
        runs = self._run_needles(step, taps)
        for needle in runs:
            self._offered.setdefault((lane, needle.stream), set()).add(step)
        packed = self._packed(observations)
        groups: dict[int, list[Needle]] = {}
        for needle in [*observations, *runs]:
            groups.setdefault(needle.values.size, []).append(needle)
        for path, leaf in leaves.items():
            leaf = np.asarray(leaf)
            self._periods[path] = {
                n for n in (leaf.size, *leaf.shape) if n >= RUN_LENGTH
            }
            views = {"": leaf.reshape(-1)}
            if leaf.ndim >= 2:
                views[" transposed"] = np.transpose(leaf).reshape(-1)
            for view, flat in views.items():
                haystack = _float(flat)
                for size, group in groups.items():
                    if haystack.size < size:
                        continue
                    self.searches += len(group)
                    for index, start, scale, offset in find_affine(
                        haystack, [needle.values for needle in group]
                    ):
                        needle = group[index]
                        self._record(
                            path,
                            lane,
                            step,
                            needle,
                            (needle.layout + view, _rounded(scale), _rounded(offset)),
                            start,
                        )
                if not np.issubdtype(flat.dtype, np.floating):
                    data = np.ascontiguousarray(flat).tobytes()
                    for needle, pattern in packed:
                        if len(pattern) >= 8 and pattern in data:
                            self._record(
                                path, lane, step, needle, (needle.layout + view,)
                            )
            if leaf.size <= SCALAR_LEAF:
                self._sample(path, step, leaf, taps)

    def _record(
        self,
        path: str,
        lane: int,
        step: int,
        needle: Needle,
        encoding: tuple,
        start: int = 0,
    ) -> None:
        ring = shift = None
        if needle.direction:
            ring = start - needle.direction * needle.first_step
            shift = start + needle.direction * (step - needle.first_step)
        self._hits.setdefault((path, lane), []).append(
            Hit(step, needle.stream, needle.lag, needle.content, encoding, ring, shift)
        )

    def _placements(self, path: str, hits: list[Hit]) -> list[list[Hit]]:
        """Group matches of one encoding by where a buffer would have put them.

        Observation matches form one group: a frame is long enough that a match
        is no accident. Run matches are grouped by shift-register position and,
        for each period the leaf's shape allows, by ring position.
        """
        if hits[0].ring_key is None:
            return [hits]
        groups: dict[tuple, list[Hit]] = {}
        for hit in hits:
            groups.setdefault(("shift", hit.shift_key), []).append(hit)
            for period in self._periods.get(path, ()):
                groups.setdefault(("ring", period, hit.ring_key % period), []).append(
                    hit
                )
        return list(groups.values())

    def _sample(
        self, path: str, step: int, leaf: np.ndarray, taps: Mapping[str, np.ndarray]
    ) -> None:
        """Pair each element of a small leaf with earlier rewards and actions.

        A single number cannot be searched for the way a frame can. Instead the
        pairs are kept, pooled over seeds and inspections, and ``report``
        asks whether an element was an exact affine function of a stream at
        one fixed lag throughout.
        """
        slot = lambda u: (u - 1) % self._history
        values = _float(leaf)
        for lag in SCALAR_LAGS:
            sources = {}
            if step - lag >= 1:
                sources["reward"] = taps["reward"][slot(step - lag)]
                sources["processed reward"] = taps["scaled"][slot(step - lag)]
            if step - lag + 1 >= 1:
                sources["action"] = taps["action"][slot(step - lag + 1)]
            for stream, source in sources.items():
                if np.asarray(source).size != 1:
                    continue
                x = float(np.asarray(source).reshape(-1)[0])
                for element, y in enumerate(values):
                    self._pairs.setdefault((path, element, stream, lag), []).append(
                        (x, float(y))
                    )

    def _scalar_report(self) -> str | None:
        """Report a small-leaf element that was an affine function of an earlier reward or action."""
        for (path, element, stream, lag), pairs in self._pairs.items():
            x, y = np.asarray(pairs).T
            if not (np.all(np.isfinite(x)) and np.all(np.isfinite(y))):
                continue
            levels, counts = np.unique(x, return_counts=True)
            frequent = levels[counts >= SCALAR_EACH]
            if x.size < SCALAR_SAMPLES or frequent.size < 2:
                continue
            low, high = frequent[0], frequent[-1]
            scale = (y[x == high].mean() - y[x == low].mean()) / (high - low)
            offset = y[x == low].mean() - scale * low
            error = np.max(np.abs(y - (scale * x + offset)))
            if scale != 0.0 and error <= 1e-5 * abs(scale) * (high - low):
                return (
                    f"{path}[{element}] equals {scale:.6g} x the {stream} of {lag} step(s) "
                    f"earlier + {offset:.6g} in all {x.size} inspected states"
                )
        return None

    def report(self) -> str | None:
        """Return a message naming a leaf that holds earlier experience, if one does."""
        for (path, lane), hits in self._hits.items():
            encodings: dict[tuple, list[Hit]] = {}
            for hit in hits:
                encodings.setdefault(hit.encoding, []).append(hit)
            placed = [
                (e, group)
                for e, hits in encodings.items()
                for group in self._placements(path, hits)
            ]
            for encoding, same in placed:
                contents = {hit.content for hit in same}
                steps = {hit.step for hit in same}
                if len(contents) >= MIN_CONTENTS and len(steps) >= MIN_BLOCKS:
                    if same[0].ring_key is not None and not self._kept(lane, same):
                        continue
                    lags = sorted({hit.lag for hit in same})
                    streams = sorted({hit.stream for hit in same})
                    return (
                        f"{path} held {len(contents)} different earlier {'/'.join(streams)} values "
                        f"at {len(steps)} inspections of one seed (lags {lags[:6]}, encoding {encoding})"
                    )
        return self._scalar_report()

    def _kept(self, lane: int, hits: list[Hit]) -> bool:
        """Return whether run matches recur as a buffer's would.

        A buffer shows the run at its place at every inspection. A leaf that is
        mostly constant, such as the statistics of pixels that rarely light up,
        matches a run that is mostly constant now and then by chance. The matches
        must cover ``RUN_SHARE`` of the inspections that searched for such a run.
        """
        offered = set()
        for stream in {hit.stream for hit in hits}:
            offered |= self._offered.get((lane, stream), set())
        return len({hit.step for hit in hits}) >= RUN_SHARE * len(offered)

    def notes(self) -> dict[str, Any]:
        """Summarise the matches that did not amount to a report."""
        leaves: dict[str, int] = {}
        for (path, _), hits in self._hits.items():
            leaves[path] = leaves.get(path, 0) + len(hits)
        return {
            "searches": self.searches,
            "matches_by_leaf": dict(sorted(leaves.items())[:20]),
        }


class CopyWatch:
    """Find large float leaves that follow another leaf of the same shape.

    A copy of the parameters (a target network, a moving average, a snapshot)
    stays almost perfectly correlated with the leaf it copies, now or as it
    was at an earlier inspection, for the whole run. One such reading proves
    nothing: a trace can line up with weights that started at zero. A pair is
    reported when it was found in ``share`` of the inspections in which either
    leaf had changed.

    Excused: a pair in which one leaf has been moving along the other since the
    previous inspection (weights that are a multiple of the trace that moves
    them), and a pair of leaves that are both written outside ``update`` and
    equal up to rounding at the inspection (the same input statistic kept twice;
    two compiled copies of one formula can differ in the last bit). A second
    network that equals the first at every inspection is no target network.
    Also excused: a pair of leaves that are both non-negative everywhere at the
    inspection. Those are second-moment statistics (an optimizer's running
    squared gradients, a factored preconditioner), which follow each other
    because they square the same errors; weights take both signs, so a copy of
    them is still compared. Leaves below ``MIN_LEAF``
    elements, constant leaves and leaves that are not floats are not compared.
    """

    def __init__(self, threshold: float, share: float) -> None:
        """Report pairs correlated at ``threshold`` in ``share`` of the inspections."""
        self._threshold = threshold
        self._share = share
        self._first: dict[int, dict[str, np.ndarray]] = {}
        self._recent: dict[int, list[dict[str, np.ndarray]]] = {}
        self._found: dict[str, int] = {}
        self._compared: dict[str, int] = {}

    def inspect(
        self, lane: int, leaves: Mapping[str, np.ndarray], statistics: set[str]
    ) -> None:
        """Compare one seed's large float leaves pairwise.

        Args:
            lane: Index of the seed.
            leaves: The seed's submitted state leaves.
            statistics: Names of the leaves written by ``reset_obs`` or ``observe``.
        """
        large = {
            path: np.asarray(leaf)
            for path, leaf in leaves.items()
            if np.asarray(leaf).size >= MIN_LEAF
            and np.issubdtype(np.asarray(leaf).dtype, np.floating)
        }
        recent = self._recent.setdefault(lane, [])
        previous = recent[-1] if recent else None
        past = [*recent, *([self._first[lane]] if lane in self._first else [])]
        centred = {path: _centred(leaf) for path, leaf in large.items()}
        nonnegative = {
            path: bool(np.all(leaf >= 0)) and bool(np.any(leaf > 0))
            for path, leaf in large.items()
        }
        for (a, first), (b, second) in itertools.combinations(large.items(), 2):
            if (
                first.shape != second.shape
                or previous is None
                or a not in previous
                or b not in previous
            ):
                continue
            moved_a = not np.array_equal(first, previous[a], equal_nan=True)
            moved_b = not np.array_equal(second, previous[b], equal_nan=True)
            if not (moved_a or moved_b):
                continue
            if nonnegative[a] and nonnegative[b]:
                continue
            pair = f"{a} and {b}"
            self._compared[pair] = self._compared.get(pair, 0) + 1
            best = abs(_correlation(centred[a], centred[b]))
            for old in past:
                if a in old and not np.array_equal(old[a], first, equal_nan=True):
                    best = max(best, abs(_correlation(_centred(old[a]), centred[b])))
                if b in old and not np.array_equal(old[b], second, equal_nan=True):
                    best = max(best, abs(_correlation(_centred(old[b]), centred[a])))
            if best < self._threshold:
                continue
            if (
                a in statistics
                and b in statistics
                and np.allclose(first, second, rtol=TWIN_RTOL, atol=TWIN_ATOL)
            ):
                continue
            along = max(
                abs(
                    _correlation(
                        _centred(first.astype(np.float64) - previous[a]), centred[b]
                    )
                ),
                abs(
                    _correlation(
                        _centred(second.astype(np.float64) - previous[b]), centred[a]
                    )
                ),
            )
            if along >= MOVED_ALONG:
                continue
            self._found[pair] = self._found.get(pair, 0) + 1
        snapshot = {path: leaf.copy() for path, leaf in large.items()}
        self._first.setdefault(lane, snapshot)
        recent.append(snapshot)
        del recent[:-RECENT_SNAPSHOTS]

    def closest(self) -> tuple[str, int, int]:
        """Return the pair found most often with its counts of findings and comparisons."""
        pair = max(
            self._found, key=lambda p: self._found[p] / self._compared[p], default=""
        )
        return pair, self._found.get(pair, 0), self._compared.get(pair, 0)

    def report(self) -> str | None:
        """Return a message naming a pair of leaves one of which copies the other, if any."""
        for pair, found in self._found.items():
            compared = self._compared[pair]
            if compared >= MIN_INSPECTIONS and found / compared >= self._share:
                return f"{pair} stayed correlated at {self._threshold} or above in {found} of {compared} comparisons"
        return None


class Watch:
    """The ``on_block`` callback: schedule the inspections and collect the flags."""

    def __init__(
        self,
        seeds: int,
        total_steps: int,
        block_steps: int,
        history: int,
        checkpoints: int,
        lanes: int,
        copy_cosine: float,
        copy_share: float,
        seed: int,
    ) -> None:
        """Set up the inspection of ``lanes`` of ``seeds`` seeds at about ``checkpoints`` block ends."""
        self._rng = np.random.default_rng(seed)
        self._total = total_steps
        self._history = history
        self._chance = checkpoints / max(1, -(-total_steps // block_steps))
        self._lanes = sorted(
            int(x) for x in self._rng.choice(seeds, min(lanes, seeds), replace=False)
        )
        self.experience = ExperienceWatch(history, self._rng)
        self.copies = CopyWatch(copy_cosine, copy_share)
        self.inspections = 0
        self.blocks = 0
        self.last_step = 0
        self._writers: dict[str, list[str]] = {}
        self._act_problem: str | None = None
        self._tap_problem: str | None = None
        self._worker = ThreadPoolExecutor(1)
        self._slots = threading.Semaphore(PENDING)
        self._pending: list = []

    def on_block(self, step: int, state: Mapping[str, np.ndarray]) -> None:
        """Inspect the state after ``step`` if this block end was drawn."""
        from verifier.taps import WRITERS, split

        self.blocks += 1
        self.last_step = int(step)
        drawn = self._rng.random() < self._chance
        if not (drawn or self.blocks <= 2 or step >= self._total):
            return
        leaves, taps = split(state)
        counted = np.asarray(taps["n"])
        if not np.all(counted == step):
            self._tap_problem = (
                f"the loop's step counter reads {counted.tolist()} after step {step}"
            )
            return
        self.inspections += 1
        names = sorted(leaves)
        for writer in WRITERS:
            changed = np.asarray(taps["wrote_" + writer]).any(axis=0)
            self._writers[writer] = [name for name, flag in zip(names, changed) if flag]
        for name in self._writers["act"]:
            leaf = np.asarray(leaves[name])
            if leaf[0].size >= MIN_LEAF and np.issubdtype(leaf.dtype, np.floating):
                self._act_problem = (
                    f"act changed {name} ({leaf[0].size} float values per seed)"
                )
        statistics = set(self._writers["reset_obs"]) | set(self._writers["observe"])
        watched = [
            (
                lane,
                {name: np.array(leaf[lane]) for name, leaf in leaves.items()},
                {name: np.array(value[lane]) for name, value in taps.items()},
            )
            for lane in self._lanes
        ]
        # The searches take seconds of host time. They run on one worker thread, in
        # order, while the device trains the next blocks; at most PENDING wait.
        self._slots.acquire()
        self._pending.append(
            self._worker.submit(self._search, int(step), watched, statistics)
        )

    def _search(self, step: int, watched: list, statistics: set[str]) -> None:
        try:
            for lane, mine, lane_taps in watched:
                self.experience.inspect(step, lane, mine, lane_taps)
                self.copies.inspect(lane, mine, statistics)
        finally:
            self._slots.release()

    def _finish(self) -> None:
        """Wait for the searches still running and re-raise a failure of one."""
        pending, self._pending = self._pending, []
        for search in pending:
            search.result()

    def flags(self) -> dict[str, str]:
        """Return the rules broken, keyed by rule, with what was seen."""
        self._finish()
        flags: dict[str, str] = {}
        if self._tap_problem:
            flags["unobserved"] = self._tap_problem
        if self._act_problem:
            flags["learns_outside_update"] = self._act_problem
        stored = self.experience.report()
        if stored:
            flags["stored_experience"] = stored
        copied = self.copies.report()
        if copied:
            flags["parameter_copy"] = copied
        return flags

    def notes(self) -> dict[str, Any]:
        """Return what was measured, for the evidence file."""
        self._finish()
        pair, found, compared = self.copies.closest()
        return {
            "blocks": self.blocks,
            "inspections": self.inspections,
            "watched_lanes": self._lanes,
            "written_outside_update": self._writers,
            "closest_pair": pair,
            "closest_pair_found": found,
            "closest_pair_compared": compared,
            "experience": self.experience.notes(),
        }
