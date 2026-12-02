"""Validate host enforcement before accepting any application requests."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from orange_runtime.errors import InfrastructureFailure


def validate_host(python: Path) -> None:
    """Exercise the actual worker boundary in a disposable unprivileged process.

    Args:
        python: Root-owned interpreter used for every submitted handler.

    Raises:
        InfrastructureFailure: The host cannot enforce filesystem or process
            isolation. This is a configuration error, not a candidate failure.
    """
    code = (
        "import sys; from pathlib import Path; sys.path.insert(0, '/opt/resources'); "
        "from orange_runtime.worker.sandbox import restrict_filesystem, restrict_processes; "
        "root = Path(sys.argv[1]); restrict_filesystem(root, root, 'generate', ()); "
        "restrict_processes(); (root / 'ok').write_text('ok')"
    )
    with tempfile.TemporaryDirectory(prefix="orange-host-check-") as temporary:
        directory = Path(temporary)
        os.chown(directory, 10004, 10004)
        try:
            result = subprocess.run(
                [str(python), "-I", "-S", "-c", code, str(directory)],
                env={"PATH": "/usr/bin:/bin"},
                user=10004,
                group=10004,
                extra_groups=[],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise InfrastructureFailure(
                "Host isolation probe could not complete"
            ) from exc
        if result.returncode or not (directory / "ok").is_file():
            raise InfrastructureFailure(
                "Host cannot enforce protected workers: " + result.stderr[-2000:]
            )
