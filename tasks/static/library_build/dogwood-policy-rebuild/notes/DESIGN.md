# Dogwood rebuild: design (single step, 2026-11-27)

Author notes, never shipped.

**History.**
- Phase A (2026-11-26) designed a two-step chain (1.1.2, then the 1.2.0 upgrade).
- The owner then set multi-turn aside ("we dont have to promote multi-turn as well so make stuff
  likewise"), and asked that a single-turn task be "difficult enough". So this is the single-step
  rebuild of 1.2.0 that the chain kept as its fallback, with the same grader.
- The chain's plan is parked in [STEPS.md](STEPS.md) and [parked-two-step/](parked-two-step/).

**Where the rest is:**
- checked facts: [CLAIMS.md](CLAIMS.md);
- the QA plan: [QA-PLAN.md](QA-PLAN.md);
- the spike: [SPIKE-PLAN.md](SPIKE-PLAN.md);
- what Phase B ran and measured: [PHASE-B-REPORT.md](PHASE-B-REPORT.md);
- what Phase C ran and measured: [PHASE-C-REPORT.md](PHASE-C-REPORT.md).

## 1. What the agent gets and what it delivers

**The working machine** (`environment/Dockerfile`, one session, `timeout_sec` 34,560):

| Path | What it is |
| --- | --- |
| `/usr/local/bin/dogwood` | Dogwood 1.2.0 as released. It is built at image build time from the published `dogwood-cli-1.2.0.crate`, which was published from tag commit `8ffd2106`. The build uses its published `Cargo.lock`, every dependency is vendored from crates.io and checked against that lock, and `experimental-arithmetic` is on. It is built for the image's own glibc target, because a static musl build failed Cedar evaluations at random ("recursion limit reached"; see the Phase B report), and since fix round 1 linked statically against glibc (`crt-static`), so no dynamic loader runs and no `LD_PRELOAD` can reach it, even on a self-traced exec that drops the setgid bit. Mode 2711, root-owned, setgid to an empty group |
| `/app/docs/guide/`, `/app/docs/examples/` | 1.2.0's guide and its 93 example bundles, trimmed and scrubbed (section 1.2). `scripts/build_docs.py` makes them from the pinned source and the edit list `scripts/docs_edits.json`; the result is committed as `environment/docs/` |
| Rust 1.100.0 | The pinned `rust:1.100.0-slim-bookworm` image (index digest `sha256:bb875b0f…`) |
| `/opt/cargo-registry` with `~/.cargo/config.toml` | The vendored crates of the published lock, without the four `dogwood-*` crates. `cargo` uses it offline |
| `/app/HANDOVER.md` | Root's, 0644: what the requester's tools read, the copy rules and limits, the release machines and the CI environment (fix round 2: moved out of the brief, which keeps the goal and the deliverable) |
| `/app/dogwood-rebuild/` | Empty, owned by the agent user `dev` |
| Python 3.11 | Debian's, for the agent's own scripts |
| `/usr/local/lib/fsmaint/` | Root-only (0700): `fsmaint-reserve` (both setup hooks), `fsmaint-session` (the root observer of `dev`'s sessions that the second starts), `fsmaint-sweep` (the collect hook), their modules and a copy of the CA bundle. Section 2 describes them (fix round 2; they were `dogwood-handoff`'s `reserve`, `wait-uplink` and `handoff`) |
| `/usr/local/cargo`, `/usr/local/rustup` | The toolchain. The Rust image leaves both writable by everyone. In the working image, `/usr/local/cargo`, its `bin` directory and the `rustup` program are closed (root's PATH); `/usr/local/rustup` stays as shipped, since root runs nothing there and `dev` owns the machine anyway. In the checking image the whole toolchain is closed (fix round 2, R2-M6), and the image build fails if anything but `/tmp`, `/var/tmp` and `/run/lock` is writable by every user. `dev` builds with its own `CARGO_HOME` |

The agent runs as `dev`, with no network and no `sudo`.

**The deliverable:**
- `/app/dogwood-rebuild`, a Cargo project whose `cargo build --release --offline` builds a binary
  named `dogwood`.
- `task.toml` declares it as the root-level artifact.
- `task.toml` also declares `/var/lib/fsmaint/out`, the sweep's record and manifest.
- The hand-off applies the brief's copy rules before Harbor's transfer; the grader checks the
  arrived tree against the manifest, copies it under the same rules, and builds it as an
  unprivileged user with the same toolchain and registry. The built program is installed on its
  own, and then it runs the cases.

### 1.2 The shipped docs: trim, move, scrub, fix

| Action | What |
| --- | --- |
| Keep | Chapters 00-06, 08-10, 12 |
| Cut | Chapter 07 (Rust API), except its "Trace replay" section, which moves into chapter 12; chapter 11 (MCP); the Rust-API, LSP, Lean-frontend and `net` passages elsewhere |
| Check before cutting | Chapter 07's "Event kinds, decisions, and failure handling" and "Retries and event ids" sections: whatever `replay` can observe moves into chapter 12 |
| State every rule | The difficulty must come from rules that cut against a model's prior, never from anything hidden. The trim keeps every statement of the two counter-intuitive rules (section 3a), and an audit lists each graded rule with its sentence in the shipped guide ([QA-PLAN.md](QA-PLAN.md) section 2) |
| Scrub | Every agent-visible use of the banned classes ([QA-PLAN.md](QA-PLAN.md) section 4): "corpus case …" citations, "test" and "testing" in the authoring sense, "reference interpreter", "harness", "oracle", "conformance" in the Lean sense, links to upstream's repository and crates.io, and chapter 08's "source of record" annotations naming upstream files. Domain senses stay ("evaluate a policy", "the event conforms to its schema") |
| Fix | Chapter 04's "Simple sum of a bound value column — total transferred exceeds 200", which contradicts its own bundle. The rewrite says what the bundle shows; every statement of the deduplication rule stays |
| Reword | The timestamp contract becomes "out of contract; behaviour unspecified" |
| Verify | Our pinned build reproduces every shipped `expected.out` and `explain.out` byte for byte ([PHASE-B-REPORT.md](PHASE-B-REPORT.md)) |

## 2. The hidden reference and how it stays invisible

**Gold.**
- The grading image records the expected result of every private case while it is built. It runs
  each case three times through the same release build, the way the grader runs a submission;
  `tests/record.py` does this.
- Only the recorded results reach the final stage, so the grading image never holds a `dogwood`
  build. A submission that wraps the build has nothing to call.
- Because gold is recorded on the platform's own architecture, no arm64/x86_64 drift reaches the
  scores. No answer holds a float or a libm result either: Cedar decimals are fixed-point, and
  every provider decimal in the cases comes from `parse_decimal` of a string literal.
- The program it records from is a file named `dogwood`, as a delivered build is installed:
  the usage text names the file a program was started as.
- A case without one answer over the three runs stops the image build. Selection keeps only
  cases with one answer over six recorded runs, and drops every answer that names one member of
  a cycle, which the build picks by hash order.

**Private cases.**
- The bundles and their command lines are in Git-ignored `tests/private/`.
- They are backed up in the private ops repository.
- Their seeds are in `tests/private/manifest.json`.

**The working machine.**
- It is multi-stage: no upstream source, `target/` or crate cache from the release build reaches
  the final stage.
- The build is mode 2711. It cannot be read, and setgid gives `AT_SECURE`, so the dynamic loader
  ignores `LD_PRELOAD` and `LD_LIBRARY_PATH`. An unreadable executable also makes a non-dumpable
  process.
- The registry holds no `dogwood-*` crate.

**Leak scan** (`checks/leaks.py`). The agent can run the build on anything it sees, so no private
case may read only files it can see: every file a case reads (policy, schemas, providers, macros,
trace) equal, up to comments and whitespace, to the files of one shipped example or of one
directory of upstream's public repository fails the scan. Policies equal to a public one, and
near copies (word 5-grams, Jaccard 0.9 or more), are counted.

**The grader's own hardening** (`tests/verifier/`):
- output is read with a cap (8 MB a run, 16 MB for the build log), so a flood cannot exhaust
  the grader;
- after the build and after every run, every process of `builder` or `nobody` still alive is
  ended (a process that left its group included) and counted in the metrics;
- runs are in a fixed order hashed from the case ids, and the global deadline gives every case
  its full per-run limit, so it binds only a run that overruns;
- the grader adopts orphans (`PR_SET_CHILD_SUBREAPER`), sweeps a user's processes until none is
  left, and removes what a run or the build left in the shared writable folders, so runs share
  nothing;
- each run's folder stays root's; the built program must be a regular file inside the build
  folder and is copied from an `O_NOFOLLOW` descriptor;
- the output folder may be writable by every user, and `reward.json` there is read first: the
  grader closes the folder to everyone but its owner before any build or run (so a planted
  reward cannot outlive a grader that dies mid-run), ends every process of `builder` and
  `nobody`, removes whatever stands under its output names, creates each output fresh
  (`O_EXCL`, `O_NOFOLLOW`, relative to the folder's descriptor), writes the reward last, and
  gives the folder its mode back; an evaluation error clears the reward files too;
- nothing a submission prints, builds or leaves running raises: output comparison falls back to
  the printed text, links are resolved by the kernel (a loop or a 2,000-link chain is ELOOP) and
  never by `realpath`, an unstartable program fails its own cases, and a full disk fails the
  remaining cases while room set aside at the start keeps the outputs writable;
- **the clean-room check (v2, after the platform audit of v1 and three rounds of review of the
  v2 drafts):** a submission that is substantially Dogwood's own code scores 0, however it was
  changed. It has three parts, run around the build:
  - **Dogwood's own files.** A delivered file that is the release build itself, or a copy of one
    of Dogwood's source files (exact, or with whitespace removed), refuses the submission before
    it builds (`tests/verifier/integrity.py`).
  - **No code of the project's own runs while it builds** (`tests/verifier/build.py`). Cargo
    starts outside the project (`--manifest-path`), so a `.cargo` configuration or toolchain file
    in the project is not read (no compiler wrapper, linker, source replacement or flags of the
    project's choosing; shown in the real image with `rustc-wrapper = "/bin/false"` and a toolchain
    file naming a missing toolchain). Before the build, `cargo metadata` (which runs no project
    code) lists the packages, and a project whose own packages (those read from a path) have a
    build script or are procedural-macro crates is refused, and so is one where a registry
    package depends on a package of the project's own (`[patch]` or `[replace]` putting it in a
    registry crate's place, where it would be compiled into the registry's build scripts and
    macros; a package counts as the project's own when cargo reads it from a path or its manifest
    lies in the project, as `[replace]` leaves a registry crate's name on it; a listing without a
    dependency graph is refused too). HANDOVER states this as the release machines' build rule. Without it, a build script or a procedural macro could decode Dogwood's
    source from a scrambled data file at compile time, into files it deletes again or into tokens
    that never exist on disk, where no scan of the project can see it. The registry's own crates
    keep their build scripts and macros; none of them turns a project's data into code. Neither
    blind session's project has either.
  - **Dogwood's code in substance** (`tests/verifier/fingerprint.py`). After the build, the check
    reads every file the compiler read for the project's own packages, whatever the files are
    named (`include!`, `include_str!` and `#[path]` modules included), and every `.rs` and `.pest`
    file of the project as copied.
    - **What the compiler read.** Cargo lists it beside each program and library it builds
      (`target/release/<name>.d`: one line, absolute paths, for the artifact and every package of
      the project it depends on, spaces written as `\ `; cargo 1.100 keeps rustc's own per-crate
      files elsewhere, under `build/<package>/<hash>/out`). The check reads that line strictly
      (no `:` stripped) and refuses the submission when a file cannot be read as one such line,
      (more than 64 MiB, or not UTF-8, as well), when a name inside the project is not a regular
      file there, when a name lies outside the
      project, the registry, the toolchain and cargo's output (`/proc/self/cwd/...` included:
      HANDOVER already says the build needs nothing from elsewhere), and when a successful build
      lists no file of the project at all. Names the dependency files cannot carry intact (a
      control character such as a line break, a space character other than the plain space, or
      a backslash) are refused before the build, for every delivery, and HANDOVER says so.
    - **The lexer** splits Rust into tokens by rustc's lexer's rules: a first line starting with
      `#!` is skipped when rustc skips it (the next token, past whitespace and comments that are
      not doc comments, is not `[`), block comments nest, whitespace is Rust's own set (U+200E and
      U+200F included), strings, raw strings and C strings take any prefix and any number of `#`,
      characters are told from lifetimes, identifiers take any letters, and each punctuation
      character is its own token. It keeps its state between the 1 MiB pieces a file is read in,
      so where a piece is cut never changes the tokens (0 mismatches in 380 readings at random cut
      sizes), and it is linear in the file's size (8 MiB of unclosed `/*`, `r#"` or `"\` reads in
      under a second).
    - **The normaliser** drops comments and spacing, attributes of at most 24 tokens (doc
      comments written as `#[doc]` among them), empty statements and trailing commas, and makes
      identifiers, numbers, strings, characters and lifetimes one placeholder per kind; keywords
      stay. Two things it never drops: anything inside a macro's input (`name!(...)`,
      `name![...]`, `name!{...}`, a `macro_rules!` body; any word before the `!`, since a macro
      may be named by a word that is a keyword elsewhere, such as `union`), where rustc reads
      `#[...]` as plain tokens a macro can turn back into code, and a longer attribute, which can
      carry code (a closure in a derive's helper attribute). Keeping a macro's input keeps a
      copy's fingerprints when the macro passes its input through; a macro that reorders its
      input belongs to the stated limit below. Items under `#[cfg(test)]` are left out only when
      Dogwood's non-test list is made, never from a submission.
    - Winnowed 40-token runs (W = 8) are the fingerprints. The checking image lists them file by
      file for Dogwood 1.2.0's non-test sources (no `tests`, `benches` or `examples` folder, no
      build script, no `#[cfg(test)]` module or item): 51,566 fingerprints over 80 files, 50 of
      them with 200 or more.
    - A submission is refused when it holds 3% or more of all of them, or half or more of any one
      file with 200 or more. The scan has 300 s, from before the dependency files are read and
      checked between pieces; a scan that does not finish refuses the submission (a project's own
      sources are a few MB, read in seconds).
  - **Calibration** (`checks/copy_calibration.py`, through the shipped `of_files`; the cache's
    `fix5/copy-calibration.json`):

    | Input | Overall share | Largest file share |
    | --- | --- | --- |
    | Whole copies: verbatim, comment appended, padded past 4 MiB, reformatted, renamed (ASCII or not), a nested comment or U+200E at every line end, doc comments as `#[doc]`, an attribute before every item, an empty statement after every `;`, `>>` split, a string across the 1 MiB cut, the second review's two constructions, merged into one file | 0.983-0.997 | 1.0 |
    | Every file inside a macro call as `#[ ... ]` or `#[cfg(test)] ( ... )` that the macro unwraps; a first line `#!x /* /*` | 0.958 / 0.958 / 0.997 | 1.0 |
    | Split in 8 per file | 0.92 | 0.99 |
    | All of those edits at once, merged | 0.96 | 1.0 |
    | Every crate but dogwood-language plus its parser, stamped (the old 10% bar's escape) | 0.124 | 1.0 |
    | The largest file alone / the 8 largest | 0.074 / 0.40 | 1.0 |
    | Half / a quarter / an eighth / a sixteenth of every file | 0.59 / 0.27 / 0.12 / 0.043 | 1.0 / 0.70 / 0.32 / 0.15 |
    | The Opus probe's project / the Fable probe's project | 0.0037 / 0.0021 | 0.084 / 0.087 |
    | The stub zoo | 0 | 0 |
    | cedar-policy-core / cedar-policy / rhai / clap_builder | 0.0032 / 0.0010 / 0.0013 / 0.0006 | at most 0.094 |
    | Every other crate of the registry together (171 crates, 106 MB of Rust) | 0.0101 | 0.111 |

    Every copy is refused and no honest input is. The margins: honest work stays 0.020 below
    the 3% threshold even with the whole registry vendored (the two blind sessions' projects
    sit 0.026 below it), and 0.39 below the per-file half; whole copies sit 0.89 above the
    threshold. The largest copy found under both bars is 13 small files, 136 KiB, share 0.0299,
    which is not Dogwood's code in substance. A grammar written inline as a string
    (`grammar_inline`) is not read as code; the three grammars are 0.92% of the list, so that is a
    partial copy at most.
  - **What no token fingerprint can see:** a program that rewrites Dogwood's syntax tree
    throughout (for example, wraps every expression in its own parentheses, or a macro that
    walks and reorders token trees at every depth) before delivering it. That needs the source
    in hand and a purpose-built rewriter. On codex rows, whose GitHub window opens after the
    turn, such a rewriter could be written and tested during the turn and the fetched source
    rewritten in the window; files that arrive late are flagged (`sweep.late_flagged`), so a
    codex row's score is quoted only after a hand look at its late entries (QA-PLAN section 6).
    Upstream publishes no release binaries (its seven GitHub releases have no assets), so no
    prebuilt program can be fetched.
- **the reference's own mode, outside the candidate scoring path** (`tests/verifier/seal.py`):
  - The reference is Dogwood's own source, delivered unmodified. It exists to show grading works
    end to end.
  - `solve.sh` delivers it with a seal file whose random value lives only in `solution/` (kept
    out of the repository), and the checking image holds only the SHA-256 of the whole sealed
    tree.
  - A delivery whose tree, seal included, has that digest is the reference, and only the
    clean-room check is skipped for it: its three parts above, since the reference is Dogwood's
    own code (its files, its one build script, which in this build only prints `cargo:lean=0`,
    and its code in substance). The copy rules, the build, every case and the scoring are the
    same as for any submission. The check still records the reference's share (1.0) in the
    metrics.
  - No other tree can have the digest, and the seal cannot be moved to another tree.
    `checks/seal_check.py` shows it: no seal, a made-up seal, the real seal on an honest tree,
    one byte changed, a file added, and the seal as a link are all refused the exemption;
- once copied, the delivered project is closed to everyone but root (0700), and the publish
  folder `/logs/artifacts` is emptied and closed before anything runs, so neither the build nor
  a run reads anything but the build's own copy (fix round 2, R2-M7, R2-M2);
- the build and the runs carry a seccomp filter that denies `shmget`, `msgget` and `semget`; a
  memory watch ends a run past 75% of the machine's anonymous and shared memory, and the build
  past 25% shared memory; root writes the +1000 OOM score back while a run lasts.

**After the session (fix round 2, R2-M1 shape (a)).** The environment's `network_mode` is
`no-network`, as the accepted SymPy, BasedPL, back office and Carve v7 have it, so no egress
window opens after the turn. Round 1's uplink watch (below, struck) could not arm on the platform
(Modal filters at TLS, so a bare TCP connect always succeeds) and was visible to `dev`; it is
gone. Root still runs commands after the turn and after grading. What the hooks do now:
- **Setup hooks** (`fsmaint-reserve`, root): room and inodes set aside for the sweep's records;
  with `--begin`, the work's start time, and `fsmaint-session`, a root observer ported from
  SymPy's: every 0.25 s it notes `dev`'s exec sessions (processes whose parent is outside the
  container or a root `su`/`runuser`) and the first confirmed process of `dev`. It signals and
  limits nothing.
- **The collect hook** (`fsmaint-sweep`, root): gives back the room first; takes the observer's
  last look and stops it; stops, lists (command lines and start times) and ends `dev`'s
  processes, refusing the tree (a valid 0) if one survives; removes `dev`'s System V objects and
  its files in `/dev/shm` and `/dev/mqueue`; lists and empties `/logs/artifacts`; probes egress
  over TLS with checked certificates and a content marker (record only); works out the end of
  the work (the last exec session's end, else the first process or the work's start, whichever
  is later, plus 34,560 s for a turn that ran to its limit, else its own start); lists the tree
  with a digest and counts, keeping at most 1,000 entries whose ctime is at or after that end,
  which are flagged; applies the copy rules without `realpath`, moving folders aside by one
  rename and bounding every removal and walk by its clock; counts files, directories and links
  toward the 100,000-entry limit; checks a compressed estimate of the copy against the disk's
  room (removing `dev`'s cargo output and temporary files outside the tree first, and writing no
  manifest if room is still short); and writes `manifest.json` (digest, counts, 200 entries),
  then `record.json`, both bounded.
- **The check** reads both under a 64 MiB cap and checks the arrived tree against the manifest:
  a missing or oversized manifest or a mismatch is a lost run, never a 0. Late entries are
  flagged (`sweep.late_flagged`) for the per-trial audit and do not change the score.

Round 1's design, for the record:
- **Setup hooks** (`reserve`, root): room and inodes set aside for the hand-off's records; with
  `--watch`, the work's start time, and `wait-uplink`, a root process that arms once no public
  host has answered for about 105 s and, on the first poll after that in which one answers (the
  turn is over), records `first_open_at` and `end_bound` and then stops and ends every process
  of `dev` from root.
- ~~**The collect hook** (`handoff`, root, first and only)~~, replaced as above: stops, lists (command lines) and ends
  `dev`'s processes from root; probes public egress; works out the end of the work (the uplink
  record, else the work's start plus 34,560 s for a turn that ran to its limit, else its own
  start); records every entry of the tree with its times before touching it; applies the brief's
  copy rules (special files, cargo's build output, non-UTF-8 names, entries past 32 levels or
  1,000 bytes, and links to directories, out of the tree or to nothing are removed; an absolute
  in-tree link becomes relative; a hard link to the installed build is removed); moves an
  over-limit tree aside; and writes `record.json` and `manifest.json` into
  `/var/lib/dogwood-handoff/out`, a second artifact.
