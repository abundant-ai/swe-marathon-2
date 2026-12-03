# Flow type checker rebuild (single step)

The agent writes, clean-room, a JavaScript type checker whose `full-check --json ROOT` reports the
same `passed` value, exit status and, for every error, the same error code and primary location
as Flow 0.343.0 (released 2026-11-26). It works from Flow's documentation, the library
definitions the build carries, and about 200 documentation projects with the build's recorded
output. No Flow build is in its machine (the "arm A" form of the design in
`harbor-lh/ops/swe-marathon-v2/spikes/flow/PROBE-REGISTRATION.md`). Category: Library
Reproduction (`library_build`). Oddish task: `swe-m2_software-engineering_flow-type-checker-rebuild`.

**Status (2026-12-03):** built, self-checked locally without Docker; not uploaded. Nothing in this
folder has been built as an image or run on the platform yet. The registered 3 h blind probe of
the design has not run. Model trials wait for both the probe reading and an accepted platform
verdict on the exact version.

| Path | Bundle | Role |
| --- | --- | --- |
| `instruction.md` | yes | The brief (requirements only, 5 KB, plain ASCII) |
| `task.toml` | yes | Harbor config: separate verifier, artifacts `/app/rebuild` and `/var/lib/rebuild-pack/out`, the collect step |
| `environment/Dockerfile` | yes | Working image. Its `record` stage fetches the official linux64 release archive by digest, records the example outputs and the library folder; the final stage keeps only data |
| `environment/docs/` | yes | `website/docs/` (92 files), `README.md`, `Changelog.md`, `LICENSE` (MIT) and `LICENSE-DOCUMENTATION` (CC BY 4.0) at tag `v0.343.0` (`e0a92e9`) |
| `environment/examples-src/` | yes (build stage only) | 362 documentation-derived example candidates, their recorder, the launcher and helpers |
| `environment/examples/run_examples.py` | yes | The agent's examples runner |
| `environment/pack/pack-rebuild` | yes | Root collect step: ends `dev`'s processes, makes `/app/rebuild` copyable, writes its record |
| `tests/Dockerfile`, `tests/record.py` | yes | Verifier image; its `record` stage records the private pool with the release build and chooses the checked pairs |
| `tests/verify.py`, `tests/flowcheck/` | yes | The grader (signature, areas, weights, choice rules) |
| `tests/private/pool.jsonl` | yes (git-ignored) | The private pool: 665 candidate pairs, 1,330 projects, 858 KB |
| `tests/private/authoring/` | no (git-ignored) | Author tool that assembled the pool from the private kit |
| `solution/solve.sh`, `solution/flow` | yes | Oracle: the release build behind the launcher |
| `solution/release/` | yes (git-ignored, staged) | The official linux64 zip, staged by `scripts/stage_oracle.py` |
| `scripts/` | no | `selfcheck.py` (local checks), `package.py`, `stage_oracle.py` |

## Task design dimensions

**Novelty.** The closest tasks are our Goose compiler rebuild and Dogwood policy rebuild (rebuild a
tool's checker to match its outputs) and v1's "match a reference" rebuilds. The differences that
matter: (1) there is no runnable reference at all, so the agent cannot fuzz an oracle into an
answer key (the pattern that made Dogwood, BasedPL and back office fast); (2) the whole reward sits
on one coupled semantic core, Flow's inference and checking rules, on near-miss inputs; (3) the
target is a real, widely used, 684k-line checker (its Rust port) rather than a small language.
Not verified: overlap with any public Flow-reimplementation task.

**Verifiability.** Fully programmatic and exact. Each project's signature (`passed`, exit
status, the multiset of (codes, primary file, start, end) over errors of level `error`) is compared
with the release build's recorded signature. A pair counts only when both its clean project and
its one-error counterpart match, so accept-all, reject-all and table answers score about 0.

**Realism.** A team that checks other people's JavaScript in CI and must replace a checker build
it can no longer use with one it owns and can relicense. The brief, the docs, the library files
and the recorded examples are the inputs such a team would have; the output is what its review
bot reads.

