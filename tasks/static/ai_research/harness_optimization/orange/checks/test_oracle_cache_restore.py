"""Exercise trusted cache selection, restoration, and fail-closed boundaries."""

from __future__ import annotations

import io
import json
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

import chromadb
import pytest
from verifier.application.process import CommandResult
from verifier.checks import test_accuracy as accuracy
from verifier.contracts import EvaluationError, VerificationContext
from verifier.oracle_cache import (
    OracleCacheConfig,
    add_cached_rows,
    checked_manifest,
    digest,
    extract_snapshot,
    load_oracle_cache,
    restore_oracle_cache,
)


@pytest.fixture
def snapshot(context: VerificationContext, tmp_path: Path) -> OracleCacheConfig:
    """Build tiny real snapshots in a subprocess so Chroma closes before archiving.

    Args:
        context: Application fixture with a fresh protected HTTP service.
        tmp_path: Isolated private snapshot workspace.

    Returns:
        Validated-shaped configuration; no external credentials or models are used.
    """
    source = tmp_path / "snapshot-source"
    source.mkdir()
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import chromadb,sys
c=chromadb.PersistentClient(path=sys.argv[1])
for name in ('documents','chunks'):
 x=c.create_collection(name,embedding_function=None)
 x.add(ids=['first','second'],documents=['Alpha evidence','Beta evidence'],
       embeddings=[[1.,0.],[0.,1.]],metadatas=[{'doc_id':'first'},{'doc_id':'second'}])
""",
            str(source / "chroma"),
        ],
        check=True,
        capture_output=True,
    )
    state = source / "state"
    state.mkdir()
    with sqlite3.connect(state / "lexical.sqlite3") as db:
        db.execute("CREATE TABLE passages(body TEXT)")
        db.executemany("INSERT INTO passages VALUES (?)", [("Alpha",), ("Beta",)])
    cache = tmp_path / "cache"
    cache.mkdir()
    for name in ("state", "chroma"):
        with tarfile.open(cache / f"{name}.tar.gz", "w:gz") as archive:
            archive.add(source / name, arcname=".")
    manifest = {
        "format": 2,
        "identity": {"key": "synthetic", "corpus_sha256": digest(context.corpus_path)},
        "archives": {
            name: digest(cache / name) for name in ("state.tar.gz", "chroma.tar.gz")
        },
        "application_files": {"main.py": digest(context.app.root / "main.py")},
        "documents": 2,
    }
    (cache / "manifest.json").write_text(json.dumps(manifest))
    return OracleCacheConfig(cache, 1)


def test_cache_requires_trusted_opt_in(tmp_path: Path) -> None:
    """An absent or disabled flag never enables cached candidate evaluation.

    Args:
        tmp_path: Arbitrary directory; disabled mode must not inspect it.
    """
    assert load_oracle_cache({}, tmp_path) is None
    assert load_oracle_cache({"ORANGE_EVAL_ORACLE_CACHE": "0"}, tmp_path) is None
    with pytest.raises(EvaluationError):
        load_oracle_cache({"ORANGE_EVAL_ORACLE_CACHE": "yes"}, tmp_path)
    with pytest.raises(EvaluationError):
        load_oracle_cache({"ORANGE_EVAL_ORACLE_CACHE": "1"}, tmp_path)


def test_real_cached_restore(
    context: VerificationContext, snapshot: OracleCacheConfig
) -> None:
    """Restore documents, embeddings, and lexical state through the real HTTP API.

    Args:
        context: Isolated application and production Chroma service fixture.
        snapshot: Closed real Chroma and SQLite snapshots.
    """
    context.app.clear_state()
    context.oracle_cache = snapshot
    result = restore_oracle_cache(context)
    assert result["documents"] == result["chunks"] == 2
    assert (context.app.root / "state/READY").is_file()
    client = chromadb.HttpClient(
        host=context.app.environment["ORANGE_CHROMA_HOST"],
        port=int(context.app.environment["ORANGE_CHROMA_PORT"]),
    )
    rows = client.get_collection("chunks").query(
        query_embeddings=[[1.0, 0.0]], n_results=1
    )
    assert rows["ids"] == [["first"]]
    with pytest.raises(EvaluationError, match="empty Chroma"):
        restore_oracle_cache(context)


def test_changed_oracle_rejected(
    context: VerificationContext, snapshot: OracleCacheConfig
) -> None:
    """Reject a modified submission before it can use the trusted index.

    Args:
        context: Submission fixture whose source is deliberately altered.
        snapshot: Cache bound to the original source bytes.
    """
    (context.app.root / "main.py").write_text("changed")
    with pytest.raises(EvaluationError, match="source mismatch"):
        checked_manifest(snapshot, context.app.root, context.corpus_path)


def test_corrupt_cache_rejected(
    context: VerificationContext, snapshot: OracleCacheConfig
) -> None:
    """Detect corruption before any archive extraction or database mutation.

    Args:
        context: Exact application/corpus fixture.
        snapshot: Cache whose archive is deliberately replaced.
    """
    (snapshot.directory / "state.tar.gz").write_bytes(b"corrupt")
    with pytest.raises(EvaluationError, match="Corrupt snapshot"):
        checked_manifest(snapshot, context.app.root, context.corpus_path)


def test_archive_cannot_escape(tmp_path: Path) -> None:
    """Reject traversal members even if a trusted archive hash was misconfigured.

    Args:
        tmp_path: Isolated extraction target and malicious archive fixture.
    """
    path = tmp_path / "bad.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        member = tarfile.TarInfo("../escape")
        member.size = 1
        archive.addfile(member, io.BytesIO(b"x"))
    with pytest.raises(EvaluationError, match="Unsafe"):
        extract_snapshot(path, tmp_path / "target")
    assert not (tmp_path / "escape").exists()


def test_default_accuracy_forces_cli_refresh(
    context: VerificationContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the real candidate accuracy path on CLI ingestion with cache disabled.

    Args:
        context: Conforming application fixture with a controlled local judge.
        monkeypatch: Observe CLI calls without replacing their execution.
    """
    calls: list[tuple[str, ...]] = []
    original = context.app.cli

    def observe(*args: str, **kwargs: Any) -> CommandResult:
        """Record arguments and delegate to the actual application CLI.

        Args:
            args: Orange command and its arguments.
            kwargs: Existing adapter timeout and I/O settings.

        Returns:
            Unchanged subprocess result from the application fixture.
        """
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(context.app, "cli", observe)
    accuracy.test_holdout_accuracy(context)
    assert calls[0][0] == "ingest" and "--refresh" in calls[0]
    timing = json.loads((context.output_dir / "ingestion.json").read_text())
    assert timing["mode"] == "cli_refresh" and timing["completed"] is True
    assert "restoration" not in timing