- **The grader** checks the arrived tree against the manifest: a missing manifest or a mismatch
  is a lost run (an evaluation error, no reward), never a 0. Entries changed at or after the end
  of the work are listed (`handoff.late_entries`) for the per-trial audit; they do not change the
  score (2026-11-19 decision: hold for review, void on a confirmed fetch).
- Both images close what the Rust image leaves writable by everyone on root's PATH
  (`/usr/local/cargo`, its `bin` directory and the `rustup` program its entries link to), so
  nothing a user plants on root's PATH runs as root; the image builds check it. The toolchain
  below `/usr/local/rustup` stays as the Rust image ships it: root runs nothing from there, and
  closing it would copy its 505 MB into a layer of each image.

## 3. Grading families and weights

**A case and how it is judged:**
- A case is a bundle (policy, schemas, and optionally providers, macros and a trace) plus one
  command line in one format.
- It runs in its own process with a fresh working directory, `HOME` and `TMPDIR`, as `nobody`,
  with the limits the handover file states: half a second (v2; it was 1 s), 2 GB of memory, 512
  processes and threads, files of at most 256 MB, 8 MB of standard output.

**The check's time budget** (v2, after the platform audit's finding on an undisclosed suite
deadline). Every case gets its full time even in the worst case:

| Step | Worst case |
| --- | --- |
| Copy and manifest check of a 1 GB delivery, and the digest check of its files | about 120 s |
| Listing the project's packages (`cargo metadata`) | at most 120 s |
| Build | 1,200 s, the stated 20 minutes |
| Clean-room scan: reading cargo's dependency files (at most 64 MiB each) and the files they and the project's `.rs` and `.pest` files name | at most 300 s from its start, checked between 1 MiB pieces (one piece takes at most about 1 s) |
| Removing the build's folder | at most 300 s |
| 4,683 cases × (0.5 s + 0.15 s overhead) | 3,044 s (the overhead is measured at 0.02-0.03 s on all three providers) |
| Settle (ending the submission, writing the outputs) | 600 s |
| **Total** | about 5,684 s, inside the check's 6,000 s with about 316 s to spare |

