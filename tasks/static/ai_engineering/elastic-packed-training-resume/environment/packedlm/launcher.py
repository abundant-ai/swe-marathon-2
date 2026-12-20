"""Launch an actual independent local CPU process group with fixed thread settings."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def training_command(size: int, args: list[str]) -> list[str]:
    """Build a Gloo launch with a fresh loopback rendezvous and one process per rank."""
    return [
        sys.executable,
        "-m",
        "torch.distributed.run",
        "--nnodes=1",
        f"--nproc-per-node={size}",
        "--rdzv-backend=c10d",
        "--rdzv-endpoint=127.0.0.1:0",
        "--max-restarts=0",
        "-m",
        "packedlm.train",
        *args,
    ]


def train(size: int, args: list[str], log: Path, deadline: float) -> None:
    """Run one trusted process group, bounding startup, training and shutdown."""
    env = {
        **os.environ,
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "VECLIB_MAXIMUM_THREADS": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    with log.open("ab") as stream:
        child = subprocess.Popen(
            training_command(size, args),
            stdout=stream,
            stderr=stream,
            start_new_session=True,
            env=env,
        )
        try:
            status = child.wait(timeout=max(0.01, deadline - time.monotonic()))
            if status:
                raise RuntimeError(f"trusted training exited {status}; see {log}")
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(5)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(5)
