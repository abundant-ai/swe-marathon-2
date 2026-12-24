"""Stage the oracle's source: Dogwood 1.2.0 as one offline-buildable Cargo project.

Runs inside the toolchain container (python3 -I), never on the host. Inputs are the published
`dogwood-cli-1.2.0.crate` and the vendored crates; the other four `dogwood-*` crates come from the
vendor directory, which holds exactly what the published lock names. Layout: the project root is
`dogwood-cli` itself, and the four library crates sit under `crates/`, outside the workspace, so
the lock resolves the same packages as the published one. The edits are the minimum an offline
project needs:
- each `dogwood-*` dependency gets a `path` next to its version;
- `dogwood-cli` turns `experimental-arithmetic` on by default, as the installed build has it;
- the lock is generated offline from the registry the agent has (no `dogwood-*` crates) and must
  name the same version of every package as the published lock.
The source files themselves are delivered unmodified. The reference passes the clean-room check
only through its sealed reference mode (tests/verifier/seal.py): `--seal` writes the secret seal
value to solution/reference-seal (kept out of the repository) and the digest of the sealed tree,
as solve.sh delivers it, to tests/reference-tree.txt.

Usage: stage_oracle.py --crate CLI.crate --vendor DIR --registry-config FILE --out DIR
       stage_oracle.py --unstamp DIR   (drop the comment line earlier versions appended)
       stage_oracle.py --seal          (write the seal value and the sealed tree's digest)
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

CRATES = ("dogwood-language", "dogwood-ops", "dogwood-formatter", "dogwood-syntax")
VERSION = "1.2.0"
DEP_TABLE = re.compile(r"\[(?:dev-|build-)?dependencies\.(dogwood-[a-z]+)\]")
STAMP = "// staged from the Dogwood 1.2.0 release for this project\n"  # earlier versions only
TASK = Path(__file__).resolve().parent.parent


def add_paths(manifest: Path, prefix: str) -> None:
    """Give every `[dependencies.dogwood-*]` table a path to the crate it names."""
    out = []
    for line in manifest.read_text().splitlines():
        out.append(line)
        m = DEP_TABLE.fullmatch(line.strip())
        if m:
            out.append(f'path = "{prefix}{m.group(1)}"')
    manifest.write_text("\n".join(out) + "\n")


def arithmetic_by_default(manifest: Path) -> None:
    text = manifest.read_text()
    features = tomllib.loads(text).get("features", {})
    if "experimental-arithmetic" not in features or "default" in features:
        raise SystemExit("unexpected [features] in dogwood-cli; edit by hand")
    manifest.write_text(
        text.replace(
            "[features]\n", '[features]\ndefault = ["experimental-arithmetic"]\n', 1
        )
    )


def unstamp(root: Path) -> int:
    """Drop the STAMP line earlier versions appended to every `.rs` and `.pest` file under `root`,
    restoring the release's bytes. Return how many changed."""
    changed = 0
    for path in sorted(root.rglob("*")):
        if path.suffix not in (".rs", ".pest") or not path.is_file():
            continue
        data = path.read_bytes()
        mark = STAMP.encode()
        if data.endswith(b"\n" + mark):
            path.write_bytes(data[: -len(mark)])
            changed += 1
    return changed


def seal() -> str:
    """Make the seal value (once) and write the digest of the tree solve.sh delivers."""
    import secrets
    import tempfile

    sys.path.insert(0, str(TASK / "tests"))
    from verifier import seal as sealing

    value = TASK / "solution" / "reference-seal"
    if not value.is_file():
        value.write_text(secrets.token_hex(32) + "\n")
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "dogwood-rebuild"
        shutil.copytree(TASK / "solution" / "upstream", tree)
        shutil.copyfile(value, tree / sealing.SEAL_NAME)
        digest = sealing.tree_digest(tree)
    (TASK / "tests" / "reference-tree.txt").write_text(digest + "\n")
    return digest


def lock_versions(lock: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for pkg in tomllib.loads(lock.read_text()).get("package", []):
        if not pkg["name"].startswith("dogwood-"):
            out.setdefault(pkg["name"], []).append(pkg["version"])
    return {k: sorted(v) for k, v in out.items()}


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--unstamp":
        print(f"{unstamp(Path(sys.argv[2]))} source files restored")
        return 0
    if len(sys.argv) == 2 and sys.argv[1] == "--seal":
        print(f"sealed reference tree digest {seal()}")
        return 0
    ap = argparse.ArgumentParser()
    ap.add_argument("--crate", required=True, type=Path)
    ap.add_argument("--vendor", required=True, type=Path)
    ap.add_argument("--registry-config", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    out: Path = a.out
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    tmp = Path("/tmp/stage-cli")
    tmp.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["tar", "-xzf", str(a.crate), "-C", str(tmp), "--no-same-owner"], check=True
    )
    shutil.copytree(tmp / f"dogwood-cli-{VERSION}", out)
    published = lock_versions(out / "Cargo.lock")
    for leftover in ("Cargo.lock", "Cargo.toml.orig", ".cargo_vcs_info.json"):
        (out / leftover).unlink(missing_ok=True)
    for name in CRATES:
        shutil.copytree(a.vendor / f"{name}-{VERSION}", out / "crates" / name)
        (out / "crates" / name / ".cargo-checksum.json").unlink()
        for leftover in ("Cargo.toml.orig", ".cargo_vcs_info.json"):
            (out / "crates" / name / leftover).unlink(missing_ok=True)
        add_paths(out / "crates" / name / "Cargo.toml", "../")
    add_paths(out / "Cargo.toml", "crates/")
    arithmetic_by_default(out / "Cargo.toml")
    with (out / "Cargo.toml").open("a") as f:
        f.write('\n[workspace]\nexclude = ["crates"]\n')

    cargo_home = Path("/tmp/stage-cargo-home")
    cargo_home.mkdir(exist_ok=True)
    shutil.copyfile(a.registry_config, cargo_home / "config.toml")
    env = dict(os.environ, CARGO_HOME=str(cargo_home))
    subprocess.run(
        ["cargo", "generate-lockfile", "--offline"], cwd=out, env=env, check=True
    )
    staged = lock_versions(out / "Cargo.lock")
    if staged != published:
        diff = {
            k: (published.get(k), staged.get(k))
            for k in set(published) | set(staged)
            if published.get(k) != staged.get(k)
        }
        print("staged lock differs from the published one:", diff, file=sys.stderr)
        return 1
    print(f"staged {out}: {len(staged)} third-party packages at the published versions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