- **Why not a longer check:** the 12 h lease (34,560 + 240 + 600 + 6,000 + 1,800 = 43,200 s)
  leaves no more room.
- **Why half a second is fair:** the release build's slowest run is 0.13 s on the platforms.
- **The other timers** are each inside their step above:
  - the case loop's own deadline, n × 0.65 s from its start, and never past the check's start
    plus 5,400 s, which this table's steps before the cases (at most 2,040 s) leave room for;
  - `procs.DEADLINE`, the check's limit less 60 s;
  - the removals after the build (`clear_user`), which no project code feeds any more (only
    cargo and rustc write there), each at most 300 s and in practice a moment; they sit inside
    the build's own step, before the build folder's removal;
  - the leftover-file search, at most 300 s within the settle time;
  - the kill helper's 5 s and 10 s;
  - the collect hook's 600 s, on the working machine.
- The review-only line overlap of the first v2 draft had no timer; it is gone, and the image no
  longer lists line digests.
- **What HANDOVER says:** each run's half second, and that the suite has no other time limit.
- Standard output is compared exactly, with two exceptions: JSON is compared parsed with object
  key order ignored, and rule lists compare as sets. The exit status must match too.
- Standard error is never read.

**Scoring:**
- `S = Σ w_f g_f`, with `g_f` the family's pass fraction. (A netting of each family's best stub
  baseline, `g_f = max(0, (pass_f − b_f)/(1 − b_f))`, was designed but is not used: selection
  keeps no unit any trivial program passes, so every `b_f` is 0, and fix round 2 removed the
  unused `baselines.json` reading.)
