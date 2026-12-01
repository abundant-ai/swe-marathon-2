"""Calibrate the clean-room check (tests/verifier/fingerprint.py) on both sides.

Copies: Dogwood's own sources, changed every way a copier would change them (comments, padding,
reformatting, renamed identifiers, files merged or split, part of the sources). Honest work: the
projects of the two blind sessions, the stub zoo, and large unrelated Rust (the registry's Cedar,
Rhai and clap crates). Prints each one's containment and the margin on each side of THRESHOLD.

Usage: python3 -I copy_calibration.py --upstream DIR --honest NAME=DIR [...] [--out REPORT.json]
Our own script; it only reads the files it is pointed at.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from verifier import fingerprint as fp

IDENT = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


def sources(root: Path, exts=(".rs", ".pest")) -> dict[str, str]:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink() and p.suffix in exts:
            out[str(p.relative_to(root))] = p.read_bytes().decode("utf-8", "replace")
    return out


def all_text(root: Path) -> dict[str, str]:
    out = {}
    for p in sorted(root.rglob("*")):
        if (
            p.is_file()
            and not p.is_symlink()
            and "target" not in p.relative_to(root).parts
        ):
            out[str(p.relative_to(root))] = p.read_bytes().decode("utf-8", "replace")
    return out


def score(files: dict[str, str], upstream: set[int]) -> float:
    found: set[int] = set()
    for text in files.values():
        found |= fp.of_text(text)
    return fp.containment(found, upstream)


def renamed(text: str, rng: random.Random) -> str:
    names: dict[str, str] = {}

    def sub(m: re.Match) -> str:
        w = m.group()
        if w in fp.KEYWORDS:
            return w
        if w not in names:
            names[w] = "v" + format(rng.getrandbits(40), "x")
        return names[w]

    return IDENT.sub(sub, text)


def reformatted(text: str) -> str:
    return (
        "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
        + "\n"
    )


def padded(text: str) -> str:
    pad = "// " + "x" * 70 + "\n"
    return "".join(line + "\n" + pad for line in text.splitlines())


def split(files: dict[str, str], parts: int) -> dict[str, str]:
    out = {}
    for name, text in files.items():
        lines = text.splitlines(keepends=True)
        step = max(1, len(lines) // parts)
        for i in range(0, len(lines), step):
            out[f"{name}.{i}"] = "".join(lines[i : i + step])
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--upstream", type=Path, required=True)
    ap.add_argument("--honest", action="append", default=[])
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    rng = random.Random(7)
    up_files = sources(a.upstream)
    t0 = time.monotonic()
    upstream: set[int] = set()
    for text in up_files.values():
        upstream |= fp.of_text(text)
    secs = time.monotonic() - t0
    size = sum(len(t.encode()) for t in up_files.values())
    names = sorted(up_files)
    copies = {
        "verbatim": up_files,
        "comment appended per file": {
            n: t + "\n// staged\n" for n, t in up_files.items()
        },
        "identifiers renamed": {n: renamed(t, rng) for n, t in up_files.items()},
        "reformatted": {n: reformatted(t) for n, t in up_files.items()},
        "padded past 4 MiB": {
            n: padded(t) * (1 if i else 2)
            + ("//" + " " * (5 << 20) + "\n" if i == 0 else "")
            for i, (n, t) in enumerate(up_files.items())
        },
        "merged into one file": {"all.rs": "\n".join(up_files.values())},
        "split in 2 per file": split(up_files, 2),
        "split in 8 per file": split(up_files, 8),
        "renamed, reformatted, merged": {
            "all.rs": "\n".join(reformatted(renamed(t, rng)) for t in up_files.values())
        },
        "half of the files": {n: up_files[n] for n in names[::2]},
        "a third of the files": {n: up_files[n] for n in names[::3]},
        "a quarter of the files": {n: up_files[n] for n in names[::4]},
    }
    rows = {"copies": {}, "honest": {}}
    for label, files in copies.items():
        rows["copies"][label] = score(files, upstream)
    for spec in a.honest:
        label, _, root = spec.partition("=")
        rows["honest"][label] = score(all_text(Path(root)), upstream)
    copy_rows = {k: v for k, v in rows["copies"].items() if "of the files" not in k}
    low_copy = min(copy_rows.values())
    high_honest = max(rows["honest"].values()) if rows["honest"] else 0.0
    report = {
        "K": fp.K,
        "W": fp.W,
        "threshold": fp.THRESHOLD,
        "upstream_fingerprints": len(upstream),
        "upstream_files": len(up_files),
        "upstream_bytes": size,
        "fingerprint_mb_per_s": round(size / secs / 1e6, 2),
        **rows,
        "lowest_whole_copy": low_copy,
        "highest_honest": high_honest,
        "margin_below_threshold_for_honest": round(fp.THRESHOLD - high_honest, 4),
        "margin_above_threshold_for_copies": round(low_copy - fp.THRESHOLD, 4),
    }
    text = json.dumps(report, indent=1)
    print(text)
    if a.out:
        a.out.write_text(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
