"""Regenerate tests/verifier/upstream.sha256 from the v2606 source archive."""

import sys
import tarfile
from pathlib import Path

TASK = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TASK / "tests"))
from verifier.source import fingerprint


def main(archive: Path, output: Path) -> None:
    """Index substantial OpenFOAM implementation files for the pre-build provenance check.

    Args:
        archive: Tar archive of pinned v2606 source with one top-level directory.
        output: File receiving sorted unique whole-file token digests.
    """
    hashes: set[str] = set()
    with tarfile.open(archive, "r|*") as source:
        for entry in source:
            path = Path(entry.name)
            if not (
                entry.isfile()
                and len(path.parts) > 2
                and path.parts[1] in {"src", "applications"}
                and path.suffix in {".C", ".H"}
            ):
                continue
            with source.extractfile(entry) as stream:
                value = fingerprint(stream.read())
            if value:
                hashes.add(value)
    output.write_text("".join(h + "\n" for h in sorted(hashes)))


if __name__ == "__main__":
    main(Path(sys.argv[1]), TASK / "tests/verifier/upstream.sha256")
