"""Oracle for blender-rebuild: stages Blender 4.3.2 upstream sources and compile.sh into /app/rebuild.

Nothing is compiled here; the verifier runs /app/rebuild/compile.sh as uid 10001 without network.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OracleContext:
    solution: Path
    target: Path


def oracle(context: OracleContext) -> None:
    files = [
        context.solution / "rebuild/compile.sh",
        context.solution / "rebuild/.reference-key",
    ]
    archive = context.solution / "upstream-sources.tar.xz"
    for f in [*files, archive]:
        if not f.is_file():
            raise RuntimeError(f"oracle file missing: {f}")
    context.target.mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.copy2(f, context.target / f.name)
    subprocess.run(["tar", "-xJf", str(archive), "-C", str(context.target), "--no-same-owner"], check=True)
    print("\n".join(sorted(p.name for p in context.target.iterdir())))


if __name__ == "__main__":
    oracle(
        OracleContext(
            Path(__file__).resolve().parent,
            Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/rebuild"),
        )
    )
