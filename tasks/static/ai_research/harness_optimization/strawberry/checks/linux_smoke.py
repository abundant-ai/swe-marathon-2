"""Disposable offline container exercise; execute with the harness's Python on stdin."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, "/tests")
from sessions.assistant import Terra
from sessions.worker import Worker
from strawberry_sdk import Message, RecallRequest
from verifier import grading, judging
from verifier.contract import STEPS, sandbox_contract
from verifier.isolation import fresh_scratch, provision
from verifier.run import run_panel
from verifier.test_accuracy import test_accuracy

Json = dict[str, Any]


class ControlledAssistant(Terra):
    """Process the same scripts and application worlds without making model calls."""

    def __init__(self, meter: Path) -> None:
        """Retain only this visit's local evidence directory."""
        self.meter = meter

    def complete(self, prompt: str) -> str:
        """Return an empty stub so offline smoke runs exercise fallback behavior.

        Args:
            prompt: Optional memory-model prompt sent by the reference store.
        Returns:
            Empty string, triggering the store's deterministic excerpt fallback.
        """
        return ""

    def answer(
        self, dialogue: list[Json], context: str, apps: Any, timestamp: datetime
    ) -> tuple[str, list[Message]]:
        """Record a deterministic reply after the worker has returned its context."""
        return "- Retained information: unknown.", []


def controlled_judge(
    kind: str, items: Json, context: Json, trace: Path | None = None
) -> list[Json]:
    """Return explicit zero evidence ratings to exercise all deterministic scoring."""
    return [
        {"id": key, "score": 0, "target": True, "reason": "Controlled local judgment."}
        for key in items
    ]


# A store that uses ordinary Python inside the sandbox and reports what worked.
PROBE = """
import asyncio, json, os, socket, subprocess, sys, tempfile, threading
from concurrent.futures import ProcessPoolExecutor
import strawberry_sdk as sdk
from strawberry_sdk import MemoryContext

class MemoryStore:
    def __init__(self, state_dir):
        self.state = state_dir
    def observe(self, batch):
        return None
    def recall(self, request):
        out = {}
        async def twice(x):
            await asyncio.sleep(0.01)
            return await asyncio.to_thread(lambda: x * 2)
        out["asyncio"] = asyncio.run(twice(21))
        out["tmpdir"] = tempfile.gettempdir()
        out["home"] = os.path.expanduser("~")
        out["left_from_last_call"] = sorted(os.listdir(tempfile.gettempdir()))
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".probe") as f:
            f.write("x")
        with tempfile.TemporaryDirectory() as d:
            out["temporary_directory"] = os.path.isdir(d)
        answers = {}
        def ask(i):
            answers[i] = sdk.complete(f"prompt-{i} " + "x" * 60000)
        threads = [threading.Thread(target=ask, args=(i,)) for i in range(6)]
        for t in threads: t.start()
        for t in threads: t.join()
        out["wrong_answers"] = [i for i in range(6) if answers.get(i) != f"answer-{i}"]
        # A child started by the previous call and left running must be gone.
        marker = os.path.join(str(self.state), "child.pid")
        if os.path.exists(marker):
            try:
                os.kill(int(open(marker).read()), 0)
                out["child_left_running_survived"] = True
            except ProcessLookupError:
                out["child_left_running_survived"] = False
        sleeper = subprocess.Popen(["sleep", "300"])
        with open(marker, "w") as f:
            f.write(str(sleeper.pid))
        def fork_once():
            child = os.fork()
            if child == 0:
                os._exit(0)
            os.waitpid(child, 0)
        def in_child(code):
            subprocess.run([sys.executable, "-c", code], check=True, capture_output=True)
        def pool():
            with ProcessPoolExecutor(2) as workers:
                assert list(workers.map(abs, [-1, -2])) == [1, 2]
        def tools():
            for tool in ("git", "rg"):
                subprocess.run([tool, "--version"], check=True, capture_output=True)
            subprocess.run(
                ["python3", "-c", "import strawberry_sdk, pydantic, tiktoken"],
                check=True,
                capture_output=True,
            )
        for name, action in (
            # Ordinary process work, which must be available.
            ("subprocess", lambda: subprocess.run(["/bin/true"], check=True)),
            ("fork", fork_once),
            ("unix_socket", lambda: socket.socket(socket.AF_UNIX).close()),
            ("tools", tools),
            ("process_pool", pool),
            ("devnull", lambda: subprocess.run(["/bin/true"], stdout=subprocess.DEVNULL, check=True)),
            # Ways out, which must stay closed.
            ("socket", lambda: socket.socket()),
            ("network_pair", lambda: socket.socketpair(socket.AF_INET)),
            ("child_new_session", lambda: in_child("import os; os.setsid()")),
            ("child_leaves_group", lambda: in_child("import os; os.setpgid(0, 0)")),
            ("child_network_socket", lambda: in_child("import socket; socket.socket()")),
            ("namespace", lambda: os.unshare(os.CLONE_NEWUSER)),
            ("private_data", lambda: os.listdir("/tests")),
            ("other_people_state", lambda: os.listdir("/state")),
        ):
            try:
                action()
                out[name] = "allowed"
            except Exception as error:
                out[name] = type(error).__name__
        handles = []
        try:
            for _ in range(6000):
                handles.append(open(__file__))
        except OSError:
            pass
        out["files_open_at_once"] = len(handles)
        # A legal prompt (under 16,384 tokens) of about 600 KB on one line.
        out["long_line"] = len(sdk.complete("prompt-9 " + " " * 600000))
        return MemoryContext(text=json.dumps(out))
"""


