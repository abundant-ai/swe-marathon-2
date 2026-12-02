"""Equivalent declarations, author citation accounting, and scoped broker sessions."""

from __future__ import annotations

import ast
import time
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from multihop.limits import EvidenceLimits, inspect_evidence
from orange_broker.sessions import Session
from orange_runtime.errors import ApplicationFailure
from task_paths import TASK_ROOT
from verifier.checks.test_interfaces import test_interfaces as check_interfaces
from verifier.contracts import CandidateFailure, VerificationContext


@pytest.mark.parametrize(
    "declaration",
    [
        "plain",
        "type_alias",
        "annotated",
        "inheritance",
        "typing_extensions",
        "diamond",
        "mixin",
    ],
)
def test_equivalent_public_declarations(tmp_path: Path, declaration: str) -> None:
    """Accept valid Pydantic spellings without executing submitted source.

    Args:
        tmp_path: Isolated source-only application directory.
        declaration: Equivalent form to substitute into the actual public example.
    """
    source = (
        (TASK_ROOT / "instruction.md")
        .read_text()
        .split("```python\n", 1)[1]
        .split("```", 1)[0]
    )
    if declaration == "type_alias":
        source = source.replace(
            "RetrievalMethod: TypeAlias =", "type RetrievalMethod ="
        )
    elif declaration == "typing_extensions":
        source = source.replace(
            "from typing import Literal, TypeAlias",
            "from typing_extensions import Literal, TypeAlias",
        )
    elif declaration == "inheritance":
        source = source.replace(
            "class Passage(BaseModel):", "class PassageFields(BaseModel):"
        )
        source = source.replace(
            "class RetrievedItem(BaseModel):",
            "class Passage(PassageFields):\n    pass\n\n\nclass RetrievedItem(BaseModel):",
        )
    elif declaration == "diamond":
        source = source.replace(
            "class Passage(BaseModel):", "class PassageFields(BaseModel):"
        )
        source = source.replace(
            "class RetrievedItem(BaseModel):",
            "class Left(PassageFields):\n    pass\n\nclass Right(PassageFields):\n    pass\n\nclass Passage(Left, Right):\n    pass\n\nclass RetrievedItem(BaseModel):",
        )
    elif declaration == "mixin":
        source = source.replace("class Passage(BaseModel):", "class PassageFields:\n")
        source = source.replace(
            "class RetrievedItem(BaseModel):",
            "class Passage(PassageFields, BaseModel):\n    pass\n\nclass RetrievedItem(BaseModel):",
        )
    elif declaration == "annotated":
        module = ast.parse(source)
        for node in ast.walk(module):
            if isinstance(node, ast.AnnAssign) and isinstance(node.value, ast.Call):
                node.annotation = ast.Subscript(
                    value=ast.Name(id="Annotated", ctx=ast.Load()),
                    slice=ast.Tuple(elts=[node.annotation, node.value], ctx=ast.Load()),
                    ctx=ast.Load(),
                )
                node.value = None
        source = "from typing import Annotated\n" + ast.unparse(module)
    (tmp_path / "main.py").write_text(source)
    context = cast(
        VerificationContext, SimpleNamespace(app=SimpleNamespace(root=tmp_path))
    )
    assert check_interfaces(context).status == "passed"


def test_equivalent_syntax_still_rejects_wrong_descriptions(tmp_path: Path) -> None:
    """Do not relax exact field descriptions while accepting different syntax.

    Args:
        tmp_path: Isolated source directory.
    """
    source = (
        (TASK_ROOT / "instruction.md")
        .read_text()
        .split("```python\n", 1)[1]
        .split("```", 1)[0]
    )
    source = source.replace("Answer to the user's question.", "Something else.")
    (tmp_path / "main.py").write_text(source)
    context = cast(
        VerificationContext, SimpleNamespace(app=SimpleNamespace(root=tmp_path))
    )
    with pytest.raises(CandidateFailure, match="description"):
        check_interfaces(context)


def test_evidence_counts_entries_and_deduplicates_originals() -> None:
    """Count each candidate-cited original once, including valid nongold sources."""
    limits = EvidenceLimits(citation_entries=2, source_documents=1)
    documents = {"alternative": {"title": "abc", "content": "éé"}}
    answer = {
        "answer": "éé",
        "citations": [{"doc_id": "alternative", "quote": "éé"}] * 2,
    }
    usage = inspect_evidence(answer, documents, limits)
    assert not usage.violations
    assert usage.counts == {"citation_entries": 2, "source_documents": 1}
    # Answer and quotation length are not limited.
    answer["answer"] = "x" * 1_000_000
    answer["citations"][0] = {"doc_id": "alternative", "quote": "é" * 500_000}
    assert not inspect_evidence(answer, documents, limits).violations
    answer["citations"].append({"doc_id": "missing", "quote": "x"})
    violations = inspect_evidence(answer, documents, EvidenceLimits(3, 2)).violations
    assert violations == ("Unknown source document: missing",)


def test_oversized_citation_array_never_expands_documents() -> None:
    """Reject citation amplification before any source fetch occurs."""

    class Unreadable(dict):
        """Mapping that detects an unnecessary original-document lookup."""

        def get(self, key: str, default: object = None) -> object:
            """Fail if called before the citation-entry limit is enforced.

            Args:
                key: Unexpected lookup identity.
                default: Unused mapping default.
            """
            raise AssertionError("Originals must not be loaded")

    answer = {"answer": "x", "citations": [{"doc_id": "d", "quote": "x"}] * 1000}
    result = inspect_evidence(
        answer, Unreadable(), EvidenceLimits(citation_entries=64, source_documents=20)
    )
    assert "citation_entries exceeds 64" in result.violations


