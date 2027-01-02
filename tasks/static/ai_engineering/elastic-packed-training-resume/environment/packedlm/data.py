"""Ordered next-token examples, a stateful packer and a bounded per-rank prefetch queue."""

import json
from collections import deque
from pathlib import Path

from torch.utils.data import IterableDataset
from torchdata.stateful_dataloader import StatefulDataLoader

type Token = list[int]
type Pack = list[Token]


class Stream(IterableDataset):
    """Read rank-owned packs from the immutable record list in global token-pair order."""

    def __init__(
        self, records: list[list[int]], width: int, rank: int, size: int
    ) -> None:
        super().__init__()
        self.records, self.width, self.rank, self.size = records, width, rank, size
        self.record = 0
        self.offset = 0
        self.ordinal = 0

    def state_dict(self) -> dict:
        """Return the physical next record/position and the next global pack ordinal."""
        return {"record": self.record, "offset": self.offset, "ordinal": self.ordinal}

    def load_state_dict(self, state: dict) -> None:
        """Restore physical cursors on the matching rank topology."""
        self.record, self.offset, self.ordinal = (
            state[k] for k in ("record", "offset", "ordinal")
        )

    def __iter__(self):
        """Yield local (ordinal, packed token rows), preserving split records and short tails."""
        while self.record < len(self.records):
            pack = []
            while len(pack) < self.width and self.record < len(self.records):
                doc = self.records[self.record]
                until = min(len(doc) - 1, self.offset + self.width - len(pack))
                for pos in range(self.offset, until):
                    pack.append([self.record, pos, doc[pos], doc[pos + 1]])
                self.offset = until
                if self.offset == len(doc) - 1:
                    self.record += 1
                    self.offset = 0
            index = self.ordinal
            self.ordinal += 1
            if index % self.size == self.rank:
                yield [index, pack]


def identity(value: object) -> object:
    """Leave nested integer sample rows intact when the DataLoader returns one pack."""
    return value


class Feeding:
    """Drive a real TorchData loader and preserve its already-materialized queued packs."""

    def __init__(
        self, records: list, spec: dict, rank: int, size: int, saved: dict | None = None
    ) -> None:
        self.dataset = Stream(records, spec["pack"], rank, size)
        self.loader = StatefulDataLoader(
            self.dataset, batch_size=None, num_workers=0, collate_fn=identity
        )
        self.depth = spec["prefetch"]
        self.queue = deque()
        if saved is not None:
            self.loader.load_state_dict(saved["loader"])
            self.queue.extend(saved["queue"])
        self.it = iter(self.loader)
        self.fill()

    def fill(self) -> None:
        """Read real packs ahead without marking any of them consumed."""
        while len(self.queue) < self.depth:
            item = next(self.it, None)
            if item is None:
                break
            self.queue.append(item)

    def take(self, expected: int) -> Pack:
        """Consume the next rank-owned pack, rejecting a discontinuous resume cursor."""
        if not self.queue:
            raise ValueError("corpus exhausted")
        ordinal, pack = self.queue.popleft()
        if ordinal != expected:
            raise ValueError(f"pack sequence differs at {expected}")
        self.fill()
        return pack

    def snapshot(self) -> dict:
        """Return the loader state beyond prefetch and the intact unconsumed queue."""
        return {"loader": self.loader.state_dict(), "queue": list(self.queue)}


def read_records(source: Path) -> list[list[int]]:
    """Load the immutable corpus of variable-length documents."""
    return [json.loads(line) for line in source.read_text().splitlines()]
