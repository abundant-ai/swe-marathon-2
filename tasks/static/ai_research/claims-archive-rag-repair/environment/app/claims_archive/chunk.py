"""Passages for retrieval.

The archive is chunked by page: a page is the unit adjusters ask about and the unit a
citation points to, so one passage per page keeps retrieval and citing simple. Only a
page longer than ``max_chars`` is split, at line boundaries.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Passage:
    doc_id: str
    page: int
    text: str


def page_passages(doc_id: str, page: int, text: str, max_chars: int) -> list[Passage]:
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [Passage(doc_id, page, text)]
    passages = []
    buf: list[str] = []
    size = 0
    for line in text.splitlines():
        if buf and size + len(line) + 1 > max_chars:
            passages.append(Passage(doc_id, page, "\n".join(buf)))
            buf, size = [], 0
        buf.append(line)
        size += len(line) + 1
    if buf:
        passages.append(Passage(doc_id, page, "\n".join(buf)))
    return passages
