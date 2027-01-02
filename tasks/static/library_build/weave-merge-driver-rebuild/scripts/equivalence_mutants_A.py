"""Equivalence mutants for spec-v2 chapters 02, 03, 04, 09, 11, 12 and 15 (writer A).

Each mutant is a minimal patch to the tag's source (weave v0.7.1, 527ccb37a951) that changes only
one internal detail the rewritten specification no longer states: a detail no user can observe or
derive from the text plus the installed build. Build the mutant and run the cases: a case whose
status or output bytes change hinges on that unstated detail and is dropped from the kept set.

Same format and command line as feature_mutants.py: a patch is (path relative to the source root,
old, new); each `old` occurs exactly once in its file, and the patches of one mutant apply in order.

Usage:
  python3 -I equivalence_mutants_A.py SRC_ROOT             check every patch against the tree (reads only)
  python3 -I equivalence_mutants_A.py SRC_ROOT NAME        patch SRC_ROOT in place
  python3 -I equivalence_mutants_A.py SRC_ROOT NAME DEST   copy SRC_ROOT to DEST, then patch the copy
Import: apply_mutant(src_dir, name) patches in place; apply_to_copy(src_dir, name, dest) copies first.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

Patch = tuple[str, str, str]

CORE = "crates/weave-core/src"
MATCH = f"{CORE}/v2/match_phase.rs"
MERGE = f"{CORE}/merge.rs"
VERIFY = f"{CORE}/verify.rs"
BINDING = f"{CORE}/binding.rs"


def rows(*lines: str) -> str:
    """Source lines exactly as the file has them, each ended by a newline."""
    return "".join(f"{line}\n" for line in lines)


MUTANTS: dict[str, dict] = {
    # ---- chapter 3: the name adjustments, cut from [ENT-3] --------------------------------------
    "eq_name_adjust": {
        "feature": "EQ",
        "rules": ["ENT-3"],
        "family": "F3",
        "why": "[ENT-3] no longer states rule (a): in a name containing `'`, each `'` is deleted "
        "with the letters, digits and `_` after it and the commas and spaces around it, then "
        "every `<>` is deleted and the result trimmed (Rust lifetimes). The name is now the name "
        "sem-core reports. The mutant keeps every name as sem-core reports it; a case that "
        "changes has a definition name containing `'`.",
        "patches": [
            (
                MATCH,
                rows(
                    "fn erase_lifetimes(name: &str) -> String {",
                    "    if !name.contains('\\'') {",
                ),
                rows(
                    "fn erase_lifetimes(name: &str) -> String {",
                    "    if true || !name.contains('\\'') {",
                ),
            ),
        ],
    },
    "eq_unnamed_rule": {
        "feature": "EQ",
        "rules": ["ENT-3", "ENT-6"],
        "family": "F2",
        "why": "[ENT-3] no longer states rule (b): a definition named `_` (Go `var _`, a JSON key "
        '`"_"`) is named `_#` and 16 hexadecimal digits of Rust\'s '
        "`std::collections::hash_map::DefaultHasher::new()` hash of its trimmed text, so it is "
        "identified by its text, its name occurs in no text, and several such names sort by hash. "
        "The mutant keeps the name `_`. A case that changes has a top-level `_` definition; the "
        "generators write none, so 0 kept cases are expected.",
        "patches": [
            (
                MATCH,
                rows(
                    "fn name_the_unnameable(name: &str, content: &str) -> String {",
                    '    if name != "_" {',
                ),
                rows(
                    "fn name_the_unnameable(name: &str, content: &str) -> String {",
                    '    if true || name != "_" {',
                ),
            ),
        ],
    },
    # ---- chapter 3: the placeholder of normalized text -------------------------------------------
    "eq_placeholder": {
        "feature": "EQ",
        "rules": ["ENT-6"],
        "family": "F3",
        "why": "[ENT-6] no longer names the placeholder that replaces a definition's own name in "
        "its normalized text (removed: `__ENTITY__`); it now says only that the placeholder "
        "occurs in no text. The mutant uses `\\u{1}placeholder\\u{1}` instead. A case that "
        "changes has a definition whose text contains `__ENTITY__`, so whether two definitions "
        "say the same thing hinged on the removed spelling.",
        "patches": [
            (
                MATCH,
                rows(
                    "            let normalized = replace_at_word_boundaries(&raw.content,"
                    ' &raw.name, "__ENTITY__");'
                ),
                rows(
                    "            let normalized = replace_at_word_boundaries(&raw.content,"
                    ' &raw.name, "\\u{1}placeholder\\u{1}");'
                ),
            ),
        ],
    },
    # ---- chapter 12: the order of the fail-closed checks ------------------------------------------
    "eq_check_order": {
        "feature": "EQ",
        "rules": ["GATE-2"],
        "family": "F8",
        "why": "[GATE-2] no longer states the order of the checks (removed: markers, lines, data, "
        "declarations, then iota, the first failure deciding); it now says that any failing "
        "check refuses the result and that which one fails changes nothing written. The mutant "
        "runs them in reverse: iota first, then declarations, prose, data, markers and lines. "
        "A case that changes hinges on the removed order.",
        "patches": [
            (
                VERIFY,
                rows(
                    "    markers(merged)",
                    "        .or_else(|| {",
                    "            let rename = |text: &str| {",
                ),
                rows(
                    "    declarations(base, ours, theirs, merged, file_path, registry)",
                    "        .or_else(|| prose(base, ours, theirs, file_path))",
                    "        .or_else(|| structured_data(Some(ours), Some(theirs), merged,"
                    " file_path))",
                    "        .or_else(|| markers(merged))",
                    "        .or_else(|| {",
                    "            let rename = |text: &str| {",
                ),
            ),
            (
                VERIFY,
                rows(
                    "            lines(&b, &o, &t, merged, &kept)",
                    "        })",
                    "        .or_else(|| structured_data(Some(ours), Some(theirs), merged,"
                    " file_path))",
                    "        .or_else(|| prose(base, ours, theirs, file_path))",
                    "        .or_else(|| declarations(base, ours, theirs, merged, file_path,"
                    " registry))",
                    "}",
                ),
                rows(
                    "            lines(&b, &o, &t, merged, &kept)",
                    "        })",
                    "}",
                ),
            ),
            (
                MERGE,
                rows(
                    "        crate::verify::verify(base, ours, theirs, merged, file_path,"
                    " registry, renames)",
                    "            .or_else(|| iota_refusal(base, ours, theirs, merged, file_path,"
                    " host))",
                ),
                rows(
                    "        iota_refusal(base, ours, theirs, merged, file_path, host).or_else(|| {",
                    "            crate::verify::verify(base, ours, theirs, merged, file_path,"
                    " registry, renames)",
                    "        })",
                ),
            ),
        ],
    },
    # ---- chapter 3: overlapping occurrences, cut from [ENT-6] -----------------------------------
    "eq_overlap": {
        "feature": "EQ",
        "rules": ["ENT-6", "BIND-1", "GATE-LINES-4"],
        "family": "F3",
        "why": "[ENT-6] no longer states how overlapping occurrences are handled when a name is "
        "replaced at word boundaries (removed: occurrences are taken from the left, a replaced one "
        "is never overlapped, a refused one does not hide an overlapping one). The mutant resumes "
        "the search after the whole refused occurrence instead of one character on. A case that "
        "changes has a name that overlaps itself next to a refused occurrence.",
        "patches": [
            (
                BINDING,
                rows("            search = i + first_char_len;"),
                rows("            search = i + needle.len();"),
            ),
        ],
    },
    # ---- chapter 12: the NUL-byte exemption, cut from [GATE-12] -----------------------------------
    "eq_keys_nul_skip": {
        "feature": "EQ",
        "rules": ["GATE-12"],
        "family": "F8",
        "why": "[GATE-12] no longer states that the key backstop is skipped when one of the four "
        "texts has a NUL byte among its first 8,192 bytes. The mutant drops that exemption. A case "
        "that changes has a clean result with a NUL in its first 8,192 bytes while every input "
        "has none there, and a key stated too often.",
        "patches": [
            (
                MERGE,
                rows(
                    "        .any(|t| is_binary(t) || (t.len() > STRUCTURE_LIMIT_BYTES"
                    " && !keyed_code(file_path)))"
                ),
                rows(
                    "        .any(|t| t.len() > STRUCTURE_LIMIT_BYTES && !keyed_code(file_path))"
                ),
            ),
        ],
    },
}


def read(path: Path) -> str:
    """A source file's text, byte for byte (no newline translation)."""
    return path.read_bytes().decode("utf-8")


