# Dogwood policy tool rebuild: v2, after the platform audit of v1 (2026-12-01)

v1 (task `swe-m2_software-engineering_dogwood-policy-rebuild-81b6aa37`, bundle `8747be347aaa`) had
clean baselines on unikraft, Archil and Modal: oracle 1.0 and nop 0 on each. Its pre-trial audit
returned **reject** under verdict rule v3, with four open findings, and every open finding blocks.
v2 closes each finding's whole class. The full findings are in harbor-lh
`ops/swe-marathon-v2/qa/dogwood/platform-v1/findings-api.json`.

## The findings and what v2 does

**#1, high: the clean-room check was bypassed by one appended comment line or by padding a file
past 4 MiB, and `overlap()` never changed the score.**
- A submission that is substantially Dogwood's own code now scores 0, however it was changed.
- Two independent reviews of v2's first draft (bundle `ebbf2c004b87`) broke that draft in the
  same class, and the final v2 closes each way they found:
  - its regex tokenizer read Rust unlike the compiler: nested comments, U+200E, `cr"\"`, and a
    string cut across a 1 MiB piece each brought a copy to 0.0003-0.0046;
  - its time was quadratic on unclosed openers, with no time check inside a file;
  - the scan of build output never saw anything, since the build's folder was gone by then;
  - a timed-out build-output scan was accepted;
  - a procedural macro could decode Dogwood's source into tokens that never exist on disk;
  - a copy of every crate but one, plus the parser, passed under the 10% bar (0.0726).
- A third round on the next draft (bundle `e31fdac86818`) broke it again, still in the same class:
  - on cargo 1.100 the dependency-file half read nothing (rustc's per-crate files are no longer
    under `target/release/deps`), shown by the real-image gate;
  - a one-line `macro_rules!` wrapper (`__w! { #[ … ] }`, or `#[cfg(test)] ( … )`) hid every file,
    because attributes and `#[cfg(test)]` items were dropped even inside a macro's input;
  - names could point cargo's list away from what rustc compiled (a trailing `:`, a line break,
    `/proc/self/cwd/...`);
  - a first line `#!x /* /*`, which rustc removes as a shebang, made the whole file a comment;
  - and two comments in the grader cited notes that do not ship.
- A final re-check of that version confirmed every earlier must-fix closed and found two more,
  both fixed:
  - a dependency file over the cap with multi-byte names was read cut short (a byte cap compared
    with a character count); it is now unreadable, and so is one that is not UTF-8;
  - a package of the project's own put in a registry crate's place by `[patch]` or `[replace]`
    would run inside the registry's build-time code; it is now refused, whether cargo lists it
    by its path or under the registry crate's name with its manifest in the project, and so is
    a package listing without a dependency graph (HANDOVER says so).
  A macro named by a word that is a keyword elsewhere (`union!`) is now read as a macro call too.
