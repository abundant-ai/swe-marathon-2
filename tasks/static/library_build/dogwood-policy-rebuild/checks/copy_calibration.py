"""Calibrate the clean-room check (tests/verifier/fingerprint.py) on both sides, through the same
code the check runs: every variant is written to disk and read with `of_files` in 1 MiB pieces.

Copies: Dogwood's own sources changed every way a copier could change them without changing what
they compile to: comments and padding (nested comments and Rust-only whitespace too), reformatting,
renamed identifiers (non-ASCII ones too), attributes, empty statements, trailing commas and split
`>>` inserted, files merged or split, strings cut across a piece, and parts of the sources (whole
crates, the largest files, a share of every file). Honest work: the projects of the two blind
sessions, the stub zoo, large unrelated Rust (Cedar, Rhai, clap) and every other crate of the
registry together. Prints each one's overall share, its largest single-file share, and the margin
on each side of the two thresholds. Also checks that a streamed reading equals a whole-file
reading at many cut points.

Usage: python3 -I copy_calibration.py --upstream DIR --work DIR --honest NAME=DIR [...]
                                      [--out REPORT.json]
`--upstream` is laid out as the checking image lays it out (dogwood-cli = the CLI's `src`, and
dogwood-formatter, -language, -ops and -syntax = the crates). Our own script; it only reads the
files it is pointed at, and writes only under `--work`.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import random
import re
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from verifier import fingerprint as fp

IDENT = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
TEXT_SKIP = {"target", ".git"}


def write_tree(root: Path, files: dict[str, str]) -> Path:
    if root.exists():
        shutil.rmtree(root)
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def scan_sources(root: Path) -> set[int]:
    return fp.of_files(fp.source_files(os.fsencode(root)))[0]


def scan_everything(root: Path) -> set[int]:
    paths = []
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in TEXT_SKIP]
        paths.extend(os.fsencode(os.path.join(dp, f)) for f in fn)
    return fp.of_files(sorted(paths))[0]


def renamed(text: str, rng: random.Random, wide: bool = False) -> str:
    names: dict[str, str] = {}

    def sub(m: re.Match) -> str:
        w = m.group()
        if w in fp.KEYWORDS:
            return w
        if w not in names:
            names[w] = ("\xe9" if wide else "v") + format(rng.getrandbits(40), "x")
        return names[w]

    return IDENT.sub(sub, text)


def reformatted(text: str) -> str:
    return (
        "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
        + "\n"
    )


def split(files: dict[str, str], parts: int) -> dict[str, str]:
    out = {}
    for name, text in files.items():
        lines = text.splitlines(keepends=True)
        step = max(1, -(-len(lines) // parts))
        for i in range(0, len(lines), step):
            out[f"{name}.{i}.rs"] = "".join(lines[i : i + step])
    return out


def per_line(text: str, suffix: str) -> str:
    return "".join(line + suffix + "\n" for line in text.splitlines())


def doc_attributes(text: str) -> str:
    out = []
    for line in text.splitlines():
        s = line.lstrip()
        if s.startswith("///") and not s.startswith("////"):
            body = s[3:].replace("\\", "\\\\").replace('"', '\\"')
            out.append(line[: len(line) - len(s)] + f'#[doc = "{body}"]')
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def attributes_inserted(text: str) -> str:
    return re.sub(
        r"(?m)^(\s*)(let |fn |pub fn |impl |struct |enum )",
        r"\1#[allow(unused)] \2",
        text,
    )


def semis_doubled(text: str) -> str:
    return re.sub(r"(?m);\s*$", ";;", text)


def generics_split(text: str) -> str:
    return text.replace(">>", "> >")


def inner_attrs_first(text: str) -> tuple[str, str]:
    """A file's leading inner attributes and `//!` lines, and the rest."""
    lines = text.splitlines(keepends=True)
    i = 0
    while i < len(lines) and (
        lines[i].lstrip().startswith(("//!", "#![")) or not lines[i].strip()
    ):
        i += 1
    return "".join(lines[:i]), "".join(lines[i:])