def patched_texts(src_dir: str | Path, name: str) -> dict[Path, str]:
    """The mutant's files with every edit applied in memory, in order; stops on a bad `old`."""
    if name not in MUTANTS:
        raise SystemExit(f"unknown mutant {name!r}; known: {', '.join(MUTANTS)}")
    root = Path(src_dir)
    patches = MUTANTS[name]["patches"]
    texts = {root / rel: read(root / rel) for rel, _, _ in patches}
    for i, (rel, old, new) in enumerate(patches, 1):
        path = root / rel
        found = texts[path].count(old)
        if found != 1:
            head = old.splitlines()[0].strip()
            raise SystemExit(
                f"{name} {i}/{len(patches)} {rel}: expected one {head!r}, found {found}"
            )
        texts[path] = texts[path].replace(old, new)
    return texts


def apply_mutant(src_dir: str | Path, name: str) -> list[Path]:
    """Patch the tree at src_dir in place; nothing is written on error."""
    root = Path(src_dir)
    texts = patched_texts(root, name)
    for path, text in texts.items():
        path.write_bytes(text.encode("utf-8"))
        print(f"patched {path.relative_to(root)}")
    return list(texts)


def apply_to_copy(src_dir: str | Path, name: str, dest: str | Path) -> Path:
    """Copy the tree at src_dir to dest (which must not exist yet) and patch the copy."""
    patched_texts(src_dir, name)
    target = Path(dest)
    shutil.copytree(Path(src_dir), target, symlinks=True)
    apply_mutant(target, name)
    return target