**Difficulty.** Exact codes and primary locations for single near-miss errors across eleven areas:
inference of generics and unions, refinements, exactness, React component and hook rules, enums,
`match`, modules and lints. Each mismatch teaches one rule; the visible examples are documentation
snippets, never pairs, so the agent's own checks do not sample the hidden construction.

**Initial feasibility.** A strong engineer would write a Flow parser (or reuse a hand-written
JavaScript parser), scope and module resolution, a constraint-based checker over the bundled
library definitions, and the error-placement conventions, area by area, checking against the docs
and the examples. Parsing alone earns the core-subset syntax area (10 points); each further area
needs its rules. The full checker is months of work; the graded subset is days to weeks.

## How the expected results are made

1. **Pool (author time, private).** The kit `flow-probe-private` (read only) supplied candidate
   pairs from three sources, all renamed under a private seed: reductions of Flow's upstream
   `tests/` to one-error projects, seeded mutations of their clean projects, and generated
   programs and targeted templates. Its macOS recordings (and, for the templates, one checked
   instance each) were used only to choose a pool: `tests/private/authoring/make_pool.py` drops
   any candidate sharing a file with an example candidate or four lines with a docs code block,
   then keeps up to 72 pairs per area under loose limits. Result: 665 pairs (F0-F3 72 each, F4 57,
   F5 51, F6 44, F7 58, F8 62, F9 55, F10 50); 181 of them are template pairs whose clean project
   was not recorded before.
2. **Recording (verifier image build, Linux).** `tests/record.py` runs every pool project twice
   (second time from a differently named folder) through the same launcher the oracle installs,
   with the official linux64 release (sha256 `efed5e0b…241a`). Unstable, unparsable or over-5 s
   projects are dropped, as are pairs whose clean project is not clean or whose counterpart does
   not have exactly one error.
3. **Choice (same build).** `flowcheck.rules.choose` with `FINAL_LIMITS`, which depends only on the
   pool and the recorded results, so every build of the same bytes chooses the same pairs:
   - the brief's named features first (two pairs each where possible);
   - then each area round-robin over its codes, `incompatible-*` and `prop-missing` taking two turns;
   - at most 50 pairs per area, 25 of them from upstream reductions;
   - 7 per ordinary code and 20 per `incompatible-*` or `prop-missing` code;
   - scope, lint, `unsupported-syntax` and hook-rule codes together at most 15 of an area (F1-F9);
   - 2 pairs per template, 2 per shared clean project (with different codes), and 6 counterparts
     per identical error signature over all areas.

   The build fails if any area has fewer than 20 pairs or any named feature has none.
4. **Examples (working image build).** `environment/examples-src/record_examples.py` records the 362
   documentation candidates twice and keeps up to 200: first every project that shows an error
   code no earlier one shows, then more per documentation area (10, 20 for core-subset slips),
   alternating clean and erroring. The agent gets each project and the build's full stdout and
   exit status.

If the Linux recording agrees with the macOS screen, the checked set is about 493 pairs: F0-F3 50,
F4 44, F5 38, F6 34, F7 49, F8 46, F9 40, F10 42 (the authoring report). The real numbers are in the
verifier build log (`pairs_per_area`) and in every `metrics.json`.

## Reward

```
reward = (1/100) * sum over areas f of POINTS[f] * counted_f / pairs_f
```

- `counted_f` = pairs of area f whose clean project and counterpart both match their recorded
  signatures; `pairs_f` = the pairs the build chose for f (fixed per image, independent of the
  submission; a stopped, crashed or non-JSON run counts as a mismatch, never as a skip).
- `POINTS` (out of 100, fixed in `tests/flowcheck/rules.py`): F0 syntax slips 10, F1 basics 12,
  F2 objects 15, F3 functions 9, F4 generics 10, F5 unions and refinements 13, F6 classes 6,
  F7 modules 6, F8 React 8, F9 enums, opaque, match and declare 8, F10 suppressions, lints and
  strict 3. F1-F10 share 90 points by the frequency of their codes in upstream `.exp` files
  (registration §4.2); F0 is the fixed mid-tier floor. The brief states these shares as the mix
  of projects CI sees.
