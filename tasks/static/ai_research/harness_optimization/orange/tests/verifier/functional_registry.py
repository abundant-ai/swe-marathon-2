"""Functional acceptance registry, independent of model-provider dependencies."""

from verifier.checks import (
    test_cli as cli,
)
from verifier.checks import test_deliverables as deliverables
from verifier.checks import (
    test_interfaces as interfaces,
)
from verifier.checks import test_progress as progress
from verifier.checks import test_retrieval as retrieval
from verifier.checks import test_storage as storage
from verifier.contracts import RegisteredCheck

FUNCTIONAL_CHECKS = (
    # Inspect the original full refresh before any mini-corpus overwrites state.
    # Answer-quality failure is not a prerequisite failure for persistence.
    RegisteredCheck("full_corpus_persistence", storage.test_full_corpus_persistence),
    RegisteredCheck("interfaces", interfaces.test_interfaces),
    RegisteredCheck("development_artifacts", deliverables.test_development_artifacts),
    RegisteredCheck("cli_help", cli.test_cli_help),
    RegisteredCheck("answer_before_ingestion", cli.test_answer_before_ingestion),
    RegisteredCheck("cli_file", cli.test_cli_file),
    RegisteredCheck("cli_entry_point", cli.test_cli_entry_point),
    RegisteredCheck(
        "ingestion_and_persistence", storage.test_ingestion_and_persistence
    ),
    RegisteredCheck("duplicate_documents", storage.test_duplicate_documents),
    RegisteredCheck("refresh_replaces_index", storage.test_refresh_replaces_index),
    RegisteredCheck("required_call_paths", cli.test_required_call_paths),
    RegisteredCheck("cli_question_files", cli.test_cli_question_files),
    RegisteredCheck("cli_stdin", cli.test_cli_stdin),
    RegisteredCheck("retrieval_bm25_behavior", retrieval.test_bm25_behavior),
    RegisteredCheck("retrieval_embed_behavior", retrieval.test_embed_behavior),
    RegisteredCheck("retrieval_hybrid_behavior", retrieval.test_hybrid_behavior),
    RegisteredCheck("progress_file", progress.test_progress_file),
)