def check(src_dir: str | Path) -> int:
    """Print one line per patch (occurrences in the tag, then in order); return the failures."""
    root = Path(src_dir)
    failures = 0
    for name, mutant in MUTANTS.items():
        patches = mutant["patches"]
        texts: dict[Path, str] = {}
        for i, (rel, old, new) in enumerate(patches, 1):
            path = root / rel
            where = f"{name} {i}/{len(patches)} {rel}"
            if not path.is_file():
                print(f"FAIL {where}: no such file")
                failures += 1
                continue
            pristine = read(path)
            current = texts.get(path, pristine)
            in_tag, in_order = pristine.count(old), current.count(old)
            ok = in_tag == 1 and in_order == 1 and old != new
            if in_order == 1:
                texts[path] = current.replace(old, new)
            if not ok:
                failures += 1
            head = old.splitlines()[0].strip()
            print(
                f"{'ok  ' if ok else 'FAIL'} {where}: {in_tag} in the tag, "
                f"{in_order} in order | {head}"
            )
        if mutant["feature"] != "EQ":
            print(f"FAIL {name}: feature is {mutant['feature']!r}, not 'EQ'")
            failures += 1
    print(
        f"{len(MUTANTS)} mutants, {sum(len(m['patches']) for m in MUTANTS.values())} patches; "
        f"{failures} failing"
    )
    return failures


def main() -> None:
    """Check every patch (one argument), or apply one mutant in place or to a copy at DEST."""
    args = sys.argv[1:]
    if len(args) == 1:
        raise SystemExit(1 if check(args[0]) else 0)
    if len(args) == 2:
        apply_mutant(args[0], args[1])
    elif len(args) == 3:
        apply_to_copy(args[0], args[1], args[2])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
