"""Storage for page-image vectors.

Each page contributes one vector per image token. Vectors of all pages are appended to a
single float16 file; ``pages.json`` records where each page's block starts and how many
rows it has.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np


class VisualStoreWriter:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self._fh = open(root / "vectors.f16", "wb")  # noqa: SIM115
        self._pages: list[list] = []
        self._rows = 0
        self._dim = 0

    def add(self, doc_id: str, page: int, vectors: np.ndarray) -> None:
        block = np.ascontiguousarray(vectors, dtype=np.float16)
        if block.ndim != 2 or block.shape[0] == 0:
            return
        if self._dim and block.shape[1] != self._dim:
            raise ValueError(
                f"vector width {block.shape[1]} does not match the store's {self._dim}"
            )
        self._dim = block.shape[1]
        self._fh.write(block.tobytes())
        self._pages.append([doc_id, page, self._rows, block.shape[0]])
        self._rows += block.shape[0]

    def close(self) -> None:
        self._fh.close()
        meta = {
            "dim": self._dim,
            "rows": self._rows,
            "dtype": "float16",
            "pages": self._pages,
        }
        (self.root / "pages.json").write_text(json.dumps(meta))


class VisualStore:
    def __init__(self, root: Path):
        meta = json.loads((root / "pages.json").read_text())
        self.dim = int(meta["dim"])
        rows = int(meta["rows"])
        self._vectors = (
            np.memmap(
                root / "vectors.f16", dtype=np.float16, mode="r", shape=(rows, self.dim)
            )
            if rows
            else np.zeros((0, self.dim), dtype=np.float16)
        )
        self._where = {
            (doc, page): (start, count) for doc, page, start, count in meta["pages"]
        }

    def page_vectors(self, doc_id: str, page: int) -> np.ndarray | None:
        where = self._where.get((doc_id, page))
        if where is None:
            return None
        start, count = where
        return np.asarray(self._vectors[start : start + count], dtype=np.float32)
