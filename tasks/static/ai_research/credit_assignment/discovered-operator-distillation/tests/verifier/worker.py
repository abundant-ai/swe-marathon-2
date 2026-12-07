"""Host process for the rules of a ``rule_discovery`` package.

Started as ``python -I -B worker.py <library> <app> <read_fd> <write_fd> <address_bytes> <cpu>``.
It caps its own address space, pins itself to one core when ``cpu`` is not
negative, puts ``library`` (which holds ``rulelab``) and then ``app`` on the
import path, and serves requests over two pipes. Messages are length-prefixed
NumPy ``.npz`` archives with a JSON header under the key ``meta``; nothing is
unpickled.

Requests:
- ``load``: import ``rule_discovery`` and call its three factories. The two
  closed-form operators are returned as ``Rule.to_dict()`` descriptions.
- ``targets``: call the learned rule's ``targets`` on the step inputs sent and
  return ``G`` and ``w``. The header reports whether the call evaluated a
  ``rulelab.symbolic.Rule`` equal to one of the two operators.
"""

from __future__ import annotations

import io
import json
import os
import resource
import struct
import sys
import traceback

import numpy as np


def read_message(stream: io.BufferedReader) -> tuple[dict, dict[str, np.ndarray]] | None:
    """Read one framed message; ``None`` at end of stream."""
    head = stream.read(8)
    if len(head) < 8:
        return None
    (size,) = struct.unpack("<Q", head)
    with np.load(io.BytesIO(stream.read(size)), allow_pickle=False) as archive:
        arrays = {k: archive[k] for k in archive.files}
    return json.loads(bytes(arrays.pop("meta")).decode("utf-8")), arrays


def write_message(stream: io.BufferedWriter, meta: dict, arrays: dict[str, np.ndarray]) -> None:
    """Write one framed message."""
    buffer = io.BytesIO()
    np.savez(buffer, meta=np.frombuffer(json.dumps(meta).encode("utf-8"), dtype=np.uint8), **arrays)
    payload = buffer.getvalue()
    stream.write(struct.pack("<Q", len(payload)) + payload)
    stream.flush()


def _describe(factory_name: str, module: object, rule_type: type) -> dict:
    """Call one operator factory; return its description or the error."""
    try:
        rule = getattr(module, factory_name)()
        if not isinstance(rule, rule_type):
            return {"error": f"{factory_name}() returned {type(rule).__name__}, not rulelab.symbolic.Rule"}
        return {"rule": rule.to_dict()}
    except BaseException:  # noqa: BLE001 - report any failure of the factory
        return {"error": traceback.format_exc(limit=6)[-3000:]}


def main() -> int:
    """Serve requests until the input stream closes."""
    library, app, read_fd, write_fd = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    address, cpu = int(sys.argv[5]), int(sys.argv[6])
    resource.setrlimit(resource.RLIMIT_AS, (address, address))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if cpu >= 0:
        os.sched_setaffinity(0, {cpu})
    sys.path[:0] = [library, app]
    reader = os.fdopen(read_fd, "rb")
    writer = os.fdopen(write_fd, "wb")
    from rulelab import symbolic
    from rulelab.types import StepInputs

    seen: list[dict] = []
    original = symbolic.Rule.targets

    def recording(self: symbolic.Rule, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
        seen.append(self.to_dict())
        return original(self, steps)

    symbolic.Rule.targets = recording  # type: ignore[method-assign]
    learned, operators = None, []
    while True:
        message = read_message(reader)
        if message is None:
            return 0
        meta, arrays = message
        try:
            if meta.get("op") == "load":
                import rule_discovery
                faithful = _describe("faithful_operator", rule_discovery, symbolic.Rule)
                safe = _describe("safe_operator", rule_discovery, symbolic.Rule)
                operators = [d["rule"] for d in (faithful, safe) if "rule" in d]
                try:
                    learned = rule_discovery.make_learned_rule()
                    if not callable(getattr(learned, "targets", None)):
                        raise TypeError("make_learned_rule() must return an object with a targets method")
                    learned_info = {"type": type(learned).__name__}
                except BaseException:  # noqa: BLE001
                    learned, learned_info = None, {"error": traceback.format_exc(limit=6)[-3000:]}
                write_message(writer, {"ok": True, "faithful": faithful, "safe": safe, "learned": learned_info}, {})
            elif meta.get("op") == "targets":
                if learned is None:
                    raise RuntimeError("the learned rule is not loaded")
                steps = StepInputs.from_arrays(arrays)
                seen.clear()
                G, w = learned.targets(steps)
                if not isinstance(G, np.ndarray) or not isinstance(w, np.ndarray):
                    raise TypeError("targets must return two NumPy arrays")
                if G.dtype.kind not in "fiu" or w.dtype.kind not in "fiu":
                    raise TypeError("targets must return numeric arrays")
                uses = any(d in operators for d in seen)
                write_message(writer, {"ok": True, "uses_operator": uses},
                              {"G": np.asarray(G, dtype=np.float64), "w": np.asarray(w, dtype=np.float64)})
            else:
                write_message(writer, {"ok": False, "error": "unknown request"}, {})
        except BaseException:  # noqa: BLE001 - report the rule's failure and keep serving
            write_message(writer, {"ok": False, "error": traceback.format_exc(limit=8)[-4000:]}, {})


if __name__ == "__main__":
    raise SystemExit(main())
