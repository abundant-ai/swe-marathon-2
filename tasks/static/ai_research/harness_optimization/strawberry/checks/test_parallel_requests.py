"""Model requests made from several threads of one memory call."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import strawberry_sdk
from test_time_limits import launch, request, store

# About 60 KB per prompt: large enough that an unguarded pipe mixes lines.
PARALLEL_RECALL = """
import threading
answers = {}
def ask(i):
    answers[i] = sdk.complete(f"prompt-{i} " + "x" * 60000)
threads = [threading.Thread(target=ask, args=(i,)) for i in range(COUNT)]
for t in threads: t.start()
for t in threads: t.join()
wrong = [i for i in range(COUNT) if answers.get(i) != f"answer-{i}"]
return MemoryContext(text=f"wrong={wrong}")
"""


class Echo:
    """Stand-in model that names the prompt it answered and counts overlap."""

    def __init__(self, seconds: float) -> None:
        """Answer after a fixed delay so that requests overlap.

        Args:
            seconds: How long each request takes.
        """
        self.seconds = seconds
        self.active = 0
        self.peak = 0
        self.calls = 0
        self._lock = threading.Lock()

    def __call__(self, prompt: str) -> str:
        """Return the answer that belongs to this prompt only."""
        with self._lock:
            self.active += 1
            self.calls += 1
            self.peak = max(self.peak, self.active)
        time.sleep(self.seconds)
        with self._lock:
            self.active -= 1
        return "answer-" + prompt.split(" ", 1)[0].removeprefix("prompt-")


def test_parallel_requests_each_get_their_own_answer(tmp_path: Path) -> None:
    """Run six large requests at once, repeatedly, and lose or swap none.

    Args:
        tmp_path: Holds the threaded submission.
    """
    application = store(tmp_path, PARALLEL_RECALL.replace("COUNT", "6"))
    for _ in range(10):
        model = Echo(0.05)
        result = launch(application, model).recall(request())
        assert result.text == "wrong=[]"
        assert model.calls == 6 and model.peak > 1


def test_requests_beyond_the_published_width_wait_their_turn(tmp_path: Path) -> None:
    """Answer every one of 24 requests, at most the published number at a time.

    Args:
        tmp_path: Holds the threaded submission.
    """
    application = store(tmp_path, PARALLEL_RECALL.replace("COUNT", "24"))
    model = Echo(0.2)
    result = launch(application, model).recall(request())
    assert result.text == "wrong=[]"
    assert model.calls == 24
    assert model.peak == strawberry_sdk.MEMORY_PARALLEL_REQUESTS == 8


def test_request_left_running_does_not_spoil_the_result(tmp_path: Path) -> None:
    """Return the result of a store that abandons a model request in a thread.

    Args:
        tmp_path: Holds the submission that returns without waiting.
    """
    application = store(
        tmp_path,
        "import threading\n"
        "for i in range(4):\n"
        "    threading.Thread(target=sdk.complete, args=('prompt-0 ' + 'x' * 60000,), daemon=True).start()\n"
        "return MemoryContext(text='done')",
    )
    for _ in range(10):
        assert launch(application, Echo(0.3)).recall(request()).text == "done"
