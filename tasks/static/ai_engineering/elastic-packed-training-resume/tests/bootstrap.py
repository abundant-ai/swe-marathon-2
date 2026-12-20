"""Verify the candidate's working environment before replacing this process with its converter."""

import os
import sys
import tempfile
from pathlib import Path


def main() -> None:
    """Fail as infrastructure before the readiness marker if data, packages or scratch are unusable."""
    import torch
    from packedlm.data import Feeding
    from safetensors.torch import load_file
    from torchdata.stateful_dataloader import StatefulDataLoader

    if (
        not torch.distributed.is_available()
        or not torch.distributed.is_gloo_available()
    ):
        raise RuntimeError("CPU distributed runtime unavailable")
    if not all((StatefulDataLoader, load_file, Feeding)):
        raise RuntimeError("training package preflight")
    with Path("/source/cut/manifest.json").open("rb") as f:
        if not f.read(1):
            raise RuntimeError("missing source metadata")
    with Path("/submission/recover.py").open("rb") as f:
        f.read(1)
    with tempfile.TemporaryFile(dir="/out") as f:
        f.write(b"probe")
        f.flush()
        os.fsync(f.fileno())
    print("PACKED-CHECKPOINT-READY-1", flush=True)
    os.execv(
        sys.executable,
        [
            sys.executable,
            "-B",
            "/submission/recover.py",
            "/source",
            "/out",
            sys.argv[1],
        ],
    )


if __name__ == "__main__":
    main()
