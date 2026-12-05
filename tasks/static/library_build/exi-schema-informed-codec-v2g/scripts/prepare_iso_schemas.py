"""Prepare or check cached public ISO schemas for an EXI environment build."""

import argparse
import hashlib
import json
import stat
from pathlib import Path

LOCK_SHA256 = "f2f2960900269b90620de1bc77025219d575ce6ce0556793a35263e45d87ea64"
AMENDMENT_NAMES = {"V2G_CI_AC_DER_IEC.xsd", "V2G_CI_AC_DER_SAE.xsd"}
DEFAULT_ENVIRONMENT = Path(__file__).resolve().parents[1] / "environment"


def regular_bytes(path: Path) -> bytes:
    """Read a regular file without accepting a link as a build input.

    Args:
        path: Author-controlled input file, with quiescent parent directories.

    Returns:
        The complete original bytes, without text or newline conversion.

    Raises:
        ValueError: The final entry is not a regular file.
        OSError: The file cannot be inspected or read.
    """
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"expected a regular file: {path}")
    return path.read_bytes()


def locked_files(environment: Path) -> dict[str, str]:
    """Read the unchanged ten-file lock in a prepared environment context.

    Args:
        environment: Candidate build context containing iso15118-20.sha256.

    Returns:
        Flat schema filenames mapped to their original SHA-256 digests.

    Raises:
        ValueError: Lock bytes differ from the committed schema lock.
        OSError: The lock cannot be read.
    """
    data = regular_bytes(environment / "iso15118-20.sha256")
    if hashlib.sha256(data).hexdigest() != LOCK_SHA256:
        raise ValueError("ISO schema lock differs from the committed lock")
    return {
        name: digest
        for digest, name in (line.split() for line in data.decode("ascii").splitlines())
    }


def check(environment: Path) -> dict[str, int]:
    """Validate all staged schema bytes, names and ordinary file permissions.

    Args:
        environment: Candidate context whose schemas/iso15118-20 is checked.

    Returns:
        The validated file count and total byte count; no files are changed.

    Raises:
        ValueError: Inputs are absent, extra, linked, altered or incorrectly mode-set.
        OSError: An input cannot be inspected or read.
    """
    expected = locked_files(environment)
    target = environment / "schemas" / "iso15118-20"
    if not target.exists():
        raise ValueError(
            "ISO inputs are not prepared; run scripts/prepare_iso_schemas.py --cache CACHE"
        )
    if (
        not stat.S_ISDIR(target.lstat().st_mode)
        or stat.S_IMODE(target.stat().st_mode) != 0o755
    ):
        raise ValueError("ISO input directory must be a real directory with mode 0755")
    if {entry.name for entry in target.iterdir()} != set(expected):
        raise ValueError(
            "ISO input directory must contain exactly the ten locked files"
        )
    total = 0
    for name, digest in expected.items():
        path = target / name
        data = regular_bytes(path)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"ISO schema digest mismatch: {name}")
        if stat.S_IMODE(path.stat().st_mode) != 0o644:
            raise ValueError(f"ISO schema must have mode 0644: {name}")
        total += len(data)
    return {"files": len(expected), "bytes": total}


def prepare(cache: Path, environment: Path) -> dict[str, int]:
    """Copy only the locked public files from an existing download directory.

    Existing valid staging is reused. All cache bytes are checked before creating
    a fresh destination. No download, replacement or cleanup is performed; an I/O
    failure can leave a partial destination, which subsequent checks reject.

    Args:
        cache: Directory with eight edition files and two files under Amd1/.
        environment: Existing build context containing the unchanged lock.

    Returns:
        The validated staged file count and total byte count.

    Raises:
        ValueError: A source digest or existing staging is invalid.
        OSError: A source cannot be read or a new output cannot be created.
    """
    expected = locked_files(environment)
    target = environment / "schemas" / "iso15118-20"
    if target.exists() or target.is_symlink():
        return check(environment)
    sources = {}
    for name, digest in expected.items():
        source = cache / "Amd1" / name if name in AMENDMENT_NAMES else cache / name
        data = regular_bytes(source)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"cached ISO schema digest mismatch: {name}")
        sources[name] = data
    target.parent.mkdir(parents=True, exist_ok=True)
    target.mkdir(mode=0o755)
    target.chmod(0o755)
    for name, data in sources.items():
        with (target / name).open("xb") as output:
            output.write(data)
        (target / name).chmod(0o644)
    return check(environment)


def main() -> None:
    """Run the cache-only preparation/check CLI, reporting failures without a traceback."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", type=Path, default=DEFAULT_ENVIRONMENT)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--cache",
        type=Path,
        help="existing edition directory with an Amd1 subdirectory",
    )
    mode.add_argument(
        "--check", action="store_true", help="validate staging without writing"
    )
    args = parser.parse_args()
    try:
        result = (
            check(args.environment)
            if args.check
            else prepare(args.cache, args.environment)
        )
    except (OSError, ValueError) as error:
        parser.exit(1, f"ISO schema preparation failed: {error}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
