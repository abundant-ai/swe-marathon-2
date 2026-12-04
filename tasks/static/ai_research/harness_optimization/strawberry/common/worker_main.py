"""Child-side protocol. The protected launcher enters the user jail first."""

import importlib
import itertools
import json
import os
import queue
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import strawberry_sdk as sdk
from process_rules import restrict_processes


def incoming_lines() -> Iterator[bytes]:
    """Yield whole lines from the trusted parent, reading the pipe directly.

    Reading the descriptor, not sys.stdin, keeps the reply reader free of the
    interpreter's own stream locks while it waits.
    """
    held = bytearray()
    while chunk := os.read(0, 65536):
        held.extend(chunk)
        while (cut := held.find(b"\n")) >= 0:
            yield bytes(held[:cut])
            del held[: cut + 1]


def main() -> None:
    """Load the submitted memory only after establishing a private protocol stream.

    Reads one operation from the trusted parent and emits a typed result. Model
    requests are relayed over the same pipe, without exposing credentials. They
    may come from several threads at once: each carries a number, one line is
    written at a time, and one reader hands every reply to the thread that
    asked for it.
    """
    if sys.platform == "linux":
        # Child processes are allowed; leaving the process group, namespaces
        # and non-Unix sockets are not. A failure here stops the start-up
        # before the ready line, so no store code runs without the rules.
        restrict_processes("unix")
    wire = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
    print(json.dumps({"ready": True}), file=wire)
    incoming = incoming_lines()
    request = json.loads(next(incoming))
    sending = threading.Lock()
    waiting: dict[int, queue.SimpleQueue[dict[str, Any]]] = {}
    numbers = itertools.count(1)

    def deliver() -> None:
        """Hand each numbered reply to its caller; release everyone if the pipe closes."""
        for line in incoming:
            reply = json.loads(line)
            slot = waiting.pop(reply.get("id"), None)
            if slot is not None:
                slot.put(reply)
        for slot in list(waiting.values()):
            slot.put({"error": "The model gateway closed"})

    def complete(prompt: str) -> str:
        """Relay one optional model request to the trusted parent, which records its usage."""
        slot: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        with sending:
            number = next(numbers)
            line = json.dumps({"model": prompt, "id": number})
            waiting[number] = slot
            wire.write(line + "\n")
        reply = slot.get()
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply["text"]

    threading.Thread(target=deliver, daemon=True).start()
    sdk._gateway = complete
    sys.path.insert(0, request["application"])
    module = importlib.import_module("strawberry.memory")
    store = module.MemoryStore(Path(request["state"]))
    value: Any = None
    if request["operation"] == "observe":
        value = store.observe(sdk.ObservationBatch.model_validate(request["payload"]))
        if value is not None:
            raise TypeError("observe must return None")
    else:
        result = store.recall(sdk.RecallRequest.model_validate(request["payload"]))
        if not isinstance(result, sdk.MemoryContext):
            raise TypeError("recall must return MemoryContext")
        value = result.model_dump(mode="json")
    with sending:
        # A thread the store left running must not write into the result line.
        wire.write(json.dumps({"result": value}) + "\n")


if __name__ == "__main__":
    main()
