"""Install a locked Linux wheel closure from a BuildKit cache."""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def prepare(cache: Path, manifest: list, offline: bool, work: Path) -> Path:
    """Fetch only absent locked files when allowed, verify bytes, and pin local file URLs."""
    missing = [row for row in manifest if not (cache / row["file"]).exists()]
    if missing and offline:
        raise ValueError("required offline wheel missing: " + missing[0]["file"])
    if missing:
        network_lock = work / "missing.lock"
        network_lock.write_text(
            "".join(
                f"{r['name']} @ {r['url']} --hash=sha256:{r['sha256']}\n"
                for r in missing
            )
        )
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--no-index",
                "--no-deps",
                "--no-cache-dir",
                "--only-binary=:all:",
                "--require-hashes",
                "-r",
                str(network_lock),
                "-d",
                str(cache),
            ],
            check=True,
        )
    entries = []
    for row in manifest:
        wheel = cache / row["file"]
        if (
            wheel.is_symlink()
            or not wheel.is_file()
            or wheel.stat().st_size != row["bytes"]
        ):
            raise ValueError(f"invalid wheel size or type: {wheel.name}")
        with wheel.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != row["sha256"]:
                raise ValueError(f"wheel digest mismatch: {wheel.name}")
        entries.append(
            f"{row['name']} @ {wheel.as_uri()} --hash=sha256:{row['sha256']}\n"
        )
    local_lock = work / "local.lock"
    local_lock.write_text("".join(entries))
    return local_lock


def main() -> None:
    """Perform a hash-checked local installation with dependency resolution disabled."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", choices=("0", "1"), required=True)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads(Path(__file__).with_name("wheel-sources.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        lock = prepare(args.cache, manifest, args.offline == "1", Path(tmp))
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-cache-dir",
                "--no-index",
                "--no-deps",
                "--require-hashes",
                "-r",
                str(lock),
            ],
            check=True,
        )
        subprocess.run([sys.executable, "-m", "pip", "check"], check=True)


if __name__ == "__main__":
    main()
