"""Run the real oracle and verifier locally on a declared diagnostic subset.

Uses fresh workspaces and separate Chroma processes. It does not claim Linux UID
isolation, CUDA parity, or a full benchmark score. No judge or assistant is mocked.
The loopback embedding server must already be running with the pinned checkpoint.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from collections import defaultdict
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from task_paths import TASK_ROOT

sys.path[:0] = [
    str(TASK_ROOT / "tests"),
    str(TASK_ROOT / "checks"),
    str(TASK_ROOT / "environment/resources"),
    str(TASK_ROOT / "environment/broker"),
]
from chroma_support import chroma_service
from verifier.application.client import ApplicationClient
from verifier.config import (
    load_generation_config,
    load_ingestion_timeout,
    load_scoring_config,
)
from verifier.contracts import HeldOutCase, VerificationContext
from verifier.corpus import IndexedCorpus, open_corpus
from verifier.onyx.evaluation import OnyxJudge
from verifier.onyx.transport import JudgeConfig, ModelTransport
from verifier.reporting import write_report
from verifier.runner import verify


def prepare_inputs(
    output: Path, per_type: int, distractors: int, seed: int
) -> tuple[Path, Path, tuple[HeldOutCase, ...]]:
    """Select private cases before execution and provide only documents to the app.

    Args:
        output: New author-only run directory.
        per_type: Number of questions selected independently in each category.
        distractors: Additional uniformly selected source records.
        seed: Reproducible sampling seed, recorded with the selected IDs.

    Returns:
        Public development corpus, private diagnostic corpus, and trusted cases.
        Evidence-inclusive sampling makes this a diagnostic, not a benchmark score.
    """
    rng = random.Random(seed)
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in json.loads((TASK_ROOT / "tests/private/cases.json").read_text()):
        grouped[row["question_type"]].append(row)
    selected = [
        row for kind in sorted(grouped) for row in rng.sample(grouped[kind], per_type)
    ]
    selected.sort(key=lambda row: row["question_id"])
    corpus = IndexedCorpus(TASK_ROOT / "tests/private/corpus.json")
    identities = {identity for row in selected for identity in row["expected_doc_ids"]}
    ordinals = rng.sample(range(len(corpus)), distractors)
    with corpus.connect() as connection:
        for ordinal in ordinals:
            identities.add(
                connection.execute(
                    "SELECT doc_id FROM records WHERE ordinal=?", (ordinal,)
                ).fetchone()[0]
            )
    records = [corpus[identity] for identity in sorted(identities)]
    private_path = output / "diagnostic-corpus.json"
    private_path.write_text(json.dumps(records) + "\n")
    public_path = output / "development-corpus.json"
    public = json.loads((TASK_ROOT / "environment/data/corpus.json").read_text())[:128]
    public_path.write_text(json.dumps(public) + "\n")
    (output / "selected-cases.json").write_text(json.dumps(selected, indent=2) + "\n")
    provenance = {
        "mode": "local_diagnostic_not_full_benchmark",
        "seed": seed,
        "questions_per_type": per_type,
        "questions": len(selected),
        "corpus_documents": len(records),
        "development_documents": len(public),
        "distractor_draws": distractors,
        "embedding_backend": "pinned Jina checkpoint, torch float32 on Apple MPS",
        "limitations": [
            "Evidence-inclusive subset",
            "Native macOS processes, no Linux UID isolation",
            "Not the CUDA deployment",
        ],
    }
    (output / "scope.json").write_text(json.dumps(provenance, indent=2) + "\n")
    cases = tuple(
        HeldOutCase(
            question_id=row["question_id"],
            question=row["question"],
            reference=row["gold_answer"],
            answer_facts=tuple(row["answer_facts"]),
            question_type=row["question_type"],
            expected_doc_ids=tuple(row["expected_doc_ids"]),
        )
        for row in selected
    )
    return public_path, private_path, cases


def application_environment(
    api_key: str, cache: Path, chroma: dict[str, str]
) -> dict[str, str]:
    """Build the application's explicit environment without judge-only settings.

    Args:
        api_key: Authorized application API key; never serialized in reports.
        cache: Prepopulated tokenizer cache shared by local subprocesses.
        chroma: Endpoint for this phase's fresh database service.

    Returns:
        Child settings using the unchanged production Jina HTTP helper.
    """
    return {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": str(TASK_ROOT / "environment/resources"),
        "ORANGE_OPENAI_API_KEY": api_key,
        "TIKTOKEN_CACHE_DIR": str(cache),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "TOKENIZERS_PARALLELISM": "false",
        **chroma,
    }


def run_oracle(output: Path, public_path: Path, api_key: str, cache: Path) -> Path:
    """Run the unmodified oracle entry point with public development records.

    Args:
        output: Author run directory, containing inputs and logs.
        public_path: Public-only corpus; private questions are not supplied here.
        api_key: Authorized application key.
        cache: Prepopulated tokenizer cache.

    Returns:
        Application workspace produced by oracle(), including its development test.
    """
    staged = output / "staged-solution"
    shutil.copytree(
        TASK_ROOT / "solution", staged, ignore=shutil.ignore_patterns("__pycache__")
    )
    resources = output / "resources.json"
    resources.write_text(
        (TASK_ROOT / "environment/resources/resources.json").read_text()
    )
    config_path = staged / "app/oracle-config.json"
    config = json.loads(config_path.read_text())
    config["resources_path"] = str(resources)
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    app = output / "development-app"
    with chroma_service(output / "development-chroma") as endpoint:
        environment = application_environment(api_key, cache, endpoint)
        environment["HOME"] = str(output)
        with (output / "oracle.log").open("w") as log:
            subprocess.run(
                [
                    sys.executable,
                    str(staged / "oracle.py"),
                    "--app-root",
                    str(app),
                    "--corpus",
                    str(public_path),
                ],
                env=environment,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
    return app


def monitor(context: VerificationContext, stop: threading.Event) -> None:
    """Report locally observable progress while the unchanged verifier runs.

    Args:
        context: Fresh workspace and output paths; no reference text is printed.
        stop: Set after verification to stop this read-only observer.
    """
    previous: tuple[bool, int, int] | None = None
    while not stop.is_set():
        answers = len(list(context.app.inputs.glob("evaluation-answer-*.json")))
        judgments = context.output_dir / "judgments.json"
        try:
            judged = (
                len(json.loads(judgments.read_text())["results"])
                if judgments.exists()
                else 0
            )
        except (OSError, ValueError):
            judged = 0
        current = ((context.app.root / "state/READY").exists(), answers, judged)
        if current != previous:
            print(
                json.dumps(
                    {
                        "index_ready": current[0],
                        "answer_files": answers,
                        "judged": judged,
                        "total": len(context.cases),
                    }
                ),
                flush=True,
            )
            previous = current
        stop.wait(5)


def run_verifier(
    output: Path,
    source: Path,
    corpus: Path,
    cases: tuple[HeldOutCase, ...],
    api_key: str,
    cache: Path,
) -> None:
    """Run all production requirement functions in a fresh local workspace.

    Args:
        output: Author directory where complete reports and raw judgments persist.
        source: Application artifact produced by the preceding oracle run.
        corpus: Declared private diagnostic corpus, never a prebuilt index.
        cases: Trusted private references used only by the verifier.
        api_key: Authorized provider key, passed explicitly to each model boundary.
        cache: Tokenizer files already downloaded by the author.
    """
    app_root = output / "evaluation-app"
    shutil.copytree(source, app_root, ignore=shutil.ignore_patterns("__pycache__"))
    logs = output / "verifier"
    logs.mkdir()
    os.environ["ORANGE_JUDGE_TRACE_PATH"] = str(logs / "judge-traces.jsonl")
    settings = tomllib.loads((TASK_ROOT / "task.toml").read_text())["verifier"]["env"]
    # The judge and its fallback use their own providers' keys, not the
    # assistant's application key.
    transport = ModelTransport(
        JudgeConfig.from_environment(settings),
        api_key=os.environ["ANTHROPIC_API_KEY"],
        fallback_api_key=os.environ["GEMINI_API_KEY"],
    )
    with chroma_service(output / "evaluation-chroma") as endpoint:
        app = ApplicationClient(
            app_root, environment=application_environment(api_key, cache, endpoint)
        )
        context = VerificationContext(
            app,
            corpus,
            cases,
            OnyxJudge(transport, open_corpus(corpus)),
            logs,
            load_scoring_config(settings),
            load_generation_config(settings),
            load_ingestion_timeout(settings),
        )
        stop = threading.Event()
        observer = threading.Thread(target=monitor, args=(context, stop), daemon=True)
        observer.start()
        try:
            result = verify(context)
            write_report(logs, context, result, None)
            print(
                json.dumps({"passed": result.passed, "metrics": dict(result.metrics)}),
                flush=True,
            )
        except Exception as exc:
            write_report(logs, context, None, f"{type(exc).__name__}: {exc}")
            raise
        finally:
            stop.set()
            observer.join(timeout=10)
            transport.close()


def main() -> None:
    """Stage a declared local diagnostic and execute both real entry points."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--questions-per-type", type=int, required=True)
    parser.add_argument("--distractors", type=int, required=True)
    parser.add_argument("--seed", type=int, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    public, corpus, cases = prepare_inputs(
        output, args.questions_per_type, args.distractors, args.seed
    )
    cache = output / "tokenizers"
    os.environ["TIKTOKEN_CACHE_DIR"] = str(cache)
    import tiktoken

    tiktoken.get_encoding("cl100k_base")
    api_key = os.environ["OPENAI_API_KEY"]
    started = time.monotonic()
    source = run_oracle(output, public, api_key, cache)
    print(
        json.dumps({"oracle_completed_seconds": time.monotonic() - started}), flush=True
    )
    run_verifier(output, source, corpus, cases, api_key, cache)


if __name__ == "__main__":
    main()
