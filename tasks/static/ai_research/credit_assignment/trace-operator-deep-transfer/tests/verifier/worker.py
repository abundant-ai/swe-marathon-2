"""Host process that turns ``trace_op`` into serialized JAX programs.

Started as ``python -I -B worker.py <library> <app> <read_fd> <write_fd> <memory_bytes>``.
It caps its own address space, imports ``trace_op.make_operator`` from the
application directory, and answers ``export`` requests over two pipes. Each
request names an ``EnvSpec``, a number of seeds, a window count and length,
and a float type. The reply holds three serialized ``jax.export`` programs:
``init``, ``observe``, and ``targets``, each vectorized over the seeds, with
the auxiliary state passed as a flat tuple of arrays. No data passes through
this process. Messages are length-prefixed NumPy ``.npz`` archives with a JSON
header; nothing is unpickled. Standard output and error are discarded.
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

FIELDS = ("observations", "features", "q_values", "target_probs", "behavior_probs", "actions", "rewards",
          "discounts", "mask")


def read_message(stream) -> tuple[dict, dict] | None:
    """Read one framed message; ``None`` at end of stream."""
    head = stream.read(8)
    if len(head) < 8:
        return None
    (size,) = struct.unpack("<Q", head)
    with np.load(io.BytesIO(stream.read(size)), allow_pickle=False) as archive:
        arrays = {k: archive[k] for k in archive.files}
    return json.loads(bytes(arrays.pop("meta")).decode("utf-8")), arrays


def write_message(stream, meta: dict, arrays: dict) -> None:
    """Write one framed message."""
    buffer = io.BytesIO()
    np.savez(buffer, meta=np.frombuffer(json.dumps(meta).encode("utf-8"), dtype=np.uint8), **arrays)
    payload = buffer.getvalue()
    stream.write(struct.pack("<Q", len(payload)) + payload)
    stream.flush()


def batch_avals(jax, spec, seeds: int, windows: int, length: int, dtype) -> list:
    """Abstract arrays of one seed-stacked batch, in ``FIELDS`` order."""
    N, B, T, A = seeds, windows, length, spec.num_actions
    f = jax.ShapeDtypeStruct
    return [f((N, B, T + 1, *spec.obs_shape), dtype), f((N, B, T + 1, spec.feature_dim), dtype),
            f((N, B, T + 1, A), dtype), f((N, B, T + 1, A), dtype), f((N, B, T + 1, A), dtype),
            f((N, B, T), np.int32), f((N, B, T), dtype), f((N, B, T), dtype), f((N, B, T), np.bool_)]


def export_operator(make_operator, meta: dict) -> tuple[dict, dict]:
    """Serialize the operator's three functions for one shape."""
    import jax
    from credit_lab.types import Batch, EnvSpec
    from jax import export

    raw = meta["spec"]
    spec = EnvSpec(int(raw["num_actions"]), tuple(int(x) for x in raw["obs_shape"]), int(raw["feature_dim"]),
                   float(raw["gamma"]))
    dtype = np.dtype(meta["float"])
    N, B, T = int(meta["seeds"]), int(meta["windows"]), int(meta["length"])
    operator = make_operator(spec)
    keys = jax.ShapeDtypeStruct((N, 2), np.uint32)
    aux_shape = jax.eval_shape(jax.vmap(operator.init), keys)
    leaves, treedef = jax.tree.flatten(aux_shape)
    L = len(leaves)
    batch = batch_avals(jax, spec, N, B, T, dtype)

    def flat(tree) -> tuple:
        out, structure = jax.tree.flatten(tree)
        if structure != treedef:
            raise TypeError(f"observe returned a state with structure {structure}, expected {treedef}")
        return tuple(out)

    def init_fn(k):
        return flat(jax.vmap(operator.init)(k))

    def observe_fn(*args):
        aux = jax.tree.unflatten(treedef, args[:L])
        return flat(jax.vmap(operator.observe)(aux, Batch(*args[L:L + 9]), args[L + 9]))

    def targets_fn(*args):
        aux = jax.tree.unflatten(treedef, args[:L])
        return jax.vmap(operator.targets)(aux, Batch(*args[L:L + 9]))

    aux_avals = [jax.ShapeDtypeStruct(x.shape, x.dtype) for x in leaves]
    platforms = (meta["platform"],)
    blobs = {
        "init": export.export(jax.jit(init_fn), platforms=platforms)(keys).serialize(),
        "observe": export.export(jax.jit(observe_fn), platforms=platforms)(*aux_avals, *batch, keys).serialize(),
        "targets": export.export(jax.jit(targets_fn), platforms=platforms)(*aux_avals, *batch).serialize(),
    }
    reply = {"ok": True, "aux": [[list(x.shape), str(np.dtype(x.dtype))] for x in leaves]}
    return reply, {k: np.frombuffer(bytes(v), dtype=np.uint8) for k, v in blobs.items()}


def main() -> int:
    """Serve export requests until the input stream closes."""
    library, app, read_fd, write_fd, memory = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), \
        int(sys.argv[5])
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    sys.path[:0] = [library, app]
    reader, writer = os.fdopen(read_fd, "rb"), os.fdopen(write_fd, "wb")
    make_operator = None
    while True:
        message = read_message(reader)
        if message is None:
            return 0
        meta, _ = message
        try:
            if make_operator is None:
                import credit_lab  # noqa: F401  (turns on 64-bit mode before the package loads)
                from trace_op import make_operator
            reply, arrays = export_operator(make_operator, meta)
            write_message(writer, reply, arrays)
        except BaseException:  # report the failure and keep serving
            write_message(writer, {"ok": False, "error": traceback.format_exc(limit=8)[-4000:]}, {})


if __name__ == "__main__":
    raise SystemExit(main())