def test_restore_splits_oversized_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Preserve every record when the protected service rejects oversized pages.

    Args:
        monkeypatch: Replace only collection writes with a deterministic size limit.
    """
    from chromadb.api.models.Collection import Collection

    accepted: list[str] = []

    def write(self: Collection, **rows: Any) -> None:
        """Reject multi-record requests before writing, as the service does.

        Args:
            self: Unused collection stub.
            rows: Cached IDs and their aligned fields.
        """
        if len(rows["ids"]) > 1:
            raise RuntimeError('{"error":"Request body exceeds service limit"}')
        assert rows["documents"] == rows["ids"]
        accepted.extend(rows["ids"])

    monkeypatch.setattr(Collection, "add", write)
    collection = object.__new__(Collection)
    add_cached_rows(
        collection,
        {
            "ids": ["a", "b", "c"],
            "documents": ["a", "b", "c"],
            "metadatas": None,
            "embeddings": [[1.0]] * 3,
        },
    )
    assert accepted == ["a", "b", "c"]


@pytest.mark.parametrize(
    "message", ['{"error":"Request body exceeds service limit"}', "connection lost"]
)
def test_restore_does_not_retry_ambiguous_writes(
    message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stop on an oversized single record or a failure with unknown write outcome.

    Args:
        message: Explicit size rejection or an ambiguous transport failure.
        monkeypatch: Replace writes with one counted failure.
    """
    from chromadb.api.models.Collection import Collection

    attempts: list[int] = []

    def write(self: Collection, **rows: Any) -> None:
        """Record the failed call without persisting any test records.

        Args:
            self: Unused collection stub.
            rows: Submitted cached record fields.
        """
        attempts.append(len(rows["ids"]))
        raise RuntimeError(message)

    monkeypatch.setattr(Collection, "add", write)
    with pytest.raises((EvaluationError, RuntimeError)):
        add_cached_rows(
            object.__new__(Collection),
            {
                "ids": ["a"],
                "documents": ["a"],
                "metadatas": None,
                "embeddings": [[1.0]],
            },
        )
    assert attempts == [1]
