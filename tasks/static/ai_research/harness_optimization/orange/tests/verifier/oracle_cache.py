"""Restore author snapshots only when the trusted trial explicitly opts in."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import chromadb
from chromadb.api.models.Collection import Collection
from chromadb.api.types import GetResult
from chromadb.config import Settings

from verifier.contracts import EvaluationError, VerificationContext


@dataclass(frozen=True)
class OracleCacheConfig:
    """Protected snapshot location and bounded HTTP write batch size."""

    directory: Path
    batch_size: int


def load_oracle_cache(
    environment: Mapping[str, str], tests: Path
) -> OracleCacheConfig | None:
    """Read opt-in from Harbor's verifier environment, never from application files.

    Args:
        environment: Trusted verifier startup settings.
        tests: Protected runtime test directory.

    Returns:
        None for ordinary candidates/NOP, or an explicit oracle restore config.

    Raises:
        EvaluationError: The opt-in or required batch size is invalid.
    """
    enabled = environment.get("ORANGE_EVAL_ORACLE_CACHE", "0")
    if enabled not in {"0", "1"}:
        raise EvaluationError("ORANGE_EVAL_ORACLE_CACHE must be 0 or 1")
    if enabled == "0":
        return None
    try:
        batch_size = int(environment["ORANGE_EVAL_CACHE_BATCH_SIZE"])
        if not 1 <= batch_size <= 500:
            raise ValueError("Batch size outside 1..500")
    except (KeyError, ValueError) as exc:
        raise EvaluationError("Invalid oracle cache batch size") from exc
    return OracleCacheConfig(tests / "private/oracle-cache", batch_size)


def digest(path: Path) -> str:
    """Hash a trusted artifact or submitted oracle file in bounded memory.

    Args:
        path: Regular file whose bytes are checked against protected metadata.

    Returns:
        SHA-256 digest of the entire file.
    """
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked_manifest(
    config: OracleCacheConfig, app_root: Path, corpus: Path
) -> dict[str, Any]:
    """Reject corrupt snapshots, a different corpus, or modified oracle source.

    Args:
        config: Opt-in configuration from the trusted verifier.
        app_root: Oracle submission restored by Harbor into the fresh container.
        corpus: The actual private corpus selected for this evaluation.

    Returns:
        Protected manifest after all hashes pass; candidate modules are not imported.

    Raises:
        EvaluationError: Any identity or integrity check fails.
    """
    try:
        manifest = json.loads((config.directory / "manifest.json").read_text())
        if manifest["format"] != 2:
            raise ValueError("Unsupported cache format")
        if manifest["identity"]["corpus_sha256"] != digest(corpus):
            raise ValueError("Cached corpus differs from evaluation corpus")
        if set(manifest["archives"]) != {"state.tar.gz", "chroma.tar.gz"}:
            raise ValueError("Incomplete snapshot pair")
        for name, expected in manifest["archives"].items():
            if digest(config.directory / name) != expected:
                raise ValueError("Corrupt snapshot: " + name)
        for name, expected in manifest["application_files"].items():
            path = app_root / name
            if path.is_symlink() or not path.is_file() or digest(path) != expected:
                raise ValueError("Oracle source mismatch: " + name)
        return manifest
    except (OSError, ValueError, KeyError) as exc:
        raise EvaluationError(f"Oracle cache validation failed: {exc}") from exc


def extract_snapshot(archive: Path, destination: Path) -> None:
    """Extract regular files and directories without links or path traversal.

    Args:
        archive: Hash-validated snapshot from the protected verifier image.
        destination: Newly created private scratch directory.

    Raises:
        EvaluationError: Archive contains unsafe paths or nonregular entries.
    """
    with tarfile.open(archive) as source:
        for member in source.getmembers():
            path = Path(member.name)
            if (
                path.is_absolute()
                or ".." in path.parts
                or not (member.isfile() or member.isdir())
            ):
                raise EvaluationError("Unsafe oracle snapshot member")
        source.extractall(destination, filter="data")


def add_cached_rows(destination: Collection, rows: GetResult) -> None:
    """Split writes rejected by the service's request-size limit without re-embedding.

    Args:
        destination: Fresh protected collection receiving cached records.
        rows: One bounded source page, including stored vectors and original text.

    Raises:
        EvaluationError: A single record exceeds the service limit.
        Exception: Any error other than the service's explicit pre-write size rejection.
    """
    try:
        destination.add(
            ids=rows["ids"],
            documents=rows["documents"],
            metadatas=rows["metadatas"],
            embeddings=rows["embeddings"],
        )
        return
    except Exception as exc:
        # The proxy rejects oversized bodies before forwarding any records to Chroma.
        try:
            rejected = json.loads(str(exc)) == {
                "error": "Request body exceeds service limit"
            }
        except ValueError:
            rejected = False
        if not rejected:
            raise
        if len(rows["ids"]) == 1:
            raise EvaluationError(
                "One cached record exceeds Chroma's request limit"
            ) from exc
    middle = len(rows["ids"]) // 2
    for start, end in ((0, middle), (middle, len(rows["ids"]))):
        subset = dict(rows)
        for field in ("ids", "documents", "metadatas", "embeddings"):
            values = rows[field]
            subset[field] = values[start:end] if values is not None else None
        add_cached_rows(destination, subset)


def restore_oracle_cache(context: VerificationContext) -> dict[str, Any]:
    """Load cached vectors into a fresh isolated Chroma service, then publish state.

    Called only by the accuracy check after the trusted oracle opt-in. No model
    calls, cached answers, application imports, or CLI ingestion occur here.
    The remaining registry still tests ingestion through the application's CLI.

    Args:
        context: Current private corpus, exact oracle source, and protected cache.

    Returns:
        Snapshot identity, restored counts, and measured restore duration.

    Raises:
        EvaluationError: Missing opt-in, invalid cache, nonempty target, timeout,
            or failed restoration. READY is published only after both stores pass.
    """
    config = context.oracle_cache
    if config is None:
        raise EvaluationError("Oracle cache restore requires trusted opt-in")
    started = time.monotonic()
    manifest = checked_manifest(config, context.app.root, context.corpus_path)
    target = chromadb.HttpClient(
        host=context.app.environment["ORANGE_CHROMA_HOST"],
        port=int(context.app.environment["ORANGE_CHROMA_PORT"]),
        settings=Settings(anonymized_telemetry=False),
    )
    if target.list_collections(limit=1):
        raise EvaluationError("Oracle restore requires an empty Chroma service")
    state = context.app.root / "state"
    if state.exists() or state.is_symlink():
        raise EvaluationError("Oracle restore requires an empty local state")
    counts: dict[str, int] = {}
    try:
        with tempfile.TemporaryDirectory(prefix="orange-oracle-cache-") as tmp:
            scratch = Path(tmp)
            for name in ("chroma", "state"):
                (scratch / name).mkdir()
                extract_snapshot(config.directory / f"{name}.tar.gz", scratch / name)
            with sqlite3.connect(
                f"file:{scratch / 'state/lexical.sqlite3'}?mode=ro", uri=True
            ) as database:
                if database.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise EvaluationError("Cached lexical database is corrupt")
                chunks = database.execute("SELECT count(*) FROM passages").fetchone()[0]
            cached = chromadb.PersistentClient(
                path=str(scratch / "chroma"),
                settings=Settings(anonymized_telemetry=False),
            )
            for name, expected in (
                ("documents", manifest["documents"]),
                ("chunks", chunks),
            ):
                source = cached.get_collection(name, embedding_function=None)
                if source.count() != expected:
                    raise EvaluationError("Cached collection count mismatch: " + name)
                destination = target.create_collection(
                    name, embedding_function=None, configuration=source.configuration
                )
                for offset in range(0, expected, config.batch_size):
                    if time.monotonic() - started > context.ingestion_timeout_sec:
                        raise EvaluationError("Oracle cache restore timed out")
                    rows = source.get(
                        offset=offset,
                        limit=config.batch_size,
                        include=["documents", "metadatas", "embeddings"],
                    )
                    add_cached_rows(destination, rows)
                counts[name] = destination.count()
                if counts[name] != expected:
                    raise EvaluationError("Restored collection count mismatch: " + name)
            state.mkdir()
            shutil.copyfile(
                scratch / "state/lexical.sqlite3", state / "lexical.sqlite3"
            )
            (state / "READY").write_text("Restored validated oracle index\n")
            if context.app.uid is not None:
                for path in (state, *state.iterdir()):
                    os.chown(path, 10002, 10002)
    except Exception as exc:
        if state.is_dir():
            (state / "READY").unlink(missing_ok=True)
        if isinstance(exc, EvaluationError):
            raise
        raise EvaluationError(
            f"Oracle cache restore failed: {type(exc).__name__}"
        ) from exc
    return {
        "cache_key": manifest["identity"]["key"],
        **counts,
        "seconds": time.monotonic() - started,
    }
