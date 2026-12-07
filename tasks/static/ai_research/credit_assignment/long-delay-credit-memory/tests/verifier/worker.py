"""Sandboxed worker: imports the submitted ``delay_agent``, trains it against a proxied environment, serves its policy.

Runs as an unprivileged user with the submission and a reduced ``delay_lab``
(``types`` and ``references`` only) on its path. It talks to the verifier only
through frames on stdin and stdout (``protocol``); the agent's own prints go
to stderr. Commands:

* ``probe``: import ``delay_agent`` and report whether ``train`` is callable.
* ``train``: build the ``TaskSpec`` sent, call ``train(spec, env, seed)``, keep the policy.
* ``reset`` / ``step``: run the kept policy; ``step`` replies with actions, values, and the call's duration.
* ``exit``.

This file is self-contained so it can be copied next to the reduced library.
"""

from __future__ import annotations

import io
import json
import os
import struct
import sys
import time
import traceback

import numpy as np

_IN = sys.stdin.buffer
_OUT = sys.stdout.buffer
sys.stdout = sys.stderr  # anything the agent prints goes to stderr, never into the frame stream


def _send(header, arrays=None):
    head = json.dumps(header).encode()
    body = b""
    if arrays:
        buffer = io.BytesIO()
        np.savez(buffer, **{k: np.ascontiguousarray(v) for k, v in arrays.items()})
        body = buffer.getvalue()
    _OUT.write(struct.pack("<II", len(head), len(body)) + head + body)
    _OUT.flush()


def _read(n):
    data = b""
    while len(data) < n:
        chunk = _IN.read(n - len(data))
        if not chunk:
            raise SystemExit(0)
        data += chunk
    return data


def _receive():
    head_len, body_len = struct.unpack("<II", _read(8))
    header = json.loads(_read(head_len))
    arrays = {}
    if body_len:
        with np.load(io.BytesIO(_read(body_len)), allow_pickle=False) as data:
            arrays = {k: data[k] for k in data.files}
    return header, arrays


class ProxyEnv:
    """The ``VecEnv`` handed to the agent; every call goes to the verifier."""

    def __init__(self, num_envs, budget_error):
        self.num_envs = num_envs
        self._budget_error = budget_error

    def reset(self):
        _send({"op": "reset"})
        header, arrays = _receive()
        return arrays["obs"]

    def step(self, actions):
        _send({"op": "step"}, {"actions": np.asarray(actions)})
        header, arrays = _receive()
        if header.get("error") == "budget":
            raise self._budget_error(header.get("message", "episode budget used"))
        if header.get("error"):
            raise ValueError(header["error"])
        return arrays["obs"], arrays["rewards"], arrays["dones"]


def main():
    policy = None
    while True:
        header, arrays = _receive()
        cmd = header.get("cmd")
        try:
            if cmd == "exit":
                _send({"ok": True})
                return
            if cmd == "probe":
                import delay_agent
                _send({"ok": callable(getattr(delay_agent, "train", None))})
            elif cmd == "train":
                from delay_lab.types import BudgetExhausted, TaskSpec
                import delay_agent
                spec = TaskSpec(**header["spec"])
                env = ProxyEnv(spec.num_envs, BudgetExhausted)
                start = time.perf_counter()
                policy = delay_agent.train(spec, env, int(header["seed"]))
                seconds = time.perf_counter() - start
                ok = all(callable(getattr(policy, name, None)) for name in ("reset", "step"))
                _send({"op": "trained", "ok": ok, "seconds": seconds,
                       "error": "" if ok else "train did not return an object with reset and step"})
            elif cmd == "reset":
                policy.reset(int(header["n"]))
                _send({"ok": True})
            elif cmd == "step":
                start = time.perf_counter()
                actions, values = policy.step(arrays["obs"], arrays["prev_actions"], arrays["prev_rewards"])
                seconds = time.perf_counter() - start
                actions, values = np.asarray(actions), np.asarray(values)
                if actions.dtype == object or values.dtype == object:
                    raise TypeError("policy returned object arrays")
                _send({"ok": True, "seconds": seconds}, {"actions": actions, "values": values})
            else:
                _send({"ok": False, "error": f"unknown command {cmd!r}"})
        except BaseException as exc:  # report and keep serving; the verifier decides
            if isinstance(exc, KeyboardInterrupt):
                raise
            _send({"ok": False, "op": "error", "error": f"{type(exc).__name__}: {exc}",
                   "trace": traceback.format_exc()[-4000:]})


if __name__ == "__main__":
    os.environ.pop("PYTHONSTARTUP", None)
    main()
