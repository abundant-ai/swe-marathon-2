"""On-disk index.

Layout of an index directory::

    manifest.json        format, source directory, documents, settings, counts
    pages.jsonl          one line per page: size, text source and its runs in reading order
    passages.jsonl       retrieval passages (doc_id, page, text)
    dense.npy            float32 passage embeddings, one row per passage
    bm25.npz             BM25 passage-by-term weights
    bm25_vocab.json      BM25 vocabulary, in column order
    tables.jsonl         extracted tables, one line per table
    visual/              page-image vectors (only when visual search is enabled)
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np

from .bm25 import Bm25Index
from .chunk import Passage
from .layout.lines import Run
from .tables.extract import Table

FORMAT = 3


@dataclass
class PageRecord:
    doc_id: str
    page: int
    width: float
    height: float
    source: str
    rows: list[list[Run]] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "page": self.page,
            "width": round(self.width, 2),
            "height": round(self.height, 2),
            "source": self.source,
            "rows": [
                [[run.text, *(round(v, 2) for v in run.bbox)] for run in row]
                for row in self.rows
            ],
        }


def _write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    tmp = path.with_suffix(path.suffix + ".part")
    with open(tmp, "w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
            fh.write("\n")
    os.replace(tmp, path)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def write_index(
    root: Path,
    manifest: dict[str, Any],
    pages: Sequence[PageRecord],
    passages: Sequence[Passage],
    dense: np.ndarray,
    bm25: Bm25Index,
) -> None:
    root.mkdir(parents=True, exist_ok=True)
    _write_jsonl(root / "pages.jsonl", (p.to_json() for p in pages))
    _write_jsonl(
        root / "passages.jsonl",
        ({"doc_id": p.doc_id, "page": p.page, "text": p.text} for p in passages),
    )
    _write_jsonl(
        root / "tables.jsonl",
        (
            {"doc_id": p.doc_id, "page": p.page, **table.to_json()}
            for p in pages
            for table in p.tables
        ),
    )
    np.save(root / "dense.npy", np.ascontiguousarray(dense, dtype=np.float32))
    bm25.save(root)
    manifest = {"format": FORMAT, **manifest}
    (root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    )


class Index:
    """Read access to an index directory; each part is loaded on first use."""

    def __init__(self, root: str | os.PathLike):
        self.root = Path(root)
        manifest_path = self.root / "manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"no index at {self.root} (manifest.json missing)")
        self.manifest = json.loads(manifest_path.read_text())
        if self.manifest.get("format") != FORMAT:
            raise ValueError(
                f"index at {self.root} has format {self.manifest.get('format')}, expected {FORMAT}; re-run ingest"
            )

    @property
    def source_dir(self) -> Path:
        return Path(self.manifest["source"])

    def document_path(self, doc_id: str) -> Path:
        return self.source_dir / self.manifest["documents"][doc_id]["file"]

    @cached_property
    def passages(self) -> list[Passage]:
        return [
            Passage(r["doc_id"], r["page"], r["text"])
            for r in _read_jsonl(self.root / "passages.jsonl")
        ]

    @cached_property
    def dense(self) -> np.ndarray:
        return np.load(self.root / "dense.npy").astype(np.float32, copy=False)

    @cached_property
    def bm25(self) -> Bm25Index:
        return Bm25Index.load(self.root)

    @cached_property
    def _pages(self) -> dict[tuple[str, int], dict[str, Any]]:
        return {
            (r["doc_id"], r["page"]): r for r in _read_jsonl(self.root / "pages.jsonl")
        }

    def page_text(self, doc_id: str, page: int) -> str:
        record = self._pages.get((doc_id, page))
        if record is None:
            return ""
        return "\n".join("  ".join(run[0] for run in row) for row in record["rows"])

    @cached_property
    def _tables(self) -> dict[tuple[str, int], list[Table]]:
        found: dict[tuple[str, int], list[Table]] = {}
        for record in _read_jsonl(self.root / "tables.jsonl"):
            found.setdefault((record["doc_id"], record["page"]), []).append(
                Table.from_json(record)
            )
        return found

    def tables_on(self, doc_id: str, page: int) -> list[Table]:
        return self._tables.get((doc_id, page), [])