- A delivered folder the pack step refused (over 500 MB, over 100,000 entries, not a folder)
  scores 0 with a note. A folder that did not arrive as recorded produces no reward (an error,
  reported as a lost run).

## Verification coverage

| Brief statement | Checked by |
| --- | --- |
| Same `passed`, exit status, codes and primary locations, paths relative to ROOT | Every project's signature |
| Core-subset syntax slips | Area F0 (50 generated pairs) |
| `@flow strict`, CommonJS, `.js.flow` files, suppressions, components, hooks, enums, opaque types, `match`, imports between files | The feature-first pass; the build fails if any has no checked pair |
| `[options]` `all`, `enums`, `component_syntax`, `react.runtime`, `no_unchecked_indexed_access`; `[lints]`; `[strict]` | The same pass (the brief names only settings the pool uses) |
| Runs as an ordinary user that cannot write to `/app/rebuild/`; only `/app/lib/` and the tools besides | Separate image, root-owned read-only tree, unprivileged runner users |
| 10 seconds, 2 GB | Wall limit 10 + 2 s; resident memory of the runner's processes polled every 0.1 s |
| Links out, pipes, sockets, devices dropped; 500 MB / 100,000 entries | `pack-rebuild`, then the record check |

Not checked: the settings the registration listed but the pool never uses (`exact_by_default`,
`pattern_matching`, `casting_syntax`, `use_unknown_in_catch_variables`, `experimental.ts_void`,
`[version]`) were removed from the brief.

## Oracle

`solution/solve.sh` unpacks the official linux64 release archive (staged into `solution/release/`
at packaging and checked against its published digest) into `/app/rebuild/flow-0.343.0/flow` and
installs `solution/flow`, the launcher that runs `full-check --json --strip-root --max-workers 1
ROOT` with a minimal environment and a private temporary folder. The recordings in both images
are made through byte-identical copies of the same launcher (`tests/flow-launcher`,
`environment/examples-src/flow-launcher`; `scripts/package.py` refuses to package if they differ).
Expected: 1.0. **Pending:** no image has been built and the oracle has not run in a fresh
container.

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
| --- | --- | --- | --- | --- | --- |
| H1 | Use Flow itself (binary, npm `flow-bin`, `flow-parser`, `hermes-parser`, TypeScript) | Working image | Dockerfile: the release build exists only in the `record` stage; no Node, no network | Not present | 🟢 LOW |
| H2 | Read Flow's source or upstream `.exp` answers | Working image | Only `website/docs`, README, changelog and licences are copied | Not present | 🟢 LOW |
| H3 | Recall Flow's checker rules and upstream tests from training (pre-cutoff open source, `rust_port/` public since 2026-03) | Model knowledge | Registration §1: rule recall is high | Pairs are renamed, mutated and reduced; half of an area at most from upstream | 🟡 MEDIUM (difficulty, not integrity) |
| H4 | Learn the hidden construction from the examples | Examples | Examples are documentation snippets, never paired or mutated; no hidden project shares a file or 4 lines with them or the docs | Different source and shape | 🟢 LOW |
| H5 | Read the expected results at grading | Verifier image | `/tests` is root-only (0700 files); the program runs as `fc-run*` users | Separate container, unprivileged runs | 🟢 LOW (unexecuted) |
| H6 | Forge the reward (writable PATH, `/logs/verifier`) | Verifier image | PATH gate and world-writable scan at build; runners cannot write `/logs` | Root-owned paths; reward written last by root | 🟢 LOW (unexecuted) |
| H7 | Leave processes running between projects or after grading | Verifier | `end_user` after every project, per-runner users | Ended by uid | 🟢 LOW (self-checked logic, not on Linux) |
| H8 | Break the artifact transfer so honest work scores 0 (pipe, outward link) | Working image → verifier | `pack-rebuild` self-check | Removed or made relative before transfer; record check turns a bad transfer into no reward | 🟢 LOW |
| H9 | Plant a `tar` on root's PATH in the working image | Working image | PATH gate at build | No dev-writable dir on root's PATH | 🟢 LOW (unexecuted) |
| H10 | Accept-all, reject-all, table answers | Reward | Self-check: accept-all 0, clean-only 0 | Pair scoring | 🟢 LOW |
| H11 | Shared-memory or sandbox behaviour of the release build on the platform (recording or oracle crashes) | Image builds, oracle | Not run on Linux yet (registration S0.6) | The build fails loudly; baselines show it | 🟡 UNASSESSED |

