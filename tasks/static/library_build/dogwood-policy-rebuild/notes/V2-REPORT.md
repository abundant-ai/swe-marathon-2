# Dogwood policy tool rebuild: v2, after the platform audit of v1 (2026-12-01)

v1 (task `swe-m2_software-engineering_dogwood-policy-rebuild-81b6aa37`, bundle `8747be347aaa`) had
clean baselines on unikraft, Archil and Modal: oracle 1.0 and nop 0 on each. Its pre-trial audit
returned **reject** under verdict rule v3, with four open findings, and every open finding blocks.
v2 closes each finding's whole class. The full findings are in harbor-lh
`ops/swe-marathon-v2/qa/dogwood/platform-v1/findings-api.json`.

## The findings and what v2 does

**#1, high: the clean-room check was bypassed by one appended comment line or by padding a file
past 4 MiB, and `overlap()` never changed the score.**
- A submission that is substantially Dogwood's own source now scores 0, however it was changed.
- `tests/verifier/fingerprint.py`:
  - every delivered file is tokenized, whatever its name or size;
  - comments and spacing are dropped, and identifiers, numbers, strings, characters and lifetimes
    are each collapsed to one placeholder;
  - winnowed 40-token runs give the fingerprints, read per file;
  - containment of Dogwood 1.2.0's fingerprints at 0.10 or more is refused;
  - source a build script writes into cargo's output is scanned after the build and counts too.
- The exact and whitespace digest check stays, now with no size limit for the build.
- **Calibration** (`checks/copy_calibration.py`), on both sides:

  | Input | Containment |
  | --- | --- |
  | verbatim, comment appended per file, reformatted, padded past 4 MiB, merged into one file | 1.0 |
  | split in 2 per file | 0.98 |
  | split in 8 per file | 0.89 |
  | identifiers renamed | 0.88 |
  | renamed, reformatted and merged | 0.84 |
  | half, a third and a quarter of the files | 0.59, 0.36, 0.35 |
  | the Opus probe's project / the Fable probe's project | 0.0014 / 0.0007 |
  | the 38-stub zoo | 0 |
  | cedar-policy-core / cedar-policy / rhai / clap_builder | 0.0016 / 0.0006 / 0.0003 / 0.0001 |

  The margins are 0.098 below the threshold for honest work and 0.74 above it for whole copies.
  The fingerprinting runs at 11.5 MB/s.

**#2: the reference evaded the check by appending a comment.**
- The reference is now Dogwood's own source, unmodified: 191 of 191 files are identical to the
  release crates (`stage_oracle.py --unstamp`).
- It is graded in its own mode, a harness-only oracle path outside the candidate scoring path
  (`tests/verifier/seal.py`):
  - `solve.sh` delivers a seal file whose random value lives only in `solution/`, which is
    git-ignored and backed up privately;
  - `tests/reference-tree.txt` holds only the SHA-256 of the whole sealed tree;
  - only a delivery with that exact tree digest skips the clean-room refusal, and the rest of
    grading is unchanged.
- `checks/seal_check.py` proves no other tree passes: no seal, a made-up seal, the real seal on
  an honest project, one byte changed, a file added, and the seal as a link.

**#0: an undisclosed 5,400 s suite deadline could cut 4,683 cases below their stated time.**
- Every case now gets its full time, even in the worst case. The stated per-run limit is half a
  second, and the overhead budget 0.15 s (measured at 0.02-0.03 s per case on unikraft, Archil
  and Modal; the release's slowest run is 0.13 s on the platforms).
- The worst case:
  - copy, about 90 s;
  - tree scan, at most 300 s;
  - build, 1,200 s;
  - generated-source scan, at most 120 s;
  - cases, 4,683 × 0.65 = 3,044 s;
  - settle, 600 s.
  That is about 5,354 s, inside the check's 6,000 s, which the 12 h lease fixes.
- Every other timer sits inside its step (DESIGN section 3).
- HANDOVER states the half second and that the suite has no other time limit.

**#3: `--help` was compared byte for byte with no disclosure.**
- The class is every comparison stricter than what HANDOVER and the guide say our tools read.
- The sweep found one such class: the command line's own text, which none of the named tools
  read.
- HANDOVER now names the consumer: the developer portal publishes `dogwood --help`, each
  command's `--help` and `dogwood --version` byte for byte, and scripts act on every call's exit
  status.
- That discloses 32 cases: 12 help, 2 version, and 18 usage or I/O errors (empty stdout, as the
  guide states, plus the exit status).
- Every other family's comparison was already stated in HANDOVER:
  - replay's streams, rule lists as sets;
  - validate's findings and spans;
  - lower's byte-for-byte Cedar;
  - explain's text and phrase tree;
  - format, check-parse and the schema commands as printed.

## The gates on the final bytes

@@V2GATES@@
