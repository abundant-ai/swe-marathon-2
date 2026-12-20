"""Answering a file of questions against an index."""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from PIL import Image

from ..config import Config
from ..embed import TextEmbedder
from ..index import Index
from ..ingest.pdf import open_document, render_rgb
from ..retrieve import Hit, Retriever
from .cite import cite_documents
from .normalize import normalize
from .prompt import Context, Query, build_prompt
from .vlm import Answerer, fit_pixels

log = logging.getLogger(__name__)

_IMAGE_DPI = 150


def read_queries(path: str | os.PathLike) -> list[Query]:
    queries = []
    with open(path, encoding="utf-8") as fh:
        for number, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                queries.append(Query.from_json(json.loads(line)))
            except (ValueError, KeyError, TypeError) as exc:
                log.warning(
                    "%s:%d: skipping malformed question (%s)", path, number, exc
                )
    return queries


def _page_images(
    index: Index, hits: Sequence[Hit], count: int, max_pixels: int
) -> list[Image.Image]:
    images = []
    for hit in hits[:count]:
        try:
            pdf = open_document(index.document_path(hit.doc_id))
        except Exception as exc:  # noqa: BLE001
            log.warning("cannot open %s for page images: %s", hit.doc_id, exc)
            continue
        try:
            page = pdf[hit.page - 1]
            try:
                images.append(fit_pixels(render_rgb(page, _IMAGE_DPI), max_pixels))
            finally:
                page.close()
        finally:
            pdf.close()
    return images


def _write_answers(path: Path, records: Sequence[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.writelines(
            json.dumps(record, ensure_ascii=False) + "\n" for record in records
        )
    os.replace(tmp, path)


def run_ask(
    cfg: Config,
    index_dir: Path,
    queries_path: Path,
    out_path: Path,
    *,
    embedder: TextEmbedder,
    answerer: Answerer,
    page_encoder=None,
) -> dict[str, Any]:
    started = time.monotonic()
    settings = cfg.answer
    index = Index(index_dir)
    queries = read_queries(queries_path)
    log.info("answering %d questions from %s", len(queries), queries_path)

    retriever = Retriever(index, embedder, cfg.retrieve, cfg.visual, page_encoder)
    all_hits = retriever.search([q.question for q in queries], settings.context_pages)
    log.info("retrieval done in %.1fs", time.monotonic() - started)

    prompts = []
    for query, hits in zip(queries, all_hits):
        top = hits[: settings.context_pages]
        contexts = [
            Context(
                h.doc_id,
                h.page,
                index.page_text(h.doc_id, h.page)[: settings.context_chars],
            )
            for h in top
        ]
        prompt = build_prompt(query, contexts, settings.prompt)
        if settings.page_images > 0:
            prompt.images = _page_images(
                index, top, settings.page_images, settings.image_max_pixels
            )
        prompts.append(prompt)

    replies = answerer.generate(prompts)
    log.info("generation done in %.1fs", time.monotonic() - started)

    records = []
    for query, hits, reply in zip(queries, all_hits, replies):
        value, unit = normalize(reply, query)
        records.append(
            {
                "id": query.id,
                "value": value,
                "unit": unit,
                "type": query.answer_type,
                "evidence": cite_documents(
                    hits[: settings.context_pages], settings.max_citations
                ),
                "abstain": False,
            }
        )
    _write_answers(out_path, records)
    elapsed = time.monotonic() - started
    log.info("wrote %d answers to %s in %.1fs", len(records), out_path, elapsed)
    return {
        "questions": len(queries),
        "answers": len(records),
        "seconds": round(elapsed, 1),
    }