- **The check now has three parts** (DESIGN section 2):
  1. a file that is the release build or one of Dogwood's source files refuses the submission
     (unchanged);
  2. **no code of the project's own runs while it builds.** Cargo starts outside the project, so
     its `.cargo` configuration and toolchain file are not read, and `cargo metadata` refuses a
     project whose own packages have a build script or a procedural macro. HANDOVER states this
     as the release machines' rule. It closes decoding at build time whole, including what no
     file scan can see;
  3. **Dogwood's code in substance** (`tests/verifier/fingerprint.py`, rewritten). A lexer splits
     Rust by rustc's lexer's rules (shebang included), keeps its state between pieces and is
     linear in time. A normaliser drops comments, spacing, attributes of at most 24 tokens, empty
     statements and trailing commas, but keeps every token inside a macro's input and every
     longer attribute. Winnowed 40-token fingerprints are read from every file the compiler read
     for the project (cargo's one-line list beside each artifact, read strictly) and every `.rs`
     and `.pest` file, and compared with Dogwood's non-test fingerprints, listed file by file
     (`#[cfg(test)]` items are left out of that list only). The bar is 3% overall or half of any
     file with 200 or more fingerprints. The scan's 300 s budget starts before the list is read
     and is checked between pieces. It refuses on an unfinished scan, an unreadable list, a
     listed name inside the project that is not there, a name outside the project, the
     registry, the toolchain and cargo's output, or a successful build that lists no file of
     the project. Project names the list cannot carry (a control character, a space character
     other than the plain space, a backslash) are refused before the build, as HANDOVER states.
- **Calibration** (`checks/copy_calibration.py`, through the shipped `of_files`):

  | Input | Overall | Largest file |
  | --- | --- | --- |
  | Whole copies, every edit (25 kinds, the three reviews' constructions among them, all at once too) | 0.92-0.997 | 0.99-1.0 |
  | Every crate but dogwood-language plus its parser, stamped | 0.124 | 1.0 |
  | The largest file alone / the 8 largest | 0.074 / 0.40 | 1.0 |
  | Half / a quarter / an eighth / a sixteenth of every file | 0.59 / 0.27 / 0.12 / 0.043 | 1.0 / 0.70 / 0.32 / 0.15 |
  | The Opus probe's project / the Fable probe's project | 0.0037 / 0.0021 | 0.084 / 0.087 |
  | The stub zoo | 0 | 0 |
  | cedar-policy-core / cedar-policy / rhai / clap_builder | at most 0.0032 | at most 0.094 |
  | Every other crate of the registry together (171 crates, 106 MB) | 0.0101 | 0.111 |

  Every copy is refused and no honest input is. Honest work stays 0.020 below the 3% threshold
  even with the whole registry vendored (the blind sessions' projects 0.026 below it) and 0.39
  below the per-file half. Whole copies sit 0.89 above. A streamed reading equals a whole-file
  reading in 380 of 380 comparisons at random cut sizes. Ordinary Rust reads at about 4.5 MB/s,
  and 8 MiB of unclosed openers in under a second.
- The stated limit: a program that rewrites Dogwood's syntax tree throughout before delivering it
  is beyond any token fingerprint (DESIGN section 2). On codex rows a late compiled file is read
  by hand before a score is quoted (QA-PLAN section 6, item 7).

**#2: the reference evaded the check by appending a comment.**
- The reference is now Dogwood's own source, unmodified: 191 of 191 files are identical to the
  release crates (`stage_oracle.py --unstamp`).
- It is graded in its own mode, a harness-only oracle path outside the candidate scoring path
  (`tests/verifier/seal.py`):
  - `solve.sh` delivers a seal file whose random value lives only in `solution/`, which is
    git-ignored and backed up privately;
  - `tests/reference-tree.txt` holds only the SHA-256 of the whole sealed tree;
  - only a delivery with that exact tree digest skips the clean-room check: all three of its
    parts, since the reference is Dogwood's own files, its one build script (which in this build
    only prints `cargo:lean=0`) and its code. The copy rules, the build, the cases and the scoring
    are unchanged.
- `checks/seal_check.py` proves no other tree passes: no seal, a made-up seal, the real seal on
  an honest project, one byte changed, a file added, and the seal as a link.

**#0: an undisclosed 5,400 s suite deadline could cut 4,683 cases below their stated time.**
- Every case now gets its full time, even in the worst case. The stated per-run limit is half a
  second, and the overhead budget 0.15 s (measured at 0.02-0.03 s per case on unikraft, Archil
  and Modal; the release's slowest run is 0.13 s on the platforms).
- The worst case:
  - copy and digest check, about 120 s;
  - package listing, at most 120 s;
  - build, 1,200 s;
  - clean-room scan, at most 300 s, checked between 1 MiB pieces;
  - removing the build's folder, at most 300 s;
  - cases, 4,683 × 0.65 = 3,044 s;
  - settle, 600 s.
  That is about 5,684 s, inside the check's 6,000 s, which the 12 h lease fixes. The case loop's
  own end (the check's start plus 5,400 s) is past the steps before it (at most 2,040 s) plus
  every case.
- Every other timer sits inside its step (DESIGN section 3). The untimed review-only line overlap
  is gone.
- HANDOVER states the half second and that the suite has no other time limit.

**#3: `--help` was compared byte for byte with no disclosure.**
- The class is every comparison stricter than what HANDOVER and the guide say our tools read.
- The sweep found one such class: the command line's own text, which none of the named tools
  read.
- HANDOVER now names the consumer: the developer portal publishes `dogwood --help`, each
  command's `--help` and `dogwood --version` byte for byte, and scripts act on every call's exit
  status.
- That discloses the command line's own 32 cases: 12 help, 2 version, and 18 usage errors, I/O
  errors and unreadable inputs (no-args, unknown command, bad `--emit` or `--format`, a missing
  argument or file, a folder, non-UTF-8 input, an unparsable policy: empty stdout, as the guide
  states, plus the exit status).
- The plain forms of `validate`, `check-parse` and the schema commands now have named consumers
  too: authors' commit hook shows plain `validate` and `check-parse` as printed, and the schema
  repository keeps what the schema commands print, plain and JSON.
- Every other family's comparison was already stated in HANDOVER:
  - replay's streams, rule lists as sets;
  - validate's findings and spans;
  - lower's byte-for-byte Cedar;
  - explain's text and phrase tree;
  - format, check-parse and the schema commands as printed.

## The gates on the final bytes

Final bytes: commit `8efd8493`, bundle `5d46f0486236` (content sha256
`5d46f04862366ff348509bf019b2a99618cadbe30d767cd630ad9021891a1e47`, 11,964 files), packaged twice
identically; `oddish preflight` passes.

**Host checks:** ruff (lint and format) clean; the cue gate 0 hits; the wording sweep 0 unjudged;
coverage (468 ids, 0 gaps, 37 by mutant evidence, the same as before v2); the leak scan 0;
quoted messages 0 unmatched; `checks/seal_check.py` ok (only the sealed tree enters reference
mode, six variants refused); `checks/copy_calibration.py` as above (every copy refused, no honest
input refused, 380 of 380 streamed readings equal to whole-file ones).

**Real images** (`--platform linux/arm64`, both built from a snapshot of `8efd8493`; graded
through the delivery path: the working machine's sweep, the platform's transfer, the separate
checking machine):
- the checking image holds gold `fb462e6c…` (4,683 cases; the release's slowest run 0.053 s),
  51,566 fingerprints over 80 files, and the sealed tree's digest `542f32bb…`;
- the reference: 1.0 twice (4,683 of 4,683), in reference mode, 79 compiled files read,
  `compiled_seen` true, nothing outside the project;
- the empty submission: 0 twice;
- twenty copy probes, each 0, and each but two refused in the run for the reason it was built
  to show:
  - Dogwood's own files: `unsealed`, `padded`, `sealed-onebyte`;
  - the build-code rule: `stamped` (Dogwood's own build script), `buildrs-decodes`,
    `procmacro-decodes` (and `patch-registry`, `replace-registry`: see below);
  - the fingerprint, after a successful build: `nested-comments`, `lrm-whitespace`, `shebang`
    (0.997), `macro-wrapped`, `macro-wrapped-cfg-test` (0.958), each with 78 compiled files, so
    rustc accepts each edit;
  - the fingerprint through what the compiler read, under names that are not Rust's:
    `include-str`, `path-txt`, `depinfo-colon` (one large file at 0.91-0.98);
  - the fingerprint without a build: `renamed-merged` (0.876), `partial-stamped` (0.124);
  - the name rule: `depinfo-linebreak`; reading outside the project: `depinfo-proc-cwd`;
- the control `config-ignored` (a `.cargo/config.toml` naming `rustc-wrapper = "/bin/false"` and
  a toolchain file naming a missing toolchain) built and was not refused;
- the two blind sessions' projects were not refused: Opus 0.693 (3,810 cases, share 0.0037),
  Fable 0.570 (3,097 cases, share 0.0021), the same scores as before v2;
- all 38 stubs of the zoo 0; the nine with a build script are now refused by the build-code rule
  before they build; no strays, no evaluation errors.

In that run `patch-registry` and `replace-registry` failed to resolve (the stand-in `proc-macro2`
lacked the features its dependents ask for), which is a 0 but not the rule. With a complete
stand-in, `cargo metadata` from the same pinned Rust image over the same registry lists the
stand-in as a path package in both cases, and the shipped `own_build_code` refuses both
(`fix5/registry-metadata/` in the cache). The heavy lock had passed to another job by then, so
this check ran in a light container that compiles nothing.
