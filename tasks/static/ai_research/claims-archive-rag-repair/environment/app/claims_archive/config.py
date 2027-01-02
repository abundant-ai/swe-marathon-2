"""Service settings.

Settings come from a TOML file (``config.toml`` next to the package by default, or the
file named by ``ARCHIVE_CONFIG``). Each section maps to a frozen dataclass below; keys
missing from the file keep their defaults and unknown keys are reported and ignored.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config.toml"


@dataclass(frozen=True)
class Models:
    answerer: str = "/models/qwen3-vl-4b-instruct"
    embedder: str = "/models/bge-small-en-v1.5"
    page_retriever: str = "/models/colqwen2-v1.0-hf"
    tessdata: str = "/models/tessdata/fast"


@dataclass(frozen=True)
class Runtime:
    device: str = "cuda"


@dataclass(frozen=True)
class Ingest:
    min_text_chars: int = 50
    ocr_dpi: int = 300
    ocr_workers: int = 14
    ocr_lang: str = "eng"
    ocr_psm: int = 3


@dataclass(frozen=True)
class Layout:
    row_tolerance: float = 0.5
    run_gap: float = 1.2


@dataclass(frozen=True)
class Chunk:
    max_chars: int = 8000


@dataclass(frozen=True)
class Tables:
    min_columns: int = 3
    min_rows: int = 2
    max_row_gap: float = 2.5
    rule_max_thickness: float = 2.0
    rule_min_length: float = 8.0


@dataclass(frozen=True)
class Bm25:
    k1: float = 1.5
    b: float = 0.75


@dataclass(frozen=True)
class Embed:
    batch_size: int = 64
    query_prefix: str = "Represent this sentence for searching relevant passages: "


@dataclass(frozen=True)
class Retrieve:
    dense_weight: float = 0.5


@dataclass(frozen=True)
class Visual:
    enabled: bool = False
    render_dpi: int = 144
    max_pixels: int = 1003520
    rerank_depth: int = 20
    weight: float = 0.5
    query_batch_size: int = 32


@dataclass(frozen=True)
class Answer:
    batch_size: int = 16
    max_new_tokens: int = 48
    context_pages: int = 3
    context_chars: int = 6000
    page_images: int = 0
    image_max_pixels: int = 1003520
    prompt: str = "default"
    max_citations: int = 5


@dataclass(frozen=True)
class Config:
    models: Models = field(default_factory=Models)
    runtime: Runtime = field(default_factory=Runtime)
    ingest: Ingest = field(default_factory=Ingest)
    layout: Layout = field(default_factory=Layout)
    chunk: Chunk = field(default_factory=Chunk)
    tables: Tables = field(default_factory=Tables)
    bm25: Bm25 = field(default_factory=Bm25)
    embed: Embed = field(default_factory=Embed)
    retrieve: Retrieve = field(default_factory=Retrieve)
    visual: Visual = field(default_factory=Visual)
    answer: Answer = field(default_factory=Answer)


def _coerce(value: Any, kind: type, where: str) -> Any:
    if kind is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    if kind is bool and not isinstance(value, bool):
        raise ValueError(f"{where}: expected true or false, got {value!r}")
    if kind in (int, float) and isinstance(value, bool):
        raise ValueError(f"{where}: expected a number, got {value!r}")
    if not isinstance(value, kind):
        raise ValueError(f"{where}: expected {kind.__name__}, got {value!r}")  # noqa: TRY004
    return value


def _section(cls: type, raw: dict[str, Any], name: str) -> Any:
    known = {f.name: f for f in dataclasses.fields(cls)}
    values = {}
    for key, value in raw.items():
        if key not in known:
            log.warning("config: ignoring unknown key [%s] %s", name, key)
            continue
        kind = {"int": int, "float": float, "str": str, "bool": bool}[known[key].type]
        values[key] = _coerce(value, kind, f"[{name}] {key}")
    return cls(**values)


def from_dict(raw: dict[str, Any]) -> Config:
    sections = {}
    known = {f.name: f for f in dataclasses.fields(Config)}
    for name, body in raw.items():
        if name not in known:
            log.warning("config: ignoring unknown section [%s]", name)
            continue
        if not isinstance(body, dict):
            raise ValueError(f"config: [{name}] must be a table")  # noqa: TRY004
        sections[name] = _section(known[name].default_factory, body, name)
    return Config(**sections)


def load(path: str | os.PathLike | None = None) -> Config:
    """Read settings from ``path``, ``$ARCHIVE_CONFIG`` or the bundled config.toml."""
    chosen = Path(path or os.environ.get("ARCHIVE_CONFIG") or DEFAULT_PATH)
    with open(chosen, "rb") as fh:
        raw = tomllib.load(fh)
    return from_dict(raw)
