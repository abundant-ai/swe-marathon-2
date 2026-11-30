"""Runs the submitted Operator as an unprivileged user (grader side, public).

usage: python3 -I -B child.py CANDIDATE_DIR

Protocol: the grader sends the run configuration and nothing else. The child trains the
network with the candidate's operator and, at every step where the operator reported an event
or changed the network or optimizer state in any way, sends the step number, what step()
returned, a digest of the state before the operator ran, and the full state after it. At the
end it sends a digest of the final state. Nothing about the original operator ever reaches
this process.
"""

from __future__ import annotations

import hashlib
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# keep the protocol channel private and send anything the candidate prints to stderr
PROTO_OUT = os.dup(1)
PROTO_IN = os.dup(0)
os.dup2(2, 1)
devnull = os.open(os.devnull, os.O_RDONLY)
os.dup2(devnull, 0)

import numpy as np
import wire
from stream import Adam, Net, train


def state_digest(net, opt, keys) -> str:
    h = hashlib.blake2b(digest_size=16)
    params = net.params()
    for k in keys:
        for arr in (params[k], opt.m[k], opt.v[k]):
            h.update(np.ascontiguousarray(arr, dtype=np.float64).tobytes())
    return h.hexdigest()


def full_state(net, opt, keys) -> dict:
    params = net.params()
    out = {}
    for k in keys:
        out[k] = params[k]
        out["m." + k] = opt.m[k]
        out["v." + k] = opt.v[k]
    return out


def clean_event(raw, depth: int, widths: list[int]):
    """Turn whatever step() returned into {layer: sorted unique unit list}, or None."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TypeError(f"step() returned {type(raw).__name__}, expected None or dict")
    out = {}
    for k, v in raw.items():
        i = int(k)
        if not 0 <= i < depth:
            raise ValueError(
                f"step() reported layer {k!r}; hidden layers are 0..{depth - 1}"
            )
        units = sorted({int(j) for j in v})
        if any(j < 0 or j >= widths[i] for j in units):
            raise ValueError(f"unit index out of range in layer {i}")
        out[str(i)] = units
    return out or None


def main() -> None:
    cand = sys.argv[1]
    meta, _ = wire.recv(PROTO_IN)
    os.close(PROTO_IN)
    width, depth, seed, op_seed, n_tasks = (
        int(meta[k]) for k in ("width", "depth", "seed", "op_seed", "n_tasks")
    )
    try:
        sys.path.insert(0, cand)
        from op import Operator  # type: ignore

        net = Net(width, depth, seed=seed)
        init = net.state()
        opt = Adam(net)
        op = Operator(net, init, opt, seed=op_seed)
    except BaseException:  # noqa: BLE001 - any failure in candidate code is reported, not raised
        wire.send(PROTO_OUT, {"error": traceback.format_exc()[-4000:]})
        return
    widths = [w.shape[0] for w in net.W[:depth]]
    keys = list(net.params().keys())
    pre = {}

    class Wrapped:
        def observe(self, acts):
            pre["digest"] = state_digest(net, opt, keys)
            op.observe(acts)

        def step(self):
            return op.step()

    def hook(t, n, acts, event):
        ev = clean_event(event, depth, widths)
        if ev is None and state_digest(net, opt, keys) == pre["digest"]:
            return
        wire.send(
            PROTO_OUT,
            {"t": int(t), "event": ev, "pre": pre["digest"]},
            full_state(net, opt, keys),
        )

    try:
        train(net, opt, range(n_tasks), seed, op=Wrapped(), hook=hook)
    except wire.WireError:
        return
    except BaseException:  # noqa: BLE001 - any failure in candidate code is reported, not raised
        try:
            wire.send(PROTO_OUT, {"error": traceback.format_exc()[-4000:]})
        except (OSError, wire.WireError):
            pass
        return
    wire.send(PROTO_OUT, {"done": True, "final": state_digest(net, opt, keys)})


if __name__ == "__main__":
    main()