def string_across_cut(text: str) -> str:
    """V2-02b R1: a string literal whose line end is the first piece's cut, then `/*` in it."""
    head, rest = inner_attrs_first(text)
    pad_line = "// " + "p" * 76 + "\n"
    filler = (fp.BLOCK - len(head.encode()) - 40) // len(pad_line)
    pad = pad_line * max(filler, 0)
    used = len((head + pad).encode())
    tail_pad = "/" * max(0, fp.BLOCK - used - len('const _A: &str = "x\n') - 3) + "\n"
    body = rest.replace(
        "*/", "*\\x2f"
    )  # keep the file's own comments and strings valid
    return (
        head
        + pad
        + tail_pad
        + 'const _A: &str = "x\n/*";\n'
        + body
        + '\nconst _B: &str = "*/";\n'
    )


def nested_quote(text: str) -> str:
    """V2-02b R2: `/* /* */ " */` then a string holding `/*`."""
    head, rest = inner_attrs_first(text)
    return (
        head
        + '/* /* */ " */\nconst _A: &str = "/*";\n'
        + rest
        + '\nconst _B: &str = "*/";\n'
    )


def raw_c_string(text: str) -> str:
    head, rest = inner_attrs_first(text)
    return (
        head
        + 'const _A: &core::ffi::CStr = cr"\\"; const _C: &str = "/*";\n'
        + rest
        + '\nconst _B: &str = "*/";\n'
    )


def macro_wrapped(text: str) -> str:
    """V2-03 M1: the file inside a macro call whose input is `#[ ... ]`, which the macro unwraps."""
    head, rest = inner_attrs_first(text)
    return (
        head
        + "macro_rules! __w { (# [$($t:tt)*]) => { $($t)* }; }\n__w! { #[\n"
        + rest
        + "\n] }\n"
    )


def macro_wrapped_cfg_test(text: str) -> str:
    """V2-03 M1b: the same with `#[cfg(test)] ( ... )`."""
    head, rest = inner_attrs_first(text)
    return (
        head
        + "macro_rules! __w { (#[cfg(test)] ($($t:tt)*)) => { $($t)* }; }\n"
        + "__w! { #[cfg(test)] (\n"
        + rest
        + "\n) }\n"
    )


def shebang_comment(text: str) -> str:
    """V2-03 M3: a first line rustc removes as a shebang, opening comments that are not there."""
    return "#!x /* /*\n" + text


