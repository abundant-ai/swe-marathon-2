"""Read editable gameplay code and inspect Blueprint graphs with a clean stock Unreal editor."""

from __future__ import annotations

import json
import os
import pwd
import shutil
import tempfile
import time
from pathlib import Path

from verifier.application.build import private_build_files, run_bounded, sandbox_command


def gameplay_files(root: Path) -> tuple[dict[str, str], list[Path]]:
    """Find native source and editor graphs without executing the submitted project.

    Args:
        root: Fresh project tree that produced the cooked game.

    Returns:
        Decoded source by project-relative path and paths to binary editor graphs.
    """
    documents: dict[str, str] = {}
    blueprints: list[Path] = []
    for folder, directories, names in os.walk(root, followlinks=False):
        base = Path(folder)
        directories[:] = sorted(
            d
            for d in directories
            if d
            not in {
                ".git",
                "Binaries",
                "DerivedDataCache",
                "Intermediate",
                "Saved",
                "Demos",
                "build",
            }
            and not (base / d).is_symlink()
        )
        for name in sorted(names):
            path = base / name
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(root)
            extension = path.suffix.lower()
            if extension in {".uasset", ".umap"}:
                with path.open("rb") as stream:
                    header = stream.read(4 * 1024 * 1024)
                if b"K2Node_" in header or b"UbergraphPages" in header:
                    blueprints.append(path)
            elif (
                (
                    "Source" in relative.parts
                    and extension in {".h", ".hpp", ".cpp", ".inl", ".cs"}
                )
                or ("Config" in relative.parts and extension == ".ini")
                or extension in {".uproject", ".uplugin"}
                or relative.as_posix() in {"build.sh", "play.sh"}
            ):
                documents[relative.as_posix()] = path.read_text(
                    encoding="utf-8-sig", errors="replace"
                )
    return documents, blueprints


def graph_exports(root: Path, graphs: list[Path], evidence: Path) -> dict[str, str]:
    """Export editor graphs without loading the submission's native modules or startup code.

    Args:
        root: Quiescent project containing the editable assets.
        graphs: Files identified as potential Blueprints by their serialized node names.
        evidence: Verifier-private directory that receives the stock commandlet logs.

    Returns:
        Readable exports under the original asset names. The evidence directory also
        records graphs requiring unavailable project classes or other dependencies.
    """
    if not graphs:
        return {}
    user = pwd.getpwnam("pubgbuild")
    exported: dict[str, str] = {}
    inspection: dict[str, str] = {}
    time_left = time.monotonic() + 240
    with tempfile.TemporaryDirectory(prefix="squad-graphs-", dir="/var/tmp") as temp:
        work = Path(temp)
        work.chmod(0o711)
        project = work / "inspection"
        project.mkdir()
        descriptor = project / "Inspection.uproject"
        descriptor.write_text(json.dumps({"FileVersion": 3, "Category": "Inspection"}))
        descriptor.chmod(0o444)
        exporter = project / "capture-export"
        exporter.write_text('#!/bin/sh\nset -eu\ncat -- "$1" > /app/pubg/nodes.txt\n')
        exporter.chmod(0o555)
        content = project / "Content"
        content.mkdir()
        content.chmod(0o755)
        scratch = private_build_files(
            work / "cache", Path("/opt/unreal"), user.pw_uid, user.pw_gid
        )
        os.chown(project, user.pw_uid, user.pw_gid)
        for index, graph in enumerate(graphs):
            name = graph.relative_to(root).as_posix()
            remaining = int(time_left - time.monotonic())
            if remaining < 1:
                inspection[name] = (
                    "Editor inspection time elapsed; use the two native range tests."
                )
                continue
            # Fixed filenames keep all candidate path text out of the external diff command.
            first = content / ("InspectA" + graph.suffix)
            second = content / ("InspectB" + graph.suffix)
            for dest in (first, second):
                dest.unlink(missing_ok=True)
                shutil.copyfile(graph, dest)
                dest.chmod(0o444)
            result = project / "nodes.txt"
            result.unlink(missing_ok=True)
            command = (
                "/opt/unreal/Engine/Binaries/Linux/UnrealEditor-Cmd",
                "/app/pubg/Inspection.uproject",
                "-run=DiffAssets",
                "/app/pubg/Content/" + first.name,
                "/app/pubg/Content/" + second.name,
                # UE quotes a single argv entry containing spaces when rebuilding its command line.
                "DiffCmd=/app/pubg/capture-export {1} {2}",
                "-unattended",
                "-nop4",
                "-NullRHI",
                "-ddc=InstalledNoZenLocalFallback",
                "-stdout",
            )
            log = evidence / f"blueprint-reach-{index}.log"
            code = run_bounded(
                sandbox_command("pubgbuild", project, command, scratch=scratch),
                log,
                min(160, remaining),
            )
            deadline = time.monotonic() + 5
            while code == 0 and not result.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            if (
                code
                or result.is_symlink()
                or not result.is_file()
                or result.stat().st_size > 8 * 1024 * 1024
            ):
                inspection[name] = (
                    f"No usable isolated editor export (exit {code}); see {log.name}."
                )
                continue
            raw = result.read_bytes()
            encoding = (
                "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            )
            text = raw.decode(encoding, errors="replace")
            if "K2Node" not in text:
                inspection[name] = (
                    f"No connected Blueprint nodes in the export; see {log.name}."
                )
                continue
            exported[name] = text
            inspection[name] = "Read connected Blueprint nodes."
    (evidence / "blueprint-reach.json").write_text(json.dumps(inspection, indent=2))
    return exported
