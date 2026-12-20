"""Words and runs of text.

A *word* is a whitespace-free string with its box. A *run* is a sequence of words on one
baseline with no wide gap between them: a phrase in a paragraph, a table cell, a field
value. Runs are the unit the rest of the service works with; the reading order
(``layout.order``) arranges them into rows.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Char:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass(frozen=True)
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def height(self) -> float:
        return max(self.y1 - self.y0, 0.1)

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2.0

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2.0


@dataclass
class Run:
    words: list[Word] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float:
        return min(w.x0 for w in self.words)

    @property
    def x1(self) -> float:
        return max(w.x1 for w in self.words)

    @property
    def y0(self) -> float:
        return min(w.y0 for w in self.words)

    @property
    def y1(self) -> float:
        return max(w.y1 for w in self.words)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)

    @property
    def height(self) -> float:
        return statistics.median(w.height for w in self.words)

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2.0

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2.0


def words_from_chars(chars: Iterable[Char], gap_factor: float = 0.3) -> list[Word]:
    """Join characters into words.

    A word ends at whitespace, when the next character starts more than ``gap_factor``
    character heights to the right, when it moves backwards, or when it leaves the
    current line.
    """
    words: list[Word] = []
    current: list[Char] = []

    def flush() -> None:
        if current:
            words.append(
                Word(
                    "".join(c.text for c in current),
                    min(c.x0 for c in current),
                    min(c.y0 for c in current),
                    max(c.x1 for c in current),
                    max(c.y1 for c in current),
                )
            )
            current.clear()

    for ch in chars:
        if not ch.text or ch.text.isspace():
            flush()
            continue
        if current:
            prev = current[-1]
            height = max(prev.y1 - prev.y0, 0.1)
            same_line = (
                abs((ch.y0 + ch.y1) / 2.0 - (prev.y0 + prev.y1) / 2.0) <= 0.5 * height
            )
            gap = ch.x0 - prev.x1
            if not same_line or gap > gap_factor * height or ch.x1 < prev.x0:
                flush()
        current.append(ch)
    flush()
    return words


def _baselines(words: Sequence[Word], tolerance: float) -> list[list[Word]]:
    """Cluster words whose vertical centres are within ``tolerance`` heights of each other."""
    lines: list[list[Word]] = []
    centre = 0.0
    for word in sorted(words, key=lambda w: (w.yc, w.x0)):
        if lines and abs(word.yc - centre) <= tolerance * min(
            word.height, lines[-1][0].height
        ):
            lines[-1].append(word)
            centre = statistics.fmean(w.yc for w in lines[-1])
        else:
            lines.append([word])
            centre = word.yc
    return lines


def group_runs(
    words: Sequence[Word], row_tolerance: float = 0.5, run_gap: float = 1.2
) -> list[Run]:
    """Split each baseline into runs wherever the gap between words exceeds ``run_gap`` heights."""
    runs: list[Run] = []
    for line in _baselines(words, row_tolerance):
        line.sort(key=lambda w: w.x0)
        height = statistics.median(w.height for w in line)
        run = Run([line[0]])
        for word in line[1:]:
            if word.x0 - run.words[-1].x1 > run_gap * height:
                runs.append(run)
                run = Run([word])
            else:
                run.words.append(word)
        runs.append(run)
    return runs