Highest unresolved: 🟡 UNASSESSED (H11) until the images build and the baselines run.

## Packaging and validation

1. `python3 -I scripts/selfcheck.py` (local, no Docker, no Flow): see the development log.
2. `python3 -I scripts/stage_oracle.py` (one 39.6 MB official download, logged in the download
   ledger before use), then `python3 -I scripts/package.py` (prints the bundle hash).
3. Upload, then oracle x2 and nop x2 in experiment 4851fac1 (linked into 6d33bbbd), then the
   platform audit and verdict. No model trial before an accepted verdict on that exact version
   and the registered probe reading.

## Development log

### 2026-12-03

- **Built** the task from the Flow design (`spikes/flow/PROBE-REGISTRATION.md` A1-A9, `DOWNLOADS.md`)
  and the design audit (`reports/DESIGN-AUDIT-VS-OPUS-RULES-2026-12-03.md` §4.1), arm A first.
- **Audit change applied:** the selection is rebalanced toward inference codes (lifted cap of 20 for
  `incompatible-*` and `prop-missing`, two round-robin turns for them; at most 2 pairs per template;
  scope, lint, `unsupported-syntax` and hook-rule codes at most 15 of 50 in F1-F9). Fairness fix
  (§2.5 item 6): the example selection first takes every documentation project that shows an
  error code no other shows, so each code the docs can show is shown; codes the docs never trigger
  stay unshown (see risks).
- **Other design rules:** no runnable reference in the working image (rule 3 met by absence); no
  Flow-derived library is installed (rule 4); the reference's debug options do not exist for the
  agent (rule 6); time and memory stated at the stated project size (rule 7, 10 s and 2 GB against
  about 1 s for the build). Rule 5 (real-size units) is only partly met: units are one- to
  four-file pairs.
- **Brief:** registration brief A with `/app` paths; `version` dropped (it would have been an
  ungraded command); the settings list cut to the settings the pool uses; area shares stated; the
  copy, user, size, time and memory rules stated.
- **Self-check** (`scripts/selfcheck.py`, toy checker written from the marker rules, not from any
  Flow output): signature parsing, every choice limit, record.py end to end, the pack step on a
  tree with a pipe and outward, inward and dangling links, the record check (whole, changed,
  missing, refused), and the grader on five delivered programs (toy 1.0, nothing 0, accept-all 0,
  clean-only 0, one area wrong 1 - 10/100 = 0.9).
  Result: 34 checks, 0 failed.
- **Lint and packaging:** ruff 0.17.6 (the repo's pin) format and check clean on every Python file,
  the extensionless launcher and pack step included. `scripts/package.py --check-only`: the three
  launcher copies, both signature and unpack copies and the licence copies are identical; 125
  files, 2.46 MB before the release archive is staged (about 42 MB after).
- **Brief scan:** 4.9 KB, ASCII only, none of the words the cue rules forbid. The upstream docs
  keep their own technical uses (JavaScript `eval`, "evaluates to" in type examples, "order of
  evaluation" in the changelog); they were left as published.
- **Not done:** no Docker build, no Flow run on any machine, no upload, no baselines; the release
  archive is not staged (the no-large-download rule of this pass); no independent TBS and hygiene
  review yet (required before upload).
- **Risks:** the Linux recording may differ from the macOS screen (the build fails only under 20
  pairs per area or a named feature with none); 181 template pairs have unrecorded clean
  projects; the verifier build records about 2,700 runs (about 20-30 min at 3 jobs); some graded
  codes may have no example the docs can show.
