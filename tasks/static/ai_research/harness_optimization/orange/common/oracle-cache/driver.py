"""Trusted entry point included only in author-built cached-oracle images."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, "/tests")
from verifier.application.client import ApplicationClient
from verifier.config import (
    load_generation_config,
    load_ingestion_timeout,
    load_scoring_config,
)
from verifier.contracts import VerificationContext
from verifier.corpus import open_corpus
from verifier.inputs import load_inputs
from verifier.onyx.evaluation import OnyxJudge, aggregate_onyx
from verifier.onyx.pipeline import generate_and_grade
from verifier.onyx.transport import JudgeConfig, ModelTransport


def main() -> None:
    """Build an index or evaluate an authenticated restored oracle snapshot.

    Only the author controller invokes this separate entry point. Candidate
    verify.py never imports it. Build performs real CLI refresh ingestion;
    evaluate validates the restored cache and judges every fixed private case.

    Returns:
        None. Writes stage timings, raw outputs, and a score only after completion.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["build", "evaluate"])
    args = parser.parse_args()
    output = Path("/logs/verifier")
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    output.chmod(0o700)
    corpus, cases, manifest = load_inputs(Path("/tests/private"))
    expected = json.loads(Path("/opt/cache-identity.json").read_text())
    assert expected["corpus_sha256"] == manifest["corpus_sha256"]
    assert len(cases) == 450
    for directory, subdirs, files in os.walk("/app", followlinks=False):
        os.chown(directory, 10001, 10001, follow_symlinks=False)
        for name in subdirs + files:
            os.chown(Path(directory) / name, 10001, 10001, follow_symlinks=False)
    app = ApplicationClient(
        Path("/app"),
        uid=10001,
        environment={
            "ORANGE_OPENAI_API_KEY": os.environ["ORANGE_OPENAI_API_KEY"],
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "TIKTOKEN_CACHE_DIR": os.environ["TIKTOKEN_CACHE_DIR"],
        },
    )
    started = time.time()
    (output / "stage.json").write_text(
        json.dumps({"mode": args.mode, "started_at": started})
    )
    if args.mode == "build":
        target = app.inputs / "corpus.json"
        shutil.copyfile(corpus, target)
        target.chmod(0o644)
        app.cli(
            "ingest",
            "--path",
            str(target),
            "--refresh",
            timeout=load_ingestion_timeout(os.environ),
        )
        with sqlite3.connect("/app/state/lexical.sqlite3") as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            chunks = db.execute("SELECT count(*) FROM passages").fetchone()[0]
        (Path("/app/state") / "cache-identity.json").write_text(
            json.dumps(expected, sort_keys=True)
        )
        result = {
            "mode": "build",
            "seconds": time.time() - started,
            "chunks": chunks,
            "identity": expected,
        }
    else:
        actual = json.loads(Path("/app/state/cache-identity.json").read_text())
        assert actual == expected, "Index identity mismatch"
        assert Path("/app/state/READY").is_file()
        with sqlite3.connect("file:/app/state/lexical.sqlite3?mode=ro", uri=True) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            chunks = db.execute("SELECT count(*) FROM passages").fetchone()[0]
        import chromadb

        client = chromadb.HttpClient(host="chroma", port=8000)
        assert client.get_collection("documents").count() == 50000
        assert client.get_collection("chunks").count() == chunks
        (output / "restored-index.json").write_text(
            json.dumps(
                {"documents": 50000, "chunks": chunks, "identity": expected}, indent=2
            )
        )
        transport = ModelTransport(JudgeConfig.from_environment(os.environ))
        try:
            context = VerificationContext(
                app,
                corpus,
                cases,
                OnyxJudge(transport, open_corpus(corpus)),
                output,
                load_scoring_config(os.environ),
                load_generation_config(os.environ),
                load_ingestion_timeout(os.environ),
            )
            answers, judgments = asyncio.run(generate_and_grade(context))
            result = {
                "mode": "cached_oracle",
                "question_count": len(cases),
                "seconds": time.time() - started,
                "metrics": aggregate_onyx(judgments),
                "answer_errors": answers.errors,
                "missing_answers": sum(row["missing_answer"] for row in judgments),
                "identity": expected,
            }
        finally:
            transport.close()
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
