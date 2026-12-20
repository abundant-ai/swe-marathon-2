"""Equivalence mutants for spec-v2 chapters 06, 07, 08 and 13 (writer B).

Each mutant is a minimal patch to the tag's source (weave v0.7.1, 527ccb37a951) that changes only
one internal detail the rewritten specification no longer states: a detail no user can observe or
derive from the text plus the installed build. Build the mutant and run the cases: a case whose
status or output bytes change hinges on that unstated detail and is dropped from the kept set.

Every mutant keeps the stated behaviour intact. The budgets are raised beyond any kept input
rather than removed, so no allocation grows past what the stated rule already needs; a tie-break
flip still yields a longest common subsequence or a greatest-similarity pairing; the renamed parse
frames are valid identifiers in the same places, so every text parses, or fails to, exactly as
before. The `eq_cut_` mutants are the tag without a rule the text no longer states at all; the
cases they change hinge on the cut rule and are dropped the same way.

Same format and command line as feature_mutants.py: a patch is (path relative to the source root,
old, new); each `old` occurs exactly once in its file, and the patches of one mutant apply in order.

Usage:
  python3 -I equivalence_mutants_B.py SRC_ROOT             check every patch against the tree (reads only)
  python3 -I equivalence_mutants_B.py SRC_ROOT NAME        patch SRC_ROOT in place
  python3 -I equivalence_mutants_B.py SRC_ROOT NAME DEST   copy SRC_ROOT to DEST, then patch the copy
Import: apply_mutant(src_dir, name) patches in place; apply_to_copy(src_dir, name, dest) copies first.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

Patch = tuple[str, str, str]

CORE = "crates/weave-core/src"
DETERMINATE = f"{CORE}/determinate.rs"
ELEMENTS = f"{CORE}/elements.rs"
MERGE = f"{CORE}/merge.rs"
STATEMENT = f"{CORE}/statement.rs"


def rows(*lines: str) -> str:
    """Source lines exactly as the file has them, each ended by a newline."""
    return "".join(f"{line}\n" for line in lines)


# Larger than any cell count a kept case can reach: inputs are at most 9.4 KB, so a version has at
# most about 4,700 statements and a table at most about 22 million cells.
NO_BUDGET = "100_000_000"

MUTANTS: dict[str, dict] = {
    # ---- chapter 6: the statement merge's cell budgets ---------------------------------------
    "eq_fold_lcs_budget": {
        "feature": "EQ",
        "rules": ["SAME-10", "SAME-11"],
        "family": "F4",
        "why": "[SAME-10] (b) no longer states that a side whose statement count times BASE's "
        "exceeds 250,000 is not merged statement by statement. The mutant raises the budget "
        "beyond every kept input, which is the stated rule with no budget. A case that changes "
        "has a statement merge (top level or nested) over more than 250,000 cells.",
        "patches": [
            (
                STATEMENT,
                "const MAX_LCS: usize = 250_000;",
                f"const MAX_LCS: usize = {NO_BUDGET};",
            ),
        ],
    },
    "eq_fold_pair_budget": {
        "feature": "EQ",
        "rules": ["SAME-10", "SAME-11"],
        "family": "F4",
        "why": "[SAME-10] (b) no longer states that unmatched statements of a stretch pair up "
        "only when the stretch's BASE count times the side's count is at most 20,000. The "
        "mutant raises the budget beyond every kept input, which is the stated rule with no "
        "budget. A case that changes has a stretch of more than 20,000 cells.",
        "patches": [
            (
                STATEMENT,
                "const MAX_CELLS: usize = 20_000;",
                f"const MAX_CELLS: usize = {NO_BUDGET};",
            ),
        ],
    },
    # ---- chapter 6: how pair similarities are summed and tied ---------------------------------
    "eq_fold_score_scale": {
        "feature": "EQ",
        "rules": ["SAME-10"],
        "family": "F4",
        "why": "[SAME-10] (b) no longer states that a pair's similarity counts as "
        "trunc(s x 1,000,000) when totals are compared (kept: the pairing of greatest total "
        "similarity, each pair at least 0.4). The mutant scales by 1,000,000,000, so totals "
        "that truncation made equal, or ordered the wrong way, now compare more finely. A case "
        "that changes picks between two pairings whose totals differ by less than the "
        "truncation error.",
        "patches": [
            (
                STATEMENT,
                "Some((s * 1_000_000.0) as i64)",
                "Some((s * 1_000_000_000.0) as i64)",
            ),
        ],
    },
    "eq_fold_pair_ties": {
        "feature": "EQ",
        "rules": ["SAME-10"],
        "family": "F4",
        "why": "[SAME-10] (b) no longer states how two pairings of equal total similarity are "
        "told apart (removed: 'ties take a pair, then advance BASE'). The mutant skips a pair "
        "on a tie and, when skipping, advances the side on a tie; the result is still an "
        "order-keeping pairing of greatest total similarity. A case that changes has two such "
        "pairings in one stretch.",
        "patches": [
            (
                STATEMENT,
                "if s + dp[at(i + 1, j + 1)] >= dp[at(i + 1, j)].max(dp[at(i, j + 1)]) {",
                "if s + dp[at(i + 1, j + 1)] > dp[at(i + 1, j)].max(dp[at(i, j + 1)]) {",
            ),
            (
                STATEMENT,
                "if dp[at(i + 1, j)] >= dp[at(i, j + 1)] {",
                "if dp[at(i + 1, j)] > dp[at(i, j + 1)] {",
            ),
        ],
    },
    # ---- chapters 6 and 7: which longest common subsequence is taken --------------------------
    "eq_fold_lcs_ties": {
        "feature": "EQ",
        "rules": ["SAME-10", "SAME-11"],
        "family": "F4",
        "why": "[SAME-10] (b) no longer states which of several largest order-keeping sets of "
        "equal-key statements is matched (removed: 'read from the front: equal keys pair; else "
        "BASE advances unless advancing the side keeps a longer one'). The mutant advances the "
        "side when both choices keep the same length; the set is still as large as possible. A "
        "case that changes has statements with repeated keys that can be matched two ways.",
        "patches": [
            (
                STATEMENT,
                "} else if table[at(i + 1, j)] >= table[at(i, j + 1)] {",
                "} else if table[at(i + 1, j)] > table[at(i, j + 1)] {",
            ),
        ],
    },
    "eq_elem_lcs_ties": {
        "feature": "EQ",
        "rules": ["ELEM-7"],
        "family": "F6",
        "why": "[ELEM-7] (b) no longer states which of several largest order-keeping sets of "
        "equal collapsed texts a sequence or statement collection matches (removed: 'read as in "
        "[SAME-10]', the front-first tie-break). The mutant advances the side when both choices "
        "keep the same length. A case that changes has sequence or statement elements with "
        "repeated collapsed texts that can be matched two ways.",
        "patches": [
            (
                ELEMENTS,
                "} else if dp[i + 1][j] >= dp[i][j + 1] {",
                "} else if dp[i + 1][j] > dp[i][j + 1] {",
            ),
        ],
    },
    # ---- chapter 7: the names inside the parse frames ----------------------------------------
    "eq_elem_frames": {
        "feature": "EQ",
        "rules": ["ELEM-2"],
        "family": "F6",
        "why": "[ELEM-2] (b) no longer states the text a fragment is wrapped in to parse "
        "(removed: `package weave_fragment`, `class WeaveFragment {`, `function weaveFragment() "
        "{`; kept: read after a package clause, as a class body, then as a function body). The "
        "mutant renames the package, class and function, which parse wherever the originals do "
        "and are removed the same way. A case that changes depends on the frame's names, for "
        "instance a fragment that mentions one of them.",
        "patches": [
            (
                ELEMENTS,
                '("package weave_fragment\\n", "")',
                '("package weave_fragment_eq\\n", "")',
            ),
            (
                ELEMENTS,
                '("class WeaveFragment {\\n", "\\n}\\n")',
                '("class WeaveFragmentEq {\\n", "\\n}\\n")',
            ),
            (
                ELEMENTS,
                '("function weaveFragment() {\\n", "\\n}\\n")',
                '("function weaveFragmentEq() {\\n", "\\n}\\n")',
            ),
        ],
    },
    # ---- chapter 8: the layout of a one-line import that gains names --------------------------
    "eq_imp6_oneline_layout": {
        "feature": "EQ",
        "rules": ["IMP-6"],
        "family": "F7",
        "why": "[IMP-6] (b) no longer states how a one-line statement of OURS that gains THEIRS' "
        "names is laid out (removed: kept as the trimmed line up to ` import ` with the names "
        "joined by `, `; 4 spaces of indentation when THEIRS' multi-line statement has no second "
        "line). The mutant joins the names by `,` and uses 5 spaces, as for OURS' own multi-line "
        "statements. A case that changes has such a statement.",
        "patches": [
            (
                MERGE,
                'result_parts.push(format!("{}{}", prefix, final_specs.join(", ")));',
                'result_parts.push(format!("{}{}", prefix, final_specs.join(",")));',
            ),
            (
                MERGE,
                rows(
                    "                                        } else {",
                    '                                            "    "',
                    "                                        };",
                ),
                rows(
                    "                                        } else {",
                    '                                            "     "',
                    "                                        };",
                ),
            ),
        ],
    },
    # ---- rules cut from the text (review round 2): the tag without them ------------------------
    "eq_cut_d0": {
        "feature": "EQ",
        "rules": ["RULE-D0"],
        "family": "F9",
        "why": "[RULE-D0] is cut (the two sides wrote equal lines in a region: those lines). It "
        "is redundant: equal sides each carry the other ([RULE-D1]), which then answers the same "
        "lines. The mutant skips it, so the regions it answered go to [RULE-D1]. No case should "
        "change; one that does hinges on the cut rule.",
        "patches": [
            (
                DETERMINATE,
                "        let (pick, rule) = if a == b {",
                "        let (pick, rule) = if false && a == b {",
            ),
        ],
    },
    "eq_cut_use_imports": {
        "feature": "EQ",
        "rules": ["IMP-3", "IMP-5", "IMP-6"],
        "family": "F7",
        "why": "[IMP-3] and [IMP-5] no longer name the Rust `use ` import form, nor the Java "
        "`import static ` module path; neither is valid in a `.py`, `.ts` or `.go` file. The "
        "mutant stops reading a `use ` line as an import line and skips both module-path "
        "forms. A case that changes holds such a line.",
        "patches": [
            (MERGE, '        || trimmed.starts_with("use ")\n', ""),
            (
                MERGE,
                '            let rest = rest.strip_prefix("static ").unwrap_or(rest);',
                "            let rest = rest;",
            ),
            (
                MERGE,
                '        if let Some(rest) = trimmed.strip_prefix("use ") {',
                '        if let Some(rest) = trimmed.strip_prefix("use ").filter(|_| false) {',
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
