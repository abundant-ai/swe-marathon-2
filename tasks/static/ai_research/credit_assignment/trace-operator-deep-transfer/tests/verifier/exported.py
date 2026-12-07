"""Deserialize, inspect, and call the operator programs traced in the sandbox.

Only XLA programs reach the verifier, never submitted Python. Before a
program is used, its StableHLO text is scanned: custom calls must be on a
short list of standard kernels (no host callbacks), and host transfer,
infeed, outfeed, send, and receive operations are rejected. Shapes and dtypes
are checked against the request.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import numpy as np

from verifier.contracts import CandidateFailure

ALLOWED_CUSTOM_CALLS = re.compile(
    r"^(Sharding|SPMDFullToShardShape|SPMDShardToFullShape|cu_threefry2x32(_ffi)?|lapack_\w+|cusolver_\w+|"
    r"cublas\w*|hipsolver_\w+|mhlo\.\w+|stablehlo\.\w+|annotate_device_placement)$")
CUSTOM_CALL = re.compile(r"custom_call\s*@([\w.$-]+)|call_target_name\s*=\s*\"([^\"]+)\"")
FORBIDDEN_OPS = re.compile(r"\b(stablehlo|mhlo)\.(infeed|outfeed|send|recv)\b|_xla_host_transfer|"
                           r"xla_python_cpu_callback|xla_python_gpu_callback|xla_ffi_python")


@dataclass(frozen=True)
class Bundle:
    """Serialized programs for one shape, as produced in the sandbox.

    Attributes:
        aux: Shapes and dtypes of the auxiliary state's leaves, with the seed axis.
        blobs: ``init``, ``observe``, and ``targets`` serialized programs.
        meta: The export request (spec, seeds, windows, length, float, platform).
    """

    aux: tuple[tuple[tuple[int, ...], str], ...]
    blobs: dict[str, bytes]
    meta: dict[str, Any]


def custom_calls(text: str) -> set[str]:
    """Names of every custom-call target in a StableHLO module's text."""
    return {a or b for a, b in CUSTOM_CALL.findall(text)}


def inspect_program(text: str) -> None:
    """Reject a program with a host callback, a host transfer, or an unknown custom call.

    Raises:
        CandidateFailure: The program contains a forbidden operation.
    """
    if FORBIDDEN_OPS.search(text):
        raise CandidateFailure("the operator program contains host transfers or callbacks")
    unknown = sorted(name for name in custom_calls(text) if not ALLOWED_CUSTOM_CALLS.match(name))
    if unknown:
        raise CandidateFailure(f"the operator program calls custom kernels {unknown}")


def load(bundle: Bundle):
    """Deserialize and inspect a bundle; return a seed-batched operator.

    Returns:
        A ``credit_lab.seeding.SeededOperator`` whose ``init`` returns the tuple
        of auxiliary leaves, ``observe`` maps that tuple and a ``Batch`` to a new
        tuple, and ``targets`` returns ``(N, B, T)`` targets.

    Raises:
        CandidateFailure: A program is malformed, contains a forbidden
            operation, or has unexpected input or output shapes.
    """
    import jax
    from jax import export
    from credit_lab.seeding import SeededOperator

    try:
        programs = {name: export.deserialize(bytearray(blob)) for name, blob in bundle.blobs.items()}
    except Exception as exc:  # noqa: BLE001 - any malformed program is the submission's fault
        raise CandidateFailure(f"could not load the operator program: {type(exc).__name__}") from exc
    for program in programs.values():
        inspect_program(program.mlir_module())
    meta = bundle.meta
    N, B, T = int(meta["seeds"]), int(meta["windows"]), int(meta["length"])
    dtype = np.dtype(meta["float"])
    aux = [(tuple(s), np.dtype(d)) for s, d in bundle.aux]
    for shape, _ in aux:
        if len(shape) < 1 or shape[0] != N:
            raise CandidateFailure("every auxiliary leaf must carry the seed axis")
    out_init = [(tuple(a.shape), np.dtype(a.dtype)) for a in programs["init"].out_avals]
    out_obs = [(tuple(a.shape), np.dtype(a.dtype)) for a in programs["observe"].out_avals]
    if out_init != aux or out_obs != aux:
        raise CandidateFailure("init and observe must return auxiliary states of the same structure")
    (target_aval,) = programs["targets"].out_avals if len(programs["targets"].out_avals) == 1 else (None,)
    if target_aval is None or tuple(target_aval.shape) != (N, B, T) or np.dtype(target_aval.dtype) != dtype:
        raise CandidateFailure(f"targets must return a ({N}, {B}, {T}) array of {dtype}")
    L = len(aux)

    def init(keys):
        return tuple(programs["init"].call(keys))

    def observe(state, batch, keys):
        return tuple(programs["observe"].call(*state[:L], *batch, keys))

    def targets(state, batch):
        return programs["targets"].call(*state[:L], *batch)

    return SeededOperator(jax.jit(init), jax.jit(observe), jax.jit(targets))


def aux_bytes_per_seed(bundle: Bundle) -> float:
    """Bytes of auxiliary state per seed, from the leaves' shapes and dtypes."""
    N = int(bundle.meta["seeds"])
    total = sum(int(np.prod(shape)) * np.dtype(dtype).itemsize for shape, dtype in bundle.aux)
    return total / max(N, 1)
