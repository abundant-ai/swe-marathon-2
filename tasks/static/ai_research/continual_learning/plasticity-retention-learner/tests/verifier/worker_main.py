"""Runs one learner in its own process and serves requests from a pipe."""

from __future__ import annotations

import dataclasses
import importlib
import json
import os
import struct
import sys
import time
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np
import torch
from plasticity_retention_runtime import StreamSpec


def read_exact(stream: BinaryIO, count: int) -> bytes:
    """Read exactly count bytes, or raise EOFError when the pipe closes."""
    data = stream.read(count)
    if data is None or len(data) != count:
        raise EOFError
    return data


def read_request(stream: BinaryIO) -> tuple[dict[str, Any], list[bytes]]:
    """Read one request: a length-prefixed JSON header and its byte payloads."""
    (size,) = struct.unpack("<I", read_exact(stream, 4))
    header = json.loads(read_exact(stream, size))
    return header, [read_exact(stream, length) for length in header.get("payloads", [])]


def make_spec(fields: dict[str, Any]) -> StreamSpec:
    """Rebuild a StreamSpec from its JSON form."""
    names = {f.name for f in dataclasses.fields(StreamSpec)}
    values = {key: value for key, value in fields.items() if key in names}
    for key in ("input_shape", "hidden_sizes", "conv_channels"):
        values[key] = tuple(values[key])
    return StreamSpec(**values)


def start_trace(root: str) -> list[list[Any]]:
    """Record each line of the learner's package the first time it runs.

    Every line reports once and is then switched off, so a stream runs at
    its usual speed.

    Args:
        root: Folder of the package, ending in a path separator.

    Returns:
        A list that receives one [path inside the package, line number] pair
        for every line that has run since the list was last emptied.
    """
    fresh: list[list[Any]] = []
    monitoring = sys.monitoring

    def line(code: Any, number: int) -> Any:
        name = code.co_filename
        if name.startswith(root):
            fresh.append([name[len(root) :], number])
        return monitoring.DISABLE

    monitoring.use_tool_id(monitoring.COVERAGE_ID, "executed-lines")
    monitoring.register_callback(monitoring.COVERAGE_ID, monitoring.events.LINE, line)
    monitoring.set_events(monitoring.COVERAGE_ID, monitoring.events.LINE)
    return fresh


def serve(
    requests: BinaryIO, replies: BinaryIO, package: str, ran: list[list[Any]]
) -> None:
    """Create or restore a learner, then apply requests until told to exit.

    Args:
        requests: Pipe carrying requests.
        replies: Pipe receiving one JSON line per request, followed by the
            raw bytes of the scores when the request was a prediction.
        package: Importable name of the module that exports Learner.
        ran: The list start_trace returned. Each reply carries the lines of
            the package that ran for the first time since the reply before.
    """
    learner: Any = None
    spec: StreamSpec | None = None
    while True:
        header, payloads = read_request(requests)
        started = time.perf_counter()
        operation = header["op"]
        reply: dict[str, Any] = {"ok": True}
        scores = b""
        try:
            if operation == "exit":
                return
            if operation == "ready":
                # Start the GPU before any timed request arrives.
                if torch.cuda.is_available():
                    torch.zeros(1, device="cuda")
                    torch.cuda.synchronize()
                reply["ran"] = ran[:]
                ran.clear()
                replies.write((json.dumps(reply) + "\n").encode())
                replies.flush()
                continue
            if operation in ("create", "load"):
                spec = make_spec(header["spec"])
                learner_class = importlib.import_module(package).Learner
                if operation == "create":
                    learner = learner_class(spec, header["seed"])
                else:
                    learner = learner_class.load(Path(header["path"]), spec)
                if spec.device.startswith("cuda"):
                    torch.cuda.synchronize()
            elif operation == "observe":
                shape = tuple(header["shape"])
                inputs = torch.from_numpy(
                    np.frombuffer(payloads[0], dtype=np.float32).reshape(shape).copy()
                ).to(spec.device)
                labels = torch.from_numpy(
                    np.frombuffer(payloads[1], dtype=np.int64).copy()
                ).to(spec.device)
                learner.observe(inputs, labels)
                if spec.device.startswith("cuda"):
                    torch.cuda.synchronize()
            elif operation == "predict":
                shape = tuple(header["shape"])
                inputs = torch.from_numpy(
                    np.frombuffer(payloads[0], dtype=np.float32).reshape(shape).copy()
                ).to(spec.device)
                with torch.no_grad():
                    predicted = learner.predict(inputs)
                if spec.device.startswith("cuda"):
                    torch.cuda.synchronize()
                predicted = predicted.detach().float().cpu()
                reply["shape"] = list(predicted.shape)
                scores = predicted.numpy().tobytes()
                reply["payload"] = len(scores)
            elif operation == "parameters":
                modules = [
                    value
                    for value in [learner, *vars(learner).values()]
                    if isinstance(value, torch.nn.Module)
                ]
                reply["shapes"] = sorted(
                    {tuple(p.shape) for module in modules for p in module.parameters()}
                )
            elif operation == "save":
                if spec is not None and spec.device.startswith("cuda"):
                    torch.cuda.synchronize()
                learner.save(Path(header["path"]))
            else:
                raise ValueError(f"Unknown request: {operation}")
        except Exception as error:  # noqa: BLE001 - reported to the caller, whatever its type
            reply = {"ok": False, "error": f"{type(error).__name__}: {error}"[:1000]}
            scores = b""
        reply["ran"] = ran[:]
        ran.clear()
        # Reported for the record of where the time went; the time that
        # counts is taken by the process that sent the request.
        reply["spent"] = time.perf_counter() - started
        replies.write((json.dumps(reply) + "\n").encode() + scores)
        replies.flush()


def main() -> int:
    """Reserve the reply pipe, send the learner's own printing to stderr, and serve."""
    replies = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    # Two processes given the same file and batches should take the same
    # steps, so operations with a deterministic form use it.
    torch.backends.cudnn.deterministic = True
    torch.use_deterministic_algorithms(True, warn_only=True)
    sys.path.insert(0, sys.argv[1])
    ran = start_trace(os.path.join(sys.argv[1], sys.argv[2], ""))
    serve(sys.stdin.buffer, replies, sys.argv[2], ran)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
