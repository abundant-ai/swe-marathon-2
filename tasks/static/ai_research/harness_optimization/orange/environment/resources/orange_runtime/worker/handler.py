"""Worker bootstrap: load /app/main.py and run one handler."""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import os
import sys
from pathlib import Path

# The interpreter starts without site packages; the runtime lists what to import from.
for location in json.loads(os.environ["ORANGE_RUNTIME_IMPORT_PATHS"]):
    sys.path.append(location)

from pydantic import BaseModel

from orange_runtime.worker.sandbox import restrict_filesystem, restrict_processes


async def invoke(operation: str, payload: object) -> object:
    """Load the application and invoke exactly one public async handler.

    Args:
        operation: ingest, retrieve, or generate.
        payload: Arguments for that handler.

    Returns:
        JSON-compatible typed result.

    Raises:
        TypeError: The function or return value does not meet its public contract.
    """
    module = importlib.import_module("main")
    handler = getattr(module, operation)
    if not inspect.iscoroutinefunction(handler):
        raise TypeError(f"{operation} must be async")
    if operation == "ingest":
        result = await handler(module.IngestEvent.model_validate(payload))
        if result is not None:
            raise TypeError("ingest must return None")
        return None
    if operation == "retrieve":
        result = await handler(**payload)
        model = module.RetrievedItem
    else:
        result = await handler(payload)
        model = module.GeneratedAnswer
    if not isinstance(result, BaseModel) or not isinstance(result, model):
        raise TypeError(f"{operation} must return {model.__name__}")
    return result.model_dump(mode="json")


def main() -> int:
    """Apply this worker's restrictions, run the handler, and write its result.

    Returns:
        Zero for a completed handler; one for a contract or runtime error.
    """
    request = json.loads(sys.stdin.buffer.read())
    root = Path(request["root"])
    scratch = Path(request["scratch"])
    role = request["operation"]
    restrict_filesystem(root, scratch, role, request.get("hidden", ()))
    restrict_processes()
    sys.path.append(str(root))
    for dependency in sorted((root / ".venv/lib").glob("python*/site-packages")):
        sys.path.append(str(dependency))  # Paths only; .pth files are not processed.
    descriptor = int(os.environ.pop("ORANGE_RESULT_FD"))
    try:
        value = asyncio.run(invoke(role, request["payload"]))
        response = {"ok": True, "value": value}
    except Exception as exc:  # noqa: BLE001 - Report any handler failure as a result.
        response = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    with os.fdopen(descriptor, "w") as result_file:
        json.dump(response, result_file, ensure_ascii=False)
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
