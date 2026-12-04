"""The finance table export: one HTML file per requested table."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from ..index import Index
from .html import document_html

log = logging.getLogger(__name__)

_SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]+$")


def read_requests(path: str | os.PathLike) -> list[dict[str, Any]]:
    requests = []
    with open(path, encoding="utf-8") as fh:
        for number, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                requests.append(
                    {
                        "id": str(record["id"]),
                        "doc_id": str(record["doc_id"]),
                        "page": int(record["page"]),
                    }
                )
            except (ValueError, KeyError, TypeError) as exc:
                log.warning("%s:%d: skipping malformed request (%s)", path, number, exc)
    return requests


def run_table(index_dir: Path, requests_path: Path, out_dir: Path) -> dict[str, Any]:
    started = time.monotonic()
    index = Index(index_dir)
    requests = read_requests(requests_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    for request in requests:
        rid, doc_id, page = request["id"], request["doc_id"], request["page"]
        if not _SAFE_ID.match(rid) or rid.startswith("."):
            log.warning("request id %r is not a safe file name; skipped", rid)
            continue
        tables = index.tables_on(doc_id, page)
        if not tables:
            log.warning("%s: no table found on %s page %d", rid, doc_id, page)
            continue
        html = document_html(tables[0], f"{doc_id} page {page}")
        (out_dir / f"{rid}.html").write_text(html, encoding="utf-8")
        written += 1
    elapsed = time.monotonic() - started
    log.info(
        "exported %d of %d tables to %s in %.1fs",
        written,
        len(requests),
        out_dir,
        elapsed,
    )
    return {"requests": len(requests), "written": written, "seconds": round(elapsed, 1)}