def test_capability_rejects_wrong_worker_replay_and_cross_question() -> None:
    """Bind retrieval capability use to its kernel identity and active parent."""
    parent = Session(30000, time.monotonic() + 10, "cli")
    session = Session(20000, time.monotonic() + 10, "generate", parent=parent)
    with pytest.raises(ApplicationFailure, match="wrong-worker"):
        session.authorize(20001, "wrong-worker", "retrieve")
    with pytest.raises(ApplicationFailure, match="Wrong operation"):
        session.authorize(20000, "wrong-role", "ingest")
    session.authorize(20000, "once", "retrieve")
    with pytest.raises(ApplicationFailure, match="replayed"):
        session.authorize(20000, "once", "retrieve")
    parent.active = False
    with pytest.raises(ApplicationFailure, match="Parent"):
        session.authorize(20000, "after-close", "retrieve")


def test_expired_capability_cannot_record_a_new_dispatch() -> None:
    """An old request cannot become evidence for a later question."""
    session = Session(20000, time.monotonic() - 1, "generate")
    with pytest.raises(ApplicationFailure, match="Expired"):
        session.authorize(20000, "late", "retrieve")
    assert not session.events


@pytest.mark.parametrize("field", ["citation_entries", "source_documents"])
def test_each_public_limit_accepts_boundary_and_rejects_one_over(field: str) -> None:
    """Keep each published allowance inclusive while rejecting the next item.

    Args:
        field: Evidence dimension isolated from all other sufficiently large limits.
    """
    from dataclasses import replace

    documents = {
        "a": {"title": "A", "content": "é"},
        "b": {"title": "B", "content": "é"},
    }
    answer = {
        "answer": "é",
        "citations": [{"doc_id": "a", "quote": "é"}, {"doc_id": "b", "quote": "é"}],
    }
    generous = EvidenceLimits(100, 100)
    count = inspect_evidence(answer, documents, generous).counts[field]
    assert not inspect_evidence(
        answer, documents, replace(generous, **{field: count})
    ).violations
    assert any(
        issue.startswith(field)
        for issue in inspect_evidence(
            answer, documents, replace(generous, **{field: count - 1})
        ).violations
    )


def test_every_worker_identity_has_an_account_in_both_images() -> None:
    """Keep the Dockerfiles' account loop in step with the broker's worker IDs.

    PyTorch looks up the current user while starting the embedding server; with
    no /etc/passwd entry for 10003 it crashed and took the whole runtime down.
    """
    import re

    from orange_broker.startup import worker_uids

    for dockerfile in ("environment/Dockerfile", "tests/Dockerfile"):
        text = (TASK_ROOT / dockerfile).read_text()
        loop = re.search(r"RUN for uid in ([^;]*?); do", text)
        assert loop, f"{dockerfile} creates no worker accounts"
        created: set[int] = set()
        for token in re.findall(r"\$\(seq (\d+) (\d+)\)|(\d+)", loop.group(1)):
            first, last, single = token
            created |= set(range(int(first), int(last) + 1)) if first else {int(single)}
        assert set(worker_uids(50)) <= created, dockerfile
        assert "|| exit 1" in text[loop.start() : text.index("done", loop.start())], (
            dockerfile
        )


def test_broker_refuses_to_start_when_a_worker_account_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Name the missing identity at startup instead of crashing inside a worker.

    Args:
        monkeypatch: Replace the account lookup for this test only.
    """
    from orange_broker import startup

    def lookup(uid: int) -> object:
        """Report an account for every ID except the embedding server's.

        Args:
            uid: Numeric user ID being checked.

        Returns:
            A placeholder account record.

        Raises:
            KeyError: For user ID 10003, as on an image without its account.
        """
        if uid == 10003:
            raise KeyError(uid)
        return object()

    monkeypatch.setattr(startup.pwd, "getpwuid", lookup)
    with pytest.raises(RuntimeError, match="10003"):
        startup.require_worker_accounts(2)
    assert startup.worker_uids(2) == (10002, 10003, 10004, 20000, 20001, 30000, 30001)


def test_client_waits_for_a_runtime_that_is_still_starting() -> None:
    """Connect once the socket appears instead of failing the first command.

    Harbor starts the agent as soon as the container is up, while the runtime is
    still loading its embedding server; the first CLI call used to fail with
    FileNotFoundError because the socket did not exist yet.
    """
    import socket
    import tempfile
    import threading

    from orange_runtime.client import connect_when_ready
    from orange_runtime.errors import InfrastructureFailure

    directory = tempfile.mkdtemp(prefix="orange-", dir="/tmp")
    path = f"{directory}/service.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)

    def start_late() -> None:
        """Create the listening socket after the client has begun waiting."""
        time.sleep(1.0)
        listener.bind(path)
        listener.listen(1)

    thread = threading.Thread(target=start_late)
    started = time.monotonic()
    thread.start()
    try:
        with connect_when_ready(path, timeout=5, wait_sec=10) as connection:
            assert connection.getpeername() == path
        assert time.monotonic() - started >= 1.0
    finally:
        thread.join()
        listener.close()
    with pytest.raises(
        InfrastructureFailure, match="did not accept a connection within 1 seconds"
    ):
        connect_when_ready(f"{directory}/absent.sock", timeout=5, wait_sec=1)