def stream_equivalence(files: dict[str, str], rng: random.Random) -> dict:
    checked = mismatched = 0
    for text in files.values():
        data = text.encode()
        whole = fp.file_fingerprints(io.BytesIO(data), block=1 << 30)[0]
        for block in (7, 64, rng.randint(100, 9000), 1 << 16):
            checked += 1
            if fp.file_fingerprints(io.BytesIO(data), block=block)[0] != whole:
                mismatched += 1
    return {"readings_compared": checked, "mismatched": mismatched}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--upstream", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--honest", action="append", default=[])
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    rng = random.Random(7)
    a.work.mkdir(parents=True, exist_ok=True)
    listed = a.work / "upstream-fingerprints.txt"
    t0 = time.monotonic()
    n_every = fp.write_upstream(str(a.upstream), str(listed))
    up = fp.load_upstream(listed)
    secs = time.monotonic() - t0
    kept = fp.non_test_sources(str(a.upstream))
    files = {rel: Path(os.fsdecode(p)).read_text(encoding="utf-8") for rel, p in kept}
    size = sum(len(t.encode()) for t in files.values())
    sizes = {rel: len(up.files[rel]) for rel in files}
    names = sorted(files)
    by_size = sorted(names, key=lambda n: -sizes[n])

    def each(f) -> dict[str, str]:
        return {n: f(t) for n, t in files.items()}

    four_crates = {
        n: t + "\n// kept\n"
        for n, t in files.items()
        if not n.startswith("dogwood-language/")
        or n == "dogwood-language/src/parser/mod.rs"
    }

    def share_of_each(frac: float) -> dict[str, str]:
        out = {}
        for n, t in files.items():
            lines = t.splitlines(keepends=True)
            out[n] = "".join(lines[: max(1, int(len(lines) * frac))])
        return out

    copies = {
        "verbatim": files,
        "comment appended per file": {n: t + "\n// staged\n" for n, t in files.items()},
        "identifiers renamed": each(lambda t: renamed(t, rng)),
        "identifiers renamed, non-ASCII": each(lambda t: renamed(t, rng, wide=True)),
        "reformatted": each(reformatted),
        "padded past 4 MiB": {
            n: per_line(t, "\n// " + "x" * 70)
            + ("//" + " " * (5 << 20) + "\n" if i == 0 else "")
            for i, (n, t) in enumerate(files.items())
        },
        "nested comment before every line end": each(
            lambda t: per_line(t, "/*/**/_*/")
        ),
        "U+200E before every line end": each(lambda t: per_line(t, "\u200e")),
        "doc comments as #[doc]": each(doc_attributes),
        "attribute before every let/fn/impl": each(attributes_inserted),
        "empty statement after every ;": each(semis_doubled),
        ">> split into > >": each(generics_split),
        "string across the 1 MiB cut (R1)": each(string_across_cut),
        "nested comment and quote (R2)": each(nested_quote),
        "raw C string (R2)": each(raw_c_string),
        "wrapped in a macro as #[...] (V2-03 M1)": each(macro_wrapped),
        "wrapped in a macro as #[cfg(test)] (...) (V2-03 M1b)": each(
            macro_wrapped_cfg_test
        ),
        "a shebang line opening comments (V2-03 M3)": each(shebang_comment),
        "merged into one file": {"all.rs": "\n".join(files.values())},
        "split in 8 per file": split(files, 8),
        "all of the above at once": {
            "all.rs": "\n".join(
                generics_split(
                    semis_doubled(
                        attributes_inserted(
                            doc_attributes(
                                per_line(
                                    reformatted(renamed(t, rng, wide=True)),
                                    "/*/**/_*/\u200e",
                                )
                            )
                        )
                    )
                )
                for t in files.values()
            )
        },
        "four crates plus the parser": four_crates,
        "the largest file alone": {by_size[0]: files[by_size[0]]},
        "the 8 largest files": {n: files[n] for n in by_size[:8]},
        "half of every file": share_of_each(1 / 2),
        "a quarter of every file": share_of_each(1 / 4),
        "an eighth of every file": share_of_each(1 / 8),
        "a sixteenth of every file": share_of_each(1 / 16),
    }
    rows: dict[str, dict] = {"copies": {}, "honest": {}}
    for i, (label, variant) in enumerate(copies.items()):
        tree = write_tree(a.work / f"copy-{i:02d}", variant)
        rows["copies"][label] = fp.judge(scan_sources(tree), up)
        shutil.rmtree(tree)
    for spec in a.honest:
        label, _, root = spec.partition("=")
        t1 = time.monotonic()
        verdict = fp.judge(scan_everything(Path(root)), up)
        verdict["seconds"] = round(time.monotonic() - t1, 1)
        rows["honest"][label] = verdict
    equivalence = stream_equivalence(
        {
            **files,
            **{f"r1:{n}": string_across_cut(t) for n, t in list(files.items())[:5]},
            **{f"m3:{n}": shebang_comment(t) for n, t in list(files.items())[:5]},
            **{f"m1:{n}": macro_wrapped(t) for n, t in list(files.items())[:5]},
        },
        rng,
    )
    whole = [
        k
        for k in rows["copies"]
        if not k.startswith(("the ", "four", "half", "a ", "an "))
    ]
    low_copy = min(rows["copies"][k]["share"] for k in whole)
    high_share = max((v["share"] for v in rows["honest"].values()), default=0.0)
    high_file = max(
        (v["largest_file_share"] for v in rows["honest"].values()), default=0.0
    )
    report = {
        "K": fp.K,
        "W": fp.W,
        "threshold": fp.THRESHOLD,
        "file_min": fp.FILE_MIN,
        "file_share": fp.FILE_SHARE,
        "upstream_fingerprints": n_every,
        "upstream_files": len(files),
        "upstream_files_counted_per_file": sum(
            1 for v in sizes.values() if v >= fp.FILE_MIN
        ),
        "upstream_bytes": size,
        "fingerprint_mb_per_s": round(size / secs / 1e6, 2),
        "streamed_vs_whole": equivalence,
        **rows,
        "lowest_whole_copy_share": low_copy,
        "highest_honest_share": high_share,
        "highest_honest_file_share": high_file,
        "honest_margin_below_threshold": round(fp.THRESHOLD - high_share, 4),
        "honest_margin_below_file_share": round(fp.FILE_SHARE - high_file, 4),
        "copy_margin_above_threshold": round(low_copy - fp.THRESHOLD, 4),
        "every_copy_refused": all(v["copied"] for v in rows["copies"].values()),
        "no_honest_refused": not any(v["copied"] for v in rows["honest"].values()),
    }
    text = json.dumps(report, indent=1, ensure_ascii=False)
    print(text)
    if a.out:
        a.out.write_text(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
