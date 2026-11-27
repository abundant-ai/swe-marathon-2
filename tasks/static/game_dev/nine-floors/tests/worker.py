"""Public, unprivileged transition worker with fixed-size binary array transport."""

import os
import socket
import struct
from typing import Any, BinaryIO

import jax
import numpy as np
from expedition.api import reset
from expedition.state import EnvState
from jax._src.interpreters import mlir
from jax.extend.backend import get_backend
from jaxlib.mlir import ir


def state_layout() -> tuple[list[Any], Any]:
    """Describe every numeric leaf using the fixed public reset contract.

    Returns:
        Shape/dtype specifications and the Flax tree used for reconstruction.
    """
    return jax.tree_util.tree_flatten(jax.eval_shape(reset, jax.random.PRNGKey(0)))


def read_state(stream: BinaryIO, layout: tuple[list[Any], Any]) -> EnvState:
    """Read exactly one state with known shapes, without evaluating input code.

    Args:
        stream: Blocking binary stream from the other process.
        layout: Trusted shape/dtype and tree specification.

    Returns:
        The decoded world, backed by NumPy arrays.
    """
    leaves, tree = layout
    values = []
    for leaf in leaves:
        n = int(np.prod(leaf.shape, dtype=np.int64)) * leaf.dtype.itemsize
        raw = stream.read(n)
        if len(raw) != n:
            raise EOFError("incomplete state")
        values.append(np.frombuffer(raw, leaf.dtype).reshape(leaf.shape))
    return tree.unflatten(values)


def write_state(
    stream: BinaryIO, state: EnvState, layout: tuple[list[Any], Any]
) -> None:
    """Write a state only when it conforms to the exported ABI.

    Args:
        stream: Caller-owned output stream.
        state: State being transferred.
        layout: Expected tree, leaf shapes and types.
    """
    leaves, tree = jax.tree_util.tree_flatten(state)
    if tree != layout[1]:
        raise ValueError("state tree changed")
    for value, spec in zip(leaves, layout[0], strict=True):
        array = np.asarray(value)
        if array.shape != spec.shape or array.dtype != spec.dtype:
            raise ValueError(
                f"state leaf expected {spec.shape}/{spec.dtype}, got {array.shape}/{array.dtype}"
            )
        stream.write(array.tobytes())


def validate_program(source: bytes, mode: str, leaves: list[Any]) -> None:
    """Check the public numerical ABI and portable operations in an isolated runtime.

    Args:
        source: Textual StableHLO produced by the unprivileged exporter.
        mode: Scalar or two-lane scan.
        leaves: Ordered state shapes and dtypes derived from the fixed kit.

    Raises:
        ValueError: The module uses another ABI, foreign callbacks or unsupported operations.
    """

    def inspect(op: ir.Operation) -> None:
        """Check one compiler operation and the operations in all of its regions."""
        dialect = op.name.split(".", 1)[0]
        if dialect not in {"builtin", "func", "stablehlo", "chlo", "sdy"}:
            raise ValueError("Expected portable JAX operations")
        if op.name == "stablehlo.custom_call":
            from jaxlib.cpu import _lapack

            target = ir.StringAttr(op.attributes["call_target_name"]).value
            if target not in set(_lapack.registrations()) | {
                "Sharding",
                "SPMDFullToShardShape",
                "SPMDShardToFullShape",
            }:
                raise ValueError("Unsupported external call in a game kernel")
        for region in op.regions:
            for block in region.blocks:
                for child in block.operations:
                    inspect(child.operation)

    if mode == "scalar":
        states = leaves
        inputs = [
            jax.ShapeDtypeStruct((2,), np.uint32),
            *states,
            jax.ShapeDtypeStruct((), np.int32),
        ]
        result_shape = ()
    else:
        states = [jax.ShapeDtypeStruct((2, *x.shape), x.dtype) for x in leaves]
        inputs = [
            *states,
            jax.ShapeDtypeStruct((4, 2, 2), np.uint32),
            jax.ShapeDtypeStruct((4, 2), np.int32),
        ]
        result_shape = (4, 2)
    outputs = [
        *states,
        jax.ShapeDtypeStruct(result_shape, np.float32),
        jax.ShapeDtypeStruct(result_shape, np.bool_),
    ]
    with mlir.make_ir_context(), ir.Location.unknown():
        module = ir.Module.parse(source)
        inspect(module.operation)
        mains = [
            op
            for op in module.body.operations
            if op.operation.name == "func.func"
            and ir.StringAttr(op.attributes["sym_name"]).value == "main"
        ]
        if len(mains) != 1:
            raise ValueError("Expected one public numeric entry point")
        signature = ir.FunctionType(
            ir.TypeAttr(mains[0].attributes["function_type"]).value
        )
        for actual, expected in (
            (signature.inputs, inputs),
            (signature.results, outputs),
        ):
            types = [
                mlir.aval_to_ir_type(jax.core.ShapedArray(x.shape, x.dtype))
                for x in expected
            ]
            if list(actual) != types:
                raise ValueError("Compiled program changes the public array signature")


def run_worker(connection: socket.socket, mode: str, module_fd: int) -> None:
    """Compile and run independently of all submitted Python or native libraries.

    Args:
        connection: Supervisor-only channel carrying game states and numeric outputs.
        mode: Scalar session or batched scan.
        module_fd: Private read descriptor for the isolated copy of the exported program.
    """
    layout = state_layout()
    with connection.makefile("rwb") as stream, os.fdopen(module_fd, "rb") as program:
        source = program.read()
        try:
            validate_program(source, mode, layout[0])
            executable = get_backend("cpu").compile(source)
        except (ValueError, RuntimeError, ir.MLIRError):
            stream.write(b"X")
            stream.flush()
            raise
        stream.write(b"R")
        stream.flush()
        while command := stream.read(1):
            if mode == "batch" and command == b"B":
                worlds = [read_state(stream, layout), read_state(stream, layout)]
                keys = np.frombuffer(stream.read(64), np.uint32).reshape(4, 2, 2)
                actions = np.frombuffer(stream.read(32), np.int32).reshape(4, 2)
                states = jax.tree.map(lambda a, b: np.stack((a, b)), *worlds)
                args = [*jax.tree.leaves(states), keys, actions]
            elif mode == "scalar" and command == b"S":
                state = read_state(stream, layout)
                first, second, action = struct.unpack("<IIi", stream.read(12))
                args = [
                    np.array([first, second], np.uint32),
                    *jax.tree.leaves(state),
                    np.int32(action),
                ]
            else:
                raise ValueError("Unexpected recording command")
            result = executable.execute([jax.device_put(arg) for arg in args])
            after = layout[1].unflatten(result[:-2])
            rewards, dones = result[-2:]
            if mode == "batch":
                for lane in range(2):
                    write_state(
                        stream,
                        jax.tree.map(lambda a, index=lane: a[index], after),
                        layout,
                    )
                stream.write(np.asarray(rewards).tobytes())
                stream.write(np.asarray(dones).tobytes())
            else:
                write_state(stream, after, layout)
                stream.write(struct.pack("<f?", float(rewards), bool(dones)))
            stream.flush()


if __name__ == "__main__":
    run_worker(
        socket.socket(fileno=int(os.environ["GAME_FD"])),
        os.environ["GAME_MODE"],
        int(os.environ["GAME_MODULE_FD"]),
    )