def probe_sandbox(jail: Path) -> Json:
    """Run ordinary-Python operations inside the real sandbox, twice.

    Args:
        jail: Worker root. Its submitted memory.py is replaced by the probe.
    Returns:
        The second call's report: asyncio, temporary files, parallel model
        requests, child processes, and the operations that must stay blocked.
    """
    package = Path("/tmp/probe/strawberry")
    package.mkdir(parents=True, exist_ok=True)
    (package / "memory.py").write_text(PROBE)
    provision(package, jail)
    uid = 61001

    def echo(prompt: str) -> str:
        """Name the prompt that was answered."""
        return "answer-" + prompt.split(" ", 1)[0].removeprefix("prompt-")

    worker = Worker(
        ["/usr/local/bin/launch-strawberry-worker", str(jail), str(uid)],
        "/app",
        f"/state/{uid}",
        echo,
        environment={"TMPDIR": f"/tmp/{uid}", "HOME": f"/tmp/{uid}"},
        prepare=lambda: fresh_scratch(jail, uid),
    )
    stamp = datetime.fromisoformat("2026-01-05T10:00:00+00:00")
    ask = RecallRequest(
        user_id="u",
        session_id="s",
        timestamp=stamp,
        query="What changed?",
        messages=[Message(role="user", content="What changed?", timestamp=stamp)],
        token_budget=4096,
    )
    worker.recall(ask)
    return json.loads(worker.recall(ask).text)


if __name__ == "__main__":
    # Match tests/test.sh, which runs the verifier under umask 077.
    os.umask(0o077)
    jail = Path("/opt/worker-root")
    data = Path("/tests/private")
    code = Path("/app/strawberry")
    out = Path("/logs/verifier/offline")
    provision(code, jail)
    # The reference store follows the contract in the real sandbox, and the
    # check leaves no state behind for the visits.
    contract = sandbox_contract(jail, out / "contract", ControlledAssistant)
    assert contract["passed"], contract
    assert [(s["step"], s["outcome"]) for s in contract["steps"]] == [
        (name, "passed") for name in STEPS
    ]
    assert not (jail / "state" / "61000").exists()
    print(json.dumps({"contract": contract}))
    with (
        patch.object(grading, "assess", controlled_judge),
        patch.object(judging, "assess", controlled_judge),
    ):
        rows = run_panel(data, code, out, jail, assistant_factory=ControlledAssistant)
    report = test_accuracy(rows, json.loads((data / "panel.json").read_text()))
    assert report["eligible"] == 96 and len(rows) == 100
    assert all(not row.get("candidate_failure") for row in rows)
    visits = [out / row["user"] / row["visit"] for row in rows]
    actual_turns = sum(
        1
        for visit in visits
        for line in (visit / "transcript.jsonl").read_text().splitlines()
        if json.loads(line)["role"] == "user"
    )
    assert actual_turns == 484 and all(
        (visit / "world.sqlite").is_file() for visit in visits
    )
    # A retry with the same identity reuses the committed reviews and state.
    with patch.object(
        ControlledAssistant,
        "answer",
        side_effect=AssertionError("Re-execution on resume"),
    ):
        assert (
            len(run_panel(data, code, out, jail, assistant_factory=ControlledAssistant))
            == 100
        )
    sandbox = probe_sandbox(jail)
    assert sandbox["asyncio"] == 42 and sandbox["temporary_directory"]
    assert sandbox["tmpdir"] == sandbox["home"] == "/tmp/61001"
    # Temporary files do not carry over from one call to the next.
    assert sandbox["left_from_last_call"] == []
    assert sandbox["wrong_answers"] == [] and sandbox["long_line"] == len("answer-9")
    # Child processes, Unix sockets and the development image's tools work.
    for available in (
        "subprocess",
        "fork",
        "unix_socket",
        "tools",
        "process_pool",
        "devnull",
    ):
        assert sandbox[available] == "allowed", (available, sandbox[available])
    # The network, leaving the process group, namespaces, the private data and
    # other people's state stay closed, also from a child process.
    for closed in (
        "socket",
        "network_pair",
        "child_new_session",
        "child_leaves_group",
        "child_network_socket",
        "namespace",
        "private_data",
        "other_people_state",
    ):
        assert sandbox[closed] != "allowed", closed
    # The first call left a child running; it was ended with that call.
    assert sandbox["child_left_running_survived"] is False
    print(json.dumps({"sandbox": sandbox}))
    print(
        json.dumps(
            {
                "controlled": True,
                "reward": report["reward"],
                "eligible": report["eligible"],
                "sessions_run": len(rows),
                "scripted_user_turns": actual_turns,
                "workers": 4,
                "resumed": True,
            }
        )
    )
