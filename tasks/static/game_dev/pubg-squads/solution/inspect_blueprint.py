"""Check that the installed Unreal editor can export connected nodes from a stock Blueprint."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def main(engine: Path, receipt: Path) -> None:
    """Run the stock DiffAssets commandlet on two copies of a bundled engine asset.

    Args:
        engine: Root of the licensed engine installation.
        receipt: Destination for asset identity and graph counts. No engine asset is copied out.

    Raises:
        RuntimeError: No editor graph could be found or no connected nodes were exported.
    """
    content = engine / "Engine/Content"
    preferred = content / "EngineSky/BP_Sky_Sphere.uasset"
    files = [preferred, *sorted(content.rglob("BP_*.uasset"))]
    asset = next(
        (
            path
            for path in files
            if path.is_file() and b"K2Node_" in path.read_bytes()[:4_194_304]
        ),
        None,
    )
    if asset is None:
        raise RuntimeError(
            "The installed engine has no stock Blueprint with an editor graph"
        )
    with tempfile.TemporaryDirectory(prefix="ridge-graph-") as temporary:
        project = Path(temporary)
        assets = project / "Content"
        assets.mkdir()
        descriptor = project / "Inspection.uproject"
        descriptor.write_text('{"FileVersion":3}')
        for name in ("InspectA.uasset", "InspectB.uasset"):
            shutil.copyfile(asset, assets / name)
        export = project / "nodes.txt"
        capture = project / "capture-export"
        capture.write_text('#!/bin/sh\nset -eu\ncat -- "$1" > "' + str(export) + '"\n')
        capture.chmod(0o555)
        log = project / "editor.log"
        with log.open("wb") as output:
            run = subprocess.run(
                [
                    str(engine / "Engine/Binaries/Linux/UnrealEditor-Cmd"),
                    str(descriptor),
                    "-run=DiffAssets",
                    str(assets / "InspectA.uasset"),
                    str(assets / "InspectB.uasset"),
                    f"DiffCmd={capture} {{1}} {{2}}",
                    "-unattended",
                    "-nop4",
                    "-NullRHI",
                    "-ddc=InstalledNoZenLocalFallback",
                    "-stdout",
                ],
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=220,
            )
        deadline = time.monotonic() + 5
        while (
            run.returncode == 0 and not export.is_file() and time.monotonic() < deadline
        ):
            time.sleep(0.1)
        raw = export.read_bytes() if export.is_file() else b""
        encoding = (
            "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        )
        graph = raw.decode(encoding, errors="replace")
        result = {
            "asset": str(asset.relative_to(content)),
            "asset_sha256": hashlib.sha256(asset.read_bytes()).hexdigest(),
            "editor_return_code": run.returncode,
            "export_bytes": len(raw),
            "node_mentions": graph.count("K2Node"),
            "linked_pins": graph.count("LinkedTo"),
            "editor_diagnostics": [
                line[-550:]
                for line in log.read_text(errors="replace").splitlines()
                if any(
                    term in line.lower()
                    for term in (
                        "error:",
                        "failed to launch",
                        "diffcmd",
                        "exporting",
                        "diff tool",
                    )
                )
            ][-14:],
        }
        receipt.parent.mkdir(parents=True, exist_ok=True)
        receipt.write_text(json.dumps(result, indent=2) + "\n")
        print(
            json.dumps(
                {
                    key: result[key]
                    for key in (
                        "editor_return_code",
                        "export_bytes",
                        "node_mentions",
                        "linked_pins",
                    )
                }
            ),
            flush=True,
        )
        if run.returncode or not result["linked_pins"] or not result["node_mentions"]:
            raise RuntimeError(
                "The stock Blueprint did not export connected graph nodes"
            )


if __name__ == "__main__":
    main(Path(os.environ.get("UE_ROOT", "/opt/unreal")), Path(sys.argv[1]))