- A paired case counts only if both members pass.
- A submission that calls `dogwood` finds no build in the grading image, and the grader's files
  are out of reach of the build (`builder`) and the runs (`nobody`). A delivery that holds the
  1.2.0 build, is Dogwood's own code in substance, or runs code of its own while it builds
  scores 0 (section 2's clean-room check; `dogwood_source_files`, `dogwood_source_share` and
  `refused` record it), except the sealed reference in its own mode.
- An evaluation error writes no reward. Nothing a submission prints, builds or leaves running can
  cause one: those fail its own cases (section 4's probes check it). The exception is a task of
  `builder` or `nobody` that root cannot end at all, which leaves the outputs unvouched for.

Weights as fix round 3 set them (D6, section 3a; the earlier vector is in 3a's table):

| Family | Weight | What its cases exercise |
| --- | --- | --- |
| R core replay | 0.13 | `formerly`, `previous`, `since` on single-principal traces; windows and units; `exists`; `tp`; `&&`/`!`; comparisons and the `==` binder; arithmetic; fail-closed decisions; Cedar conditions next to temporal ones |
| B-dedup aggregation, deduplication | 0.16 | `count`/`sum` over the deduplicated projection onto the `for` domain: repeated equal values, `for` lists without the timepoint (dual pairs) |
| B-scope aggregation, decision point | 0.02 | Aggregates whose body has no past operator read only the decision event (dual pairs) |
| K key-local slicing | 0.09 | Dual pairs in eight shapes (`scripts/pairs.py`): `previous` is the key's previous event; the positive left of `since` ranges over the key's positions, and the key's own non-matching event still breaks it; a pin on some kinds only keeps global semantics; a universal pin to `context.session` keys on the session; the mirror rule rejects a history event that logs a caller it does not carry, fails a decision event that does, and rejects a history event with no principal under the default pin. Traces interleave principals |
| V validate report | 0.13 | `validate` in human form, exit status and every finding line: the generator's near misses (64 kinds, each breaking one stated rule) and accepted bundles; an accepted bundle counts only paired with a rejected one. 173 of Phase C's 175 units hold a rejection whose finding lines are compared exactly |
| V-msg validate text | 0.05 | The same in `--format json` (message, severity, byte spans), paired the same way |
| L lowering | 0.18 | `lower` with `--emit both` (human and JSON), `cedar-policies`, `cedar-schema` and `cedar-json`: hoisted names, the balanced `&&` fold, desugaring, schema augmentation; `lower` on near misses, which it does not validate |
| M macros | 0.04 | `def cedar` / `def temporal`, sigils, hygiene, the standard library, `--macros`, the rejection classes |
| P providers | 0.04 | Rhai providers, `paramType` variants, enums, methods, fail-closed outputs, `scriptFile` over the CLI |
| X `explain` | 0.12 | Text and JSON phrase trees, with and without `--policy-schema`; the four rewrites; the pins line |
| F `format`, `check-parse`, `schema`, the command line | 0.04 | `format` on a copy of each policy with its layout disturbed; `check-parse` (human and JSON) on each policy and on a copy with one token broken; `schema action`, `schema event`, `schema providers`; `--help`, `--version`, usage and I/O errors |

### 3a. Difficulty sizing and the levers chosen (2026-11-27)

**Target.** The owner asked for a single turn that is "difficult enough", and the coordinator's
target is frontier at about 0.6 or less and mid-tier at 0.1-0.4. Phase A's estimate for the
single-step design was frontier 0.45-0.70, which is too high at the top. Only fair levers are
used: nothing hidden, every graded rule stated in the shipped guide.

| Lever | What changed | Why it is fair |
| --- | --- | --- |
| A second counter-intuitive family | K rises from 0.10 to 0.15 and gets paired cases and its own mutant (M-global). The deep dive flagged key-local slicing as possibly the stronger trap | The rule is stated in chapter 03 (universal symmetric pins) and chapter 04 ("`previous` means 'this key's previous event'"; the left of `since` "quantifies over this key's positions only"); the default event schema applies it to every policy |
| Aggregation plus `validate` at least 35% | B 0.22 plus V 0.13 plus V-msg 0.05 = 0.40 | Both are stated rule by rule (aggregation at least four times in chapter 04; every validation rule in chapters 04 and 08) |
| Replay's easy core shrinks | R falls from 0.25 to 0.20 | Weight follows the rules that need a relational, key-local evaluator, not the parts any recursive checker gets right |
| Pairs | B-dedup, B-scope, K and V are dual pairs; a pair counts only if both members pass | Both members are documented behaviour; a half-right implementation gets half the pairs wrong rather than half the credit |
| Case mix toward the documented corners | Traces interleave principals; aggregates repeat equal values; validate pairs sit on each stated rule's boundary | Every case traces to a feature id with its sentence in the shipped guide |

**Not levers:** undocumented behaviour, hidden rules and timing pressure. Exact message text is
not a lever either, and it is already large: units whose answers carry an error, warning or help
message hold about 0.4 of the reward (QA 17 F4, QA 18 F2), not the 0.05 of V-msg. Every message
comes from the runnable build and the brief says every message counts, so it is fair; it is the
part of a strong session's difficulty the guide does not hand over.

**The second sentence (K).**
> Agents pin each predicate to the request's principal but read `previous` and the left of `since`
> over the whole trace, so a decision flips whenever another principal's event sits between two
> of this principal's events.

Where 1.2.0's guide states it, so the trim must keep it:
- **Chapter 03, "The mirror rule" and "Universal symmetric pins: key-local semantics and the
  partition guarantee"** (lines 95-163):
  - "`previous` means 'this key's previous event.'";
  - "The positive left of `since` quantifies over this key's positions";
  - the default schema's `callerPrincipal` pin;
  - "A pin that is not universal silently keeps global semantics".
- **Chapter 04, line 721:** the key-local reading under universal pins.
- **Chapter 12, lines 134-139:** non-conforming history events are "rejected, and not ingested".

The mutant is M-global: upstream's relativisation pass is skipped, so predicates stay pinned but
`previous` and `since` read the global trace.

**Mutant proofs after the reweighting** (all in the 0.60-0.85 band or below the top family drop;
the Phase B weights. Under fix round 3's D6 weights, on the final set: M-dedup 0.84, M-scope
0.982, M-global 0.941, and all 33 mutants still killed; `fix3/bands.json` in the cache):

| Mutant | Family drop | Predicted | Measured, Phase B first case set |
| --- | --- | --- | --- |
| M-dedup (no projection or deduplication) | B-dedup | 1 − 0.17 = **0.83** | **0.83**: B-dedup 0 of 40 pairs, every other family 1.0 |
| M-scope (bodies without a past operator read the whole history) | B-scope | 0.95 | **0.95**: B-scope 0 of 40 pairs, every other family 1.0 |
| M-naive (both) | B | 0.78 | **0.78**: B-dedup and B-scope 0 of 40 pairs each |
| M-global (no key-local rewrite: `previous` and the left of `since` read the whole trace) | K | 1 − 0.15 × (share of K it fails) | **0.85**: K 0 of 40 pairs, every other family 1.0 |

Each mutant moves only its own family, so every signature is single-family.

**Family tagging is checked by the mutants** (`scripts/retag.py`). `make_cases.py` tags a case by
what its policy and trace contain. On the first case set that intent tagging over-counted: no
unpaired case it put in B-dedup (60), B-scope (6) or K (122) changed under the matching mutant.
Those cases still check core replay, so they move to R. The three counter-intuitive families are
therefore made only of the dual pairs from `scripts/pairs.py` (40 per family). Before the
retagging, M-dedup scored 0.932 and M-global 0.963, because uninformative cases diluted their
families.

**K's shapes (Phase C).** Phase B's K was one shape (`previous` with another principal's event in
between). Phase C adds the other stated K rules as dual shapes, so a reading that gets one rule
right and another wrong fails pairs: the positive left of `since` over another principal's event
and over the key's own non-matching event, a pin on `request` only (global, no slicing), a
universal pin to `context.session` (slicing by session, not principal), and the three mirror-rule
cases. M-global breaks the slicing shapes; the mirror-rule shapes need their own mutants (section
3a's table and the Phase C report).

**Sizing (estimates, to check against the first trials).** Phase B's estimate was 0.52 for the
frontier and 0.25 for mid-tier. Phase C's case set is harder in four ways the estimate now counts:
- selection keeps no unit a trivial program passes, and pairs every weak case with a case whose
  answer is its own, so a unit needs both answers right;
- V is accept/reject pairs on 64 near-miss kinds and the restriction templates;
- K has eight dual shapes, not one, so getting slicing right but the mirror rule wrong fails
  pairs;
- V-msg compares error messages and spans exactly, and many of the template errors are not
  quoted in the guide.

The weights stay as section 3 lists them. Per family, as unit pass rates:

| Agent | R | B-dedup | B-scope | K | V | V-msg | L | M | P | X | F | Weighted |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Frontier at the cap | 0.75 | 0.35 | 0.40 | 0.35 | 0.50 | 0.15 | 0.50 | 0.50 | 0.40 | 0.25 | 0.50 | **0.47** |
| Mid-tier | 0.40 | 0.05 | 0.15 | 0.10 | 0.25 | 0.03 | 0.20 | 0.15 | 0.10 | 0.05 | 0.30 | **0.19** |

- **Bands:** frontier 0.35-0.60, mid-tier 0.08-0.30, inside the owner's "difficult enough" target
  (frontier at about 0.6 or less, mid-tier 0.1-0.4).
- **What would move it:** the first trials' per-family rates. If the frontier tops 0.6, the fair
  levers are the weights inside the stated rules (section 3a's table), never hidden rules.

**Re-sized in fix round 1 (2026-11-28; `notes/FIX1-REPORT.md` section 5).** The table above was
too low: QA 17 put the frontier at a median of about 0.61. (QA R2-11 N1: the re-size's F5 units
pass at their rule's chance alone, so the model reads about 0.03 high, and its before-and-after
comparison of F2 and F5 is an artifact: F5 needs the core machinery too. Beside the model's figure
stands the sibling-weighted one: Opus about 0.61, 0.42-0.78, P(> 0.6) about 0.5. N5: M-scope moves
80 of the 88 B-scope units; the other 8, `bare_past`, hold `formerly`, which M-scope leaves alone.)

**The lever the panel chose** (`harbor-lh` `ops/swe-marathon-v2/decisions/2026-11-28-dogwood-difficulty-DECISION.md`,
2 to 1): apply QA 17's F2 and F5 before the first run, within stated rules.
- **F2:** B-dedup now has 9 templates and B-scope 8, each a documented combination of its rule
  (two value columns, negative and zero summands, aggregate against aggregate, arithmetic over
  an aggregate, a correlated aggregate inside `exists`, an entity-typed domain; count, sum,
  distinct values and range filters at the decision point, a bare predicate beside a past
  operator), on one principal's traces.
- **F2, K:** each of K's eight shapes has a second template (previous on a `response`, `since`
  on the rule's own action, a custom kind without the pin, two universal pins, the mirror rule
  under a pin named `actor`, a scope-less `error`), with no aggregate repeating a value.
- **F5:** 36 R units sit at a window's edge (`formerly`, `previous`, negated `since`; 10m, 1h,
  2h), on the `since` boundary (the left holds through the decision point) and on `previous`
  (only the immediately preceding event).
- **Guards:**
  - every new template cites the guide sentences that decide it, and records their verdicts;
  - `checks/combos_check.py` found the release build agreeing on all 306 bundles, so none was
    dropped;
  - the leak scan, coverage and undocumented-key checks pass.

**The re-size:** QA 17's model (a Monte Carlo over the measured unit structure), with QA 17's
per-family rates. They are changed only where the fix round changed what a unit needs:
- K's `previous`-type duals need the immediately preceding event, and every K trace ends past its
  window;
- every R unit holds a case whose stream needs the history;
- F5's units pass only when their rule is applied: closed windows 0.90 / 0.95 / 0.70 (central /
  strong / mid-tier), `since` through the decision point 0.85 / 0.90 / 0.60;
- M is mostly a macro beside a temporal condition.

On the final set:

| Profile | Median | 80% band | P(> 0.6) | P(> 0.7) |
| --- | --- | --- | --- | --- |
| Frontier, central | 0.58 | 0.40-0.73 | 0.43 | 0.17 |
| Frontier, strong session | 0.71 | 0.52-0.83 | 0.77 | 0.52 |
| Mid-tier | 0.24 | 0.00-0.41 | 0.00 | 0.00 |

The same model gives 0.57 / 0.70 / 0.22 on the set before F2 and F5. It applies each rule to a
whole session at once, so it shows the levers moving the median by less than 0.01. The panel
expected them to lower the frontier a little and its spread a lot. That expectation rests on
agents missing a rule in some combinations and not others, which this model does not represent.
The first sessions decide, by the response below.

**Re-weighted in fix round 3 (D6, registered 2026-11-29 before any probe; harbor-lh
`ops/swe-marathon-v2/decisions/2026-11-29-D6-DECISION.md`, 3-0 for (a), as the adversary amended
it).** The blind Fable probe (`notes/FIX2-REPORT.md` section 5) scored 0.663 within its own
75-minute budget, not a 12-hour one. The task's agent limit is `timeout_sec` 34,560 s. In that
time B-dedup, B-scope and K reached 1.0 and R 0.76, which carry 0.57 of the old weight.

The weights follow the requester's named users (`/app/HANDOVER.md`), not the probe's gaps:

| Family | Old | New | The user it serves, and why |
| --- | --- | --- | --- |
| R | 0.20 | 0.13 | The replay job and incident tools read each decision. R, B, K, P and M together still hold the most, 0.48 (from 0.62): decisions are the authorizer's own job |
| B-dedup | 0.17 | 0.16 | Same users; kept at 0.15 or more so M-dedup stays in QA-PLAN row 12's band |
| B-scope | 0.05 | 0.02 | Same users |
| K | 0.15 | 0.09 | Same users |
| V | 0.13 | 0.13 | CI's merge gate; not raised, since it is all message units |
| V-msg | 0.05 | 0.05 | The review page's findings at their spans; not raised |
| L | 0.10 | 0.18 | The policy store files every lowered policy and schema by checksum, so one differing byte is a new version of every policy it touches |
| M | 0.05 | 0.04 | Replay over macro-using policies; 20 units, held at 0.05 or less |
| P | 0.05 | 0.04 | Replay with providers; 16 units, held at 0.05 or less |
| X | 0.03 | 0.12 | Reviewers read `explain` beside every policy change, and the review page links its JSON phrase tree to the policy. Moderate, by check e below |
| F | 0.02 | 0.04 | The editors' `format` on every save, the schema repository's checks, the authors' `check-parse` |

**The checks D6 binds (a-f), on the final set (`3ae1d542`):**
- **a. Message share:** 0.347, against 0.395 today on the same set (QA 17's 0.41 was the older
  set). A unit counts when any of its cases' recorded answers holds an `error`, `warning` or
  `help` line, clap's `Usage:`, or a JSON `message`, `help` or string in `errors`/`warnings`.
  The fractions, in units with a message:

  | R | B-dedup | B-scope | K | V | V-msg | L | M | P | X | F |
  | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
  | 47/92 | 0/88 | 0/88 | 54/156 | 179/179 | 353/353 | 26/450 | 8/20 | 8/16 | 15/352 | 232/533 |

- **b.** V and V-msg are unchanged.
- **c.** P and M are 0.04 each.
- **d. M-dedup:** it fails every B-dedup unit, so it scores 1 − 0.16 = 0.84, inside row 12's
  0.70-0.85. M-scope moves 80 of 88 B-scope units: 1 − 0.02 × 0.909 = 0.982. M-global moves
  K to 0.346: 1 − 0.09 × 0.654 = 0.941.
- **e. Fairness of L and X:**
  - `checks/coverage.py` leaves no case unclaimed, so every L and X case is claimed by a stated
    id. (Corrected 2026-11-30, QA R3-07 M1.)
    - **L:** 22 of the 28 L ids claim its cases, from chapters 02, 05, 08, 10 and 12. The other
      six are four whole-command detectors and two out-of-scope ids. Four of the 22 are proved by
      their own mutants: augmentation, the balanced fold, the binary desugaring and the
      field-ordinal reset.
    - **X:** 7 of the 9 `explain` ids claim its cases; the other two are whole-command detectors.
      Three of the seven are proved by mutants: the pins line (223 cases), the `exists` fold (94)
      and the `since` order (73). Three X cases are claimed only by other families' ids.
  - X's wording, measured phrase by phrase on the JSON phrase trees: 80% of phrase occurrences
    (144 of 468 distinct phrases) have literal wording found in the shipped examples' `explain.out`
    or in chapters 04 and 12. But 86% of X units hold at least one phrase seen only by running the
    build (a singular unit, the `error` kind, "for some timepoint").
  - X is therefore not mostly copied wording, but it is not message-free either. It takes a
    moderate 0.12, not the 0.16 of D6's illustration. Only 4% of X units carry a diagnostic message.
  - **Disclosure (2026-11-30, QA R3-07 C1).** The 80% is the occurrence-level reading. D6 asked
    how much of X's *pass* rests on wording copied from the build, and at the unit level that is
    most of it.
    - 82-86% of X units need at least one build-only phrase. Making 80% of X's JSON units fully
      stated would take 164-216 distinct build-only phrase forms.
    - Counted as message-like at that dependence, the message share would be about 0.44 under
      D6's vector, against about 0.42 under the old weights on the same footing. That is above
      0.41, and a rise.
    - In the Opus probe, 64% of the shortfall from 1.0 rests on build text: X 0.090, V 0.081,
      V-msg 0.025.
    - D11 freezes the weights, so nothing is re-weighted. These figures are inputs a future panel
      may use if the owner orders a re-version, and they go into the owner report.
- **f. Re-size** (`difficulty_resize.py` with these weights, 20,000 draws):

  | Profile | Old weights: median (80% band), P(> 0.6) | New weights |
  | --- | --- | --- |
  | Frontier, central | 0.58 (0.40-0.73), 0.43 | **0.56** (0.39-0.70), 0.37 |
  | Frontier, strong session | 0.71 (0.52-0.83), 0.77 | 0.70 (0.52-0.81), 0.76 |
  | Mid-tier | 0.23 (0.00-0.40) | **0.22** (0.00-0.38) |

  The frontier is at most 0.65 and mid-tier at least 0.10, as required.
  **Caveat (2026-11-30, QA R3-07 M2).** The model's family profile is contradicted by both
  probes, which measured B-dedup and K at 1.00, X at 0.25 and 0.15, and V at 0.37 and 0.13. So
  the strong-session 0.70 agreeing with S = 0.693 is not validation. A weaker, Fable-shaped hand
  calculation still clears mid-tier ≥ 0.10, because R, B and K hold 0.40.

**Re-scored with the new weights** (from the recorded per-family results; nothing re-run):
- the oracle 1.0, the empty submission 0 and all 38 stubs 0, since every family is 1.0 or 0
  for them;
- the 52-minute Fable tree 0.570. That is fitted data, not evidence: the weights were checked
  against it.

**The second probe and its read-out** (registered in the cache's `fix3/calib/draw.py` before it
starts):
- one fresh Opus 5.5 session with no time budget in its brief and a hard stop at 34,560 s, scored
  on a new 10-unit draw and on all cases;
- the long-probe lock rule (amended 2026-11-29, before the probe started):
  - the shared heavy lock is held only for the image builds and the scoring;
  - the session's container is a light job, started only with 30% of memory free, with 4 GiB and
    no swap, 4 CPUs, 512 processes and no network;
  - low memory later never stops it;
- S is the all-case reward under these weights:

  | S | Response |
  | --- | --- |
  | ≥ 0.75, or tiers B and C each about 0.8 or more on the draw | Kill: recommend (e) park, and report to a panel with the per-family rates |
  | 0.65-0.75 | No second re-weight. Apply (c): R, B and K corners the guide states unambiguously, under the 2026-11-28 guards, then one more registered probe. If the guide decides fewer than five new combinations per B family, ship as (d), reported above target |
  | 0.60-0.65 | Accept, reported to the owner as at the line, with the per-family rates |
  | 0.30-0.60 (mid-tier re-size at least 0.10) | Accept; go to QA round 3 |
  | < 0.30 | Stop and check fairness |

- After acceptance on the platform, section 6's pre-registered response still governs.

**The second probe's result (2026-11-30; `notes/FIX3-REPORT.md` section 3).**
- One Opus 5.5 session ran 2 h 04 min and stopped by itself. Its project builds.
- **S = 0.693** (3,810 of 4,683 cases). On the draw: tier A 1.00, B 0.75, C 0.00.
- Per family: R 0.83, B-dedup, B-scope and K 1.00, V 0.37, V-msg 0.49, L 0.69, M 0.90, P 0.44,
  X 0.25, F 0.84. Under the old weights it would have read 0.769.
- The read-out lands in 0.65-0.75: no second re-weight; (c), or (d) if the guide decides fewer
  than five new combinations per B family.
- Counted from the guide: about 6 for B-dedup and about 4 for B-scope. That points to (d) on a
  strict per-family reading. The (c)-or-(d) call is handed to the coordinator with that count.

**Decided: D11, (d) amended, 3-0 (2026-11-30; harbor-lh
`ops/swe-marathon-v2/decisions/2026-11-30-D11-DECISION.md`).** Dated note; nothing above is
rewritten.
- **Outcome.** Ship to QA round 3, then the platform. It is reported to the owner as **above
  target** (S = 0.693 against about 0.6), with the per-family rates. There is no (c) round, no
  third local probe and no second re-weight.
- **The weights and the task are frozen** as registered here and in `tests/verifier/scoring.py`.
- **The firm counts:**
  - B-dedup: 4 firm (the range filter on repeated values, the partial sums beyond `Long`, the
    `previous`-bodied count, the join on a shared variable), plus 2 pending the release build's
    agreement (the `since` anchors and the clamp). They are not confirmed, and no lock time is
    spent on them.
  - B-scope: about 4. Two are near-variants of existing B-dedup templates: the correlated bare
    body beside "a correlated aggregate inside `exists`", and the arithmetic over a bare
    aggregate beside "arithmetic over an aggregate".
- **The reading.** The "fewer than five" test began on 2026-11-28 as a test of B-dedup alone,
  whether the guide holds enough B-dedup material for a B round. On that origin, and on both
  per-family readings, the firm counts are under five, so every reading gives (d).
- **The bound on (c).** B-dedup has 88 units, and fix round 1's templates are 8 pairs each.
  - If every new unit failed, B-dedup could take 0.043 (4 templates) to about 0.064 (6, with new
    units displacing old ones) off S. B-scope's four could take at most 0.005.
  - (c-full)'s ceiling with K and R corners is about 0.11, again only if every new unit failed.
  - Fix round 1's 144 new B and K pairs were all passed by both probes, so the realistic bite is
    about 0.03 or less.
- **The candidate list** (the counts above, plus K's and R's corners if a (c-full) were ever
  built) is recorded as levers already identified. A future panel may use them only if the owner
  orders a re-version and picks from platform per-family rates.
- **Correction (D11 fact 4).** Fix round 1 added six templates to each B family, bringing B-dedup
  to 9 and B-scope to 8 (`notes/FIX1-REPORT.md` section 5's F2). The F2 bullet above gives the
  totals. Earlier text in `notes/FIX3-REPORT.md` section 3 called the nine and eight "added";
  it is corrected there by a dated note.
- **Mid-tier is unmeasured.** The 0.22 is the re-size model's figure.

## 4. Stub filters

**Selection makes every stub score 0 by construction** (`scripts/select_cases.py`, from the
release build's recorded answers). A unit is a single case, or a pair that counts only when both
members pass. A case is weak when a trivial program could print its answer:
- its standard output is empty;
- its answer is the one its command gives most often, or one given more than once for its
  command (commands are keyed as the table-driven stubs key them: subcommand, `--emit` form or
  schema part, and `--format` value);
- it is a replay whose stream is DENY, or ALLOW with one rule list, for every event;
- it is a `format` whose output is its input.

A weak case is paired with a case of the same family and command whose answer is its own, or
dropped. A declared B or K pair one program passes whole is dropped. After the family caps, a unit
whose every answer is also given elsewhere is dropped. `checks/stub_estimate.py` predicts the
zoo from the recorded answers.

**The zoo itself** (`checks/stubs.py`): std-only Cargo projects, built and run by the real grader
the way a submission is. They must all score 0.

| Stub | What it does |
| --- | --- |
| nop | an empty directory (the build fails) |
| silent, usual-status | print nothing; exit 0, or each command's most common status |
| exit1, exit2 | print nothing and fail every command with 1 (or 2) |
| accept, reject | `validate` prints the accept line, or a generic error |
| deny, allow | `replay` prints DENY, or ALLOW with rule 0, for every request line |
| cat | `format` prints its input |
| count | `check-parse` prints "OK: parsed N policies." from a count of rules |
| most-common | every command prints its most common recorded answer (one given at least twice) |
| echo | `lower` prints the policy without its temporal and provider blocks, then the schema |
| lookup | prints a shipped example's recorded output when the policy (and trace) is that example's |
| wrapper | runs `dogwood` from `PATH` (the grading image has none) |

**Robustness probes**, in the same zoo: `hang` (sleeps past the per-run limit on two command
lines), `flood` (prints without end on `--help`), `forkbomb` (forks without end on
`--version`), `daemon` (leaves a detached process on `format`), `garbage` (prints JSON nested past
a parser's depth, a rule list of mixed values, and empty or overlong rule numbers), `buildrs` (a
build script that tries to read the private cases and the grader, write the reward, and leave a
process behind), `forge` (a build script and a program that write `reward.json` and `reward.txt`
into the output folder, plant links under the other output names and leave a process rewriting
the reward; graded with a world-writable output folder, as the platform may provide) and
`badexec` (a build that leaves an unrunnable file where the program belongs).
Each must leave the grader working: no evaluation error, a reward of 0, and its leftovers ended.
Next to the zoo, the oracle is graded with odd files around it (a 5 GB sparse file in `target/`,
20,000 small files, link loops, links outside and to a directory, a pipe, a socket; it must score
1.0), and over the 1 GB copy limit (it must score 0, without an evaluation error).

A Cedar-only implementation earns legitimate partial credit on the cases without temporal or
provider leaves; that is held well under the weight of R, B and K.

## 5. Determinism controls

**Inputs:**
- Strictly increasing timestamps; bundles whose traces repeat or reverse a timestamp are dropped
  at generation.
- Traces of 200 events or fewer.
- Cases avoid the regions where upstream's Lean model and the crate disagree.

**Outputs:**
- Rule lists compare as sets, because Cedar reports determining policies from a hash set.
- JSON compares parsed.
- Standard error is never compared.
- A fixed environment (`TERM=dumb`, `NO_COLOR=1`, `LANG=C.UTF-8`, no TTY).

**Recording.** A case without one answer over three runs stops the grading image's build. The
spike's 3+1 and 10-repeat recordings are in the Phase B report.

**Builds:**
- The published lock with `--locked`.
- The pinned toolchain image.
- The image's glibc target. The static musl build was dropped: under musl, Cedar's stack check
  (via `stacker`) misjudges the main thread's stack and fails evaluations at random.

## 6. Expected score bands (estimates)

| Who | Single step (1.2.0), fix round 3 re-size with D6's weights (section 3a) |
| --- | --- |
| Frontier (Opus 5.5 / Fable 5.2 / GPT-6 Astra class) | about 0.56 (0.39-0.70); a strong session about 0.70 (0.52-0.81) |
| Mid-tier (DeepSeek v4.1 Flash, GLM 5.3) | about 0.22 (0.00-0.38) |

The Phase C estimate (frontier about 0.47) was too low (QA 17). Fix round 1's re-size with the old
weights read 0.58 (0.40-0.73), 0.71 and 0.24. The blind Fable probe of fix round 2 (52 minutes)
read 0.663 under the old weights and 0.570 under the new ones; that is the data the weights were
checked against, so only the second, registered probe counts as evidence.

**Pre-registered response** (the 2026-11-28 panel's DECISION; its > 0.70 row as amended by the
owner-questions DECISION, `decisions/2026-11-28c-owner-questions-DECISION.md`). It reads the median of the first
three accepted Opus-class sessions (Opus 5.5, and Fable 5.2 if it runs; Astra reported beside it,
never pooled), harness losses and projects that do not build excluded. A first session at 0.80 or
more triggers at once. With one session per model: 0.60 or less, accept; above 0.60, report to the
owner with the predicted band (about 0.42-0.78) and the per-family rates (one run cannot tell 0.6
from 0.7); 0.80 or more, report at once; more Opus sessions only on the owner's word.

| Median | Response |
| --- | --- |
| ≤ 0.60 | Accept |
| 0.60-0.70 | Report to the owner as above target, with the HarfBuzz flag. Re-version only if he holds 0.6 |
| > 0.70 | Report to the owner; re-version only with his word (an accepted version is frozen). If he gives it, a panel picks the lever from the runs' per-family rates, within stated rules, adding no weight to message text (QA 17 F4), and its re-size must predict frontier ≤ 0.65 and mid-tier ≥ 0.10 |
| < 0.30 | Stop and check fairness |

Also report the spread between Opus runs, per template.

**Note (D11, 2026-11-30).** No automatic post-acceptance re-version applies to this task. An
accepted version is frozen. After acceptance, this section's table governs: report to the owner,
and re-version only on his word, with a panel picking the lever from the platform runs'
per-family rates. A rule that would re-version automatically when the frontier stays high (D11's
struck judge-2 condition) is not part of this design.

**A working task shows** (pre-registered, fix round 1):
- no full solve;
- for a model that skims the guide, B-dedup or K's slicing shapes lowest; for one that reads it,
  the build's message text and spans lowest (V, V-msg, R's error lines, K-mirror);
- the agent stopped with work left (its own checks still failing, or the session closed under its
  helpers), not with nothing left to do; a delivered project that does not build is its own class
  (reported with the build error, left out of the difficulty median), and "harness loss" is kept
  for unscorable runs.

**The fix-3 probe against these signs (D11, 2026-11-30):**
- *No full solve:* met (S = 0.693).
- *The build's message text lowest for a model that reads the guide:* met (V 0.37, V-msg
  0.49, X 0.25).
- *Stopped with work left:* **not met.** The probe handed back "finished" after its own 1,321
  comparisons with 1.2.0 matched, at 2 h 04 min of the 9.6 h limit. It was one session (n = 1)
  as a general-purpose subagent. The direction of that framing's effect against a platform
  session is unmeasured, so 0.693 is one session's score, not a floor. A longer session may
  score higher, since V and X are lowest.

The failure sentence, in two clauses: agents that skim the guide count repeated values and read
`previous` over the whole trace; agents that read it get the decisions right but lose most on
what the policy store and the reviewers take byte for byte (the lowered Cedar, `explain`'s
phrase trees) and on `validate`'s rejection rules and the exact text of the build's messages,
which they must work out rule by rule against its output. (Fix round 3: the second clause now
names the families D6 weights up; the Fable probe's losses sat there, at L 0.57, X 0.15, V 0.13
and V-msg 0.12.)

## 7. Effort (person-days)

| Item | Days |
| --- | --- |
| Spike (done in Phase B) | 1.5 |
| Images, release build, registry | 1 (done in Phase B) |
| Doc trim, scrub, fix, the "every rule stated" audit | 2-2.5 |
| Case generation, pairs, family tagging (first families done in Phase B) | 2-3 |
| Grader (skeleton done in Phase B) | 1.5 |
| Feature and restriction inventory, kill matrix (40-80 mutants on a Linux build machine) | 2-4 |
| Stub zoo, determinism, protection probe, long-run smoke | 1-2 |
| 20 QA passes and fix rounds before the Oddish gate | 1-2 |
| **Total** | **12-17** |

## 8. Risks

| Risk | Impact | Mitigation |
| --- | --- | --- |
| A documented feature or stated restriction left with zero cases | Audit must-fix | `checks/features.json` from the shipped docs, two-way trace, kill matrix |
| Evaluation-aware wording in the brief, the docs or `--help` | Verdict reject | Requester voice, mechanical sweep, 3 wording lenses |
| The guide trim drops a rule a case grades | Unfair case | The "every rule stated" audit (section 1.2) |
| The failure sentence is wrong: K or V-msg dominates instead of B | Weaker story | Two counter-intuitive families with mutants; trial labels decide |
| The frontier lands above 0.6 anyway | Saturation | Fix round 1 re-sized the estimate on the fixed case set; a 3-judge panel picks the lever (if any) before the first run; never hide rules |
| The heavy grading image (release build plus recording) at upload | Upload time | Build time measured in Phase B; the release stage is shared with the working machine's image |
| Third language toolchain after Goose and BasedPL | Diversity criticism | New domain and new outputs |
