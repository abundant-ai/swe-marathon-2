"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

usage: python3 -I scripts/package.py --private DIR --oracle DIR [--output DIR] [--check-only]

The bundle holds only what the task runner and the two images read: `task.toml`, `instruction.md`,
`environment/` (its Dockerfile, the docs, the editor's contract, the example programs and their
recorder and runner, the licence meter with its build-time checks, and the pack step), `tests/` (the checker, its Dockerfile,
the recorder and the private case pairs) and `solution/` (`solve.sh`, `roc-check`, `check-only.py`,
`ATTRIBUTION.txt`, and the inputs of the reference build staged from outside the repository). The
README, `scripts/`, `checks/` and `experiment/` stay out.

Needs, from the private folder (outside this repository): cases.jsonl (the case pairs). Each pair
is shipped with only what the recording reads: its id, family, the clean and broken programs, and
each planted problem's marker, title, path, line and column.

Needs, from the oracle folder (outside this repository): roc-src/ (Roc 0.1.0's source, the package
paths of its build.zig.zon at the tag's commit), zig/zig-x86_64-linux-0.17.1.tar.xz (the official
toolchain) and zig-packages/ (the pinned Zig packages that source fetches). Each is checked against
the digests below before it is staged as solution/roc-src/, solution/zig/ and solution/zig-packages/.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle
goes to OUTPUT/flat/<first 12 hex digits>/<task slug>/, so packaging twice gives the same folder.
"""

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".DS_Store", ".git", ".ruff_cache"}
# Roc 0.1.0 (tag 0.1.0, commit ee835686f9eae076bee7422c26e7cf8deb20aa0e): SHA-256 over the sorted
# "path<TAB>bytes<TAB>git blob SHA-1" lines of build.zig, build.zig.zon, src/, vendor/, LICENSE and
# legal_details (1,360 files, 59,878,205 bytes).
ROC_SOURCE_LIST = "fc6d29e4bd410b475daeee4db756a3e54a6ebec58bff5004bac0a6cd6aafbe5a"
ROC_SOURCE_FILES = 1360
ZIG = (
    "zig-x86_64-linux-0.17.1.tar.xz",
    "3581863e3cbcfd0fce0efc682ce7e9e93da96668a977791d356a26d2a7e9b17a",
)
ZIG_PACKAGES = {
    "N-V-__8AAGxifwAAGwXwvsnl_aOXFGLZTeYCu0WBhuEXr96u.tar.gz": "877e6ef8aa8fb1cf71650ef126ed793387ad3e7048337dcd5151b834accc647c",
    "bytebox-0.0.1-SXc2sdymDwDisdVtvnk6RwklNLD8_0tN9QeOk-beQvJB.tar.gz": "d2d3ffc3918b43af4a4c8f83216381dcbc0243cc358b5e001a98eba9d83d27f6",
    "stable_array-0.1.0-3ihgvVtnAADGV_7qnu3FIy1wTYraU_qBy17aAAOAREAx.tar.gz": "4a7c6c57607adf94bc3f1a65e9972cafaacd2e9cb4a0bc68b8ed54c27f7e6369",
    "zstd-1.5.7-1-KEItkAMwAAD6OKY3m0OOmXG7aL-aLUfrDqbP5J5oYapU.tar.gz": "65aee2f1da100e5cf08d2726f061aac7068eeea055cf6dfe2aa8579321c1b62f",
}
EXECUTABLE = {
    "solution/solve.sh",
    "solution/roc-check",
    "tests/test.sh",
    "environment/pack/pack-rebuild",
    "environment/licence/licence-checks.sh",
}


PAIR_FIELDS = ("pair", "family", "clean", "broken")
EDIT_FIELDS = ("marker", "title", "path", "line", "col")


def export_cases(data):
    """The case pairs reduced to what tests/record.py reads, one JSON object per line."""
    out = []
    for line in data.decode("utf-8").splitlines():
        if not line.strip():
            continue
        pair = json.loads(line)
        row = {k: pair[k] for k in PAIR_FIELDS}
        row["edits"] = [{k: e[k] for k in EDIT_FIELDS} for e in pair["edits"]]
        out.append(json.dumps(row, sort_keys=True, ensure_ascii=False))
    return ("\n".join(out) + "\n").encode("utf-8")


def wanted(rel):
    return not (SKIP_PARTS.intersection(rel.parts) or rel.suffix == ".pyc")


def oracle_inputs(oracle):
    """The reference build's inputs, each checked against its pinned digest."""
    out = {}
    src = oracle / "roc-src"
    lines = []
    for path in sorted(src.rglob("*")):
        if path.is_symlink():
            raise SystemExit(f"a link in the Roc source: {path}")
        if path.is_file():
            rel = path.relative_to(src).as_posix()
            data = path.read_bytes()
            blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
            lines.append(f"{rel}\t{len(data)}\t{blob}\n")
            out[f"solution/roc-src/{rel}"] = data
    lines.sort()
    got = hashlib.sha256("".join(lines).encode()).hexdigest()
    if len(lines) != ROC_SOURCE_FILES or got != ROC_SOURCE_LIST:
        raise SystemExit(
            f"roc-src is not Roc 0.1.0's source ({len(lines)} files, list {got})"
        )
    name, want = ZIG
    data = (oracle / "zig" / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != want:
        raise SystemExit(f"{name} does not have the published digest")
    out[f"solution/zig/{name}"] = data
    found = sorted(p.name for p in (oracle / "zig-packages").iterdir())
    if found != sorted(ZIG_PACKAGES):
        raise SystemExit(f"zig-packages holds {found}")
    for name, want in ZIG_PACKAGES.items():
        data = (oracle / "zig-packages" / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != want:
            raise SystemExit(f"{name} does not have its pinned digest")
        out[f"solution/zig-packages/{name}"] = data
    return out


def collect(private, oracle):
    cases = private / "cases.jsonl"
    if not cases.exists():
        raise SystemExit(f"missing {cases}")
    content = {
        "task.toml": (TASK / "task.toml").read_bytes(),
        "instruction.md": (TASK / "instruction.md").read_bytes(),
        "tests/private/cases.jsonl": export_cases(cases.read_bytes()),
    }
    for top in ("environment", "tests", "solution"):
        for path in sorted((TASK / top).rglob("*")):
            rel = path.relative_to(TASK)
            if path.is_symlink():
                raise SystemExit(f"a link in the bundle: {rel}")
            if path.is_file() and wanted(rel) and rel.parts[:2] != ("tests", "private"):
                if rel.parts[0] == "solution" and len(rel.parts) > 2:
                    raise SystemExit(f"staged material in the repository: {rel}")
                content[str(rel)] = path.read_bytes()
    content.update(oracle_inputs(oracle))
    return content


def digest(content):
    files = {k: hashlib.sha256(v).hexdigest() for k, v in sorted(content.items())}
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--private", required=True)
    ap.add_argument("--oracle", required=True)
    ap.add_argument("--output", default=str(TASK / "experiment" / "bundles"))
    ap.add_argument("--check-only", action="store_true")
    a = ap.parse_args()
    content = collect(Path(a.private), Path(a.oracle))
    h = digest(content)
    total = sum(len(v) for v in content.values())
    print(json.dumps({"hash": h, "files": len(content), "bytes": total}))
    if a.check_only:
        return 0
    out = Path(a.output) / "flat" / h[:12] / TASK.name
    if out.exists():
        shutil.rmtree(out)
    for rel, data in content.items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        p.chmod(0o755 if rel in EXECUTABLE else 0o644)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
