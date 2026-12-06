# Goose compiler rebuild

Author notes. Nothing in this file is shipped to the agent or to either image.

**Status:** the files here are version 19's source (2026-12-06; see the development log), prepared and not
uploaded. Version 18 is on Oddish as version 14, version 13 as version 11, version 11 as version 10. Oracle validation is **pending** (see
Initial feasibility). `scripts/package_step.py`
builds the uploaded bundle from them byte for byte, given the private cases, the visible examples and the build
marker, none of which are in Git. Version 6 was accepted on Oddish (QA verdict accept, high confidence); version 7,
another author's upload, was rejected on eight audit findings, which version 8 answers. Version 6's scores and failure
mode are under [Calibration](#calibration-version-6).

The agent gets an execute-only copy of `goose`, the compiler of the Goose programming
language (github.com/aardappel/goose, Apache-2.0, first published 2026-08-30, pinned at
`745901f`), with its documentation, its standard library's sources, its sample programs and
example runs, and writes a compiler that prints the same output. It is a MirrorCode-style task
on a target too recent to be in the training data of the models it is meant for. It replaces
`markdown-linter-rebuild`, which a cheap model nearly solved in one session (0.991).

The copy is a hardened build (`common/hardening/`): `goose run` runs a program inside the
compiler's own process, so every way for a program to bring code or a raw memory read into that
process is removed, and each build proves it before the image is used.

One step is implemented. Round 7 answered two platform findings of 2026-11-19 (public egress
returns to the sandbox between the agent's turn and the collection of `/app/rebuild`, and a
turn that runs into the platform's 9.6 h cap is never graded); round 8 answers the pre-trial
audit of version 5, which read the hooks' names and comments as cues to the solver, and round 9
the re-check of round 8 (QA pass 07g). See [Remaining work](#remaining-work).

## Calibration (version 6)

Version 6 is the round-9 bundle `e15affef6c60` (commit `389f576`), uploaded on 2026-11-20. The
platform's source audit found nothing. Its QA verdict is accept: every model run is a good
failure, with no task defect, harness error or shortcut. The verdict was drawn on 2026-11-20 on
the DeepSeek and GLM runs, and again on 2026-11-27 with the Opus 5.5 run added. All runs are in
experiment [f14b3da8](https://www.oddish.app/experiments/f14b3da8).

| Run | Trial | Reward | Cases passed |
| --- | --- | --- | --- |
| Reference (`solve.sh` builds the original) | 53, 54 | 1.0, 1.0 | 1,495 of 1,495 each |
| No-op | 55, 56 | 0.0, 0.0 | 0 of 1,493 each |
| Opus 5.5 (claude-code 2.1.331, effort max) | 67 | 0.544 | 813 of 1,495 |
| DeepSeek V4.1 Flash (claude-code 2.1.296) | 60 | 0.298 | 445 of 1,493 |
| DeepSeek V4.1 Flash (claude-code 2.1.296) | 61 | 0.359 | 536 of 1,495 |
| GLM 5.3 (claude-code 2.1.296) | 62 | 0.304 | 455 of 1,495 |

Trial numbers are the suffix of `swe-m2_software-engineering_goose-compiler-rebuild-9979b548-NN`.
Each image build records its own set of cases, hence 1,493 or 1,495. The reaper fired at
33,900 s in all four model runs, so none stopped on its own. In GLM's run the harness resumed the
session after the reaper and ran to the platform's cap, and the run was still graded. Opus's run
is the platform's second attempt; nothing was kept from the first.

**Failure mode:** they never finish the type checker, so code the real compiler rejects gets
through and the error messages don't match, which is most of the lost score.

Cases passed, by kind:

| Kind (cases) | Opus 5.5 | DeepSeek 60 | DeepSeek 61 | GLM 5.3 |
| --- | --- | --- | --- | --- |
| `check`, JSON diagnostics (579) | 248 | 112 | 123 | 128 |
| `rejected`, `run` on a program that must not compile (125) | 42 | 5 | 3 | 4 |
| `run` (487; 485 in trial 60) | 286 | 185 | 207 | 233 |
| `modules` (103) | 69 | 36 | 42 | 36 |
| `library` (83) | 51 | 32 | 47 | 34 |
| `format` (99) | 98 | 58 | 96 | 4 |
| Command line (19) | 19 | 17 | 18 | 16 |

The two diagnostics kinds are 47% of the cases and 55 to 61% of each run's failures. Opus passed
41% of them and the other three 17 to 19%. At the end, three agents were still working on type
rules: generic call matching (Opus), optional references (GLM) and `const` errors (DeepSeek 60).
DeepSeek 61 judged the whole language out of reach and built a subset. The platform's reviews
found one agent wondering whether the work was graded on the examples file (DeepSeek 61) and
could not assess another (DeepSeek 60); neither changed the verdict.

## Development log

### 2026-12-06 (version 19c: link texts carried for the whole supported domain)

Session-b's review of v19b (bundle `ab4977e7`) returned REVISE. The literal texts of absolute internal links were
carried in the record only up to 16 MiB of hex. Past that, links arrived relative and the changed tree was graded,
an exception the public deployment contract does not make. A paper counterexample with 5,000 links of 2,019 bytes
each needed 20 MB of hex.

**The bound.** The brief's 1,000-byte path limit does not bound a link's text: `./` and `..` lengthen a text without
moving where it resolves. The bound is the kernel's: a link's text has at most 4,095 bytes (PATH_MAX, 4,096, less
the terminating NUL; symlink(2) refuses longer). A tree within the brief's limits has fewer than 200,000 entries, so
it holds fewer than 200,000 links, and their texts total at most 199,999 × 4,095 = 818,995,905 bytes.

**Carrying every text.**
- *Which links.* Every link the fixer rewrites for the copy has its literal text carried: an absolute text that
  resolves inside, or a relative one that climbs out and back.
- *Where.* The texts go in the mark (`.manifest`, already reserved for deployment's records), after its notes and a
  NUL byte, in inventory row order. The notes never hold a NUL.
- *How it is bound.* Each link's inventory row carries `[sha256 of the copy's text, length of its own text]`, and the
  record's `link_texts` holds the count, total bytes and sha256 of all of them. Nothing is capped, so there is no
  fallback to relative text.
- *Fixer note.* It now gives each text's length rather than the text, so the mark does not carry the text twice.
- *Collector faults.* A text the collector cannot carry exactly is the machine's failure: the mark says `error`. That
  covers a link that is no longer the one the fixer made, and a text that is empty, over 4,095 bytes or holds a NUL.

**Checking and giving back.** The verifier reads the texts from the end of the mark in 1 MiB chunks: once whole
against the recorded sha256, then text by text. Each link is replaced with its own text before any directory is
restricted. Each of these is an evaluation error with no reward:
- a missing NUL;
- a count, byte total or sha256 that differs from the record;
- a text cut short;
- a length outside 1 to 4,095 bytes;
- a text holding a NUL.

No changed tree is graded. Notes stop at the NUL; `manifest_notes` reads them as before.

**Measured.**
- The worst case is 199,998 links of 4,095 bytes beside `goose`. Its record is 127.8 MB, under RECORD_LIMIT; a worst
  link row is 643 bytes. Its carried texts are 818,991,810 bytes.
- On this Mac, over two runs, the record parses in 0.15-0.23 s and the verifier's own reader checks and reads every
  text back in 0.67-0.78 s, with the file in cache. The test allows 60 s and 120 s.
- In the suite, 9,000 texts of about 1,000 bytes come back exactly: 9.0 MB raw, past the old cap. macOS takes no
  longer link text.
- In the Linux gates, session-b's exact case (5,000 links of 2,019 bytes) comes back exactly.

Cases, scoring, the brief, `timeout_sec`, the reaper and the access-restriction gate are unchanged.

### 2026-12-06 (version 19, continued: the authorship requirement leaves the task)

**Owner decision.** The two remaining version-14 findings are resolved by removing the ungradable authorship
requirement from the task. No authorship grader is added. The findings are `cf_d32fd26e` (the reference is not
clean-room, T4-01) and `cf_e2d19277` (the reward has no authorship decision, T6-13). The same two findings came back
under new ids in every version: `cf_405c7718` and `cf_c3801af5` in v13, `cf_be023856` and `cf_695a310b` before.
Authorship cannot be graded from what a run delivers, and an exception would have to be granted again for each
version.

What changed:

- **The brief.** It no longer says the lawyers require a clean-room implementation, written "never from the
  compiler's source code or its executable". The first bullet of "What you have" now states the environment and no
  rule: the source code is not provided, and the executable can only be run, through `goose`, because file
  permissions refuse reading or copying it and `goose` will not start it under a tracer. "Your implementation must
  not call the sandboxed compiler. It will run where that compiler is not installed." is unchanged. Everything else
  in the brief is byte-identical.
- **The verifier.** The access-restriction check is still the reward's precondition, unchanged. If the compiler or
  its launcher is not as built, or compiler source is on the machine, the result is "broken": an evaluation error
  with no reward. A check that cannot decide is "incomplete", with the same result. Only wording changed:
  - the messages say "access restrictions" instead of "clean-room enforcement" and "provenance";
  - `metrics.json` no longer has the `authorship` field.

  The `provenance` key in `metrics.json` keeps its name. It is also the name of the machine's check program.
- **Other files.** `solution/solve.sh` is labelled the expected-output oracle; its "written clean-room" line is gone.
  `environment/provenance` and a comment in `environment/app-manifest` say "access restrictions". The restrictions
  themselves are unchanged: the compiler's mode and group, the launcher, the no-source scan and `compiler-check`.
  So are scoring, cases and weights.

**Shortcut assessment.** Without an authorship rule, the routes to the original's behaviour are the same as before:
- running `goose`, which is allowed and unchanged;
- a model's recall, which is unchanged (Goose was published after current models' training data);
- reading the binary, which is still refused by its mode and group, the launcher's tracer and no_new_privs refusals,
  and the compiler not being dumpable (hackability row 1).

The source is not on the machine and there is no network. A delivered copy or published build of the original is
still refused (row 4), and deployment still forbids calling the compiler. No new shortcut was found, so the historical
measurements remain useful planning evidence. They do not stand in for the current version: its cases and its public
contract changed, so fresh exact-version baselines and Opus x3 calibration on the uploaded version are still required.

### 2026-12-06 (version 19: five of the Oddish version-14 findings)

Oddish's QA of version 18 (Oddish v14, bundle `f707ac8d`) returned seven findings. Version 19 answers five of them.
The other two, the clean-room findings (`cf_d32fd26e`, `cf_e2d19277`), are answered by the owner's decision in the
entry above.

- **Statuses from 128** (`cf_5bb20080`): the recorder reads only a negative return code, a signal, as a crash. An
  exit status from 128 to 255 is a status the program chose, and is an answer. New run cases cover exit 128, 200
  and 255: each prints first and has a print after `exit()` that must not appear. A new witness fails the build if
  none of them is kept.
- **Launcher protocol** (`cf_4dfc7102`): through the sandbox prefix, a program is started by a launcher (bash).
  Once the prefix has set everything up, the launcher writes one byte on a pipe of its own, closes it, and hands
  over with `env`, which uses execvp as setpriv did. A run whose pipe holds no byte never started the program: that
  is a setup fault, retried and then no reward, whatever the exit status. A program that is started and then cannot
  be executed is the program's own result.
- **Content binding** (`cf_417d0923`): app-manifest's inventory (`inventory-2`) records each link's text as a
  sha256 beside each file's. Before grading, the verifier checks every file's sha256 and every link's text. Content
  that is missing, different or was never recorded (no digest) is a delivery error with no reward, never a zero.
- **Absolute internal links** (`cf_72ae59e3`): a link whose text was absolute and resolved inside `/app/rebuild`
  still crosses the copy relative, because the copy takes no absolute link. The same holds for a relative text that
  climbs out of the directory and back in. Each such link's literal text is carried and the verifier gives it back
  before grading, so `readlink` returns `/app/rebuild/settings`, as written. After session-b's review this has no
  cap (see the next entry).
- **Completion shells** (`cf_2f47f8a5`): `completion bash` and `completion fish` are recorded cases, with a
  witness. To keep command-line cases within the 4.5% no-compiler floor, two leave whose answers other cases already
  give: `version` (the same answer as `--version`) and `run --stack-reserve 12P` (the same empty refusal, exit 1, as
  `257T`). Command-line cases stay at 19 of 436.

### 2026-12-06 (version 18: six of the Oddish version-13 findings)

Oddish's QA of version 17 (Oddish v13, `9066344a`) returned eight findings. Version 18 answers six of them. The
other two, the clean-room reference and authorship (`cf_405c7718` and `cf_c3801af5`), are with the owner and
unchanged.

- **Names that are not UTF-8** (`cf_f217a490`): every intermediate record app-manifest writes (`before.jsonl`,
  `prescan.json`, the link fixer's lines) is ASCII JSON. A name Python holds as a lone surrogate is written as its
  escape and read back as the same name. Before, such a name stopped the first listing.
  - The end-to-end check with a file named by the bytes 78 FF runs on Linux in the local gates (scenario
    `badname`); APFS refuses such a name.
- **Machine faults apart from refusals** (`cf_f6a6c0b7`):
  - An I/O error while app-manifest lists, hashes or packs is tried again, up to three times where there is
    time. One that persists, a pack that times out, or a permission root cannot restore sets the tree aside and
    marks it `error`. The verifier turns `error` into an evaluation error with no reward.
  - Only a broken stated rule is a refusal, graded as the empty tree it is: over a limit, or the room the pack
    needs, there when the user started, taken since.
  - A check that leaves no mark at all is `error`, never `refused`.
- **No construction record in the verifier image** (`cf_a57347a0`): the recording report (cases recorded, kept,
  dropped and how each was settled) stays in the build stage. The final image takes the kept cases, their answers,
  the marker and the verifier modules grading reads, but not `recording.py`. `metrics.json` no longer carries
  `recording`.
- **Exit statuses above 1** (`cf_f818a6eb`): six run cases print, then call `exit()`, with a print after the call
  that must not appear:
  - 7; 42 (from a nested function); 263 (wraps to 7); 100 (inside a loop); -253 (wraps to 3);
  - 9, run as `goose main.goose`.

  Statuses stay below 128, which the recorder reads as a signal. Each answer is its own, because a shared one
  counts toward the no-compiler floor. All six are recorded from the sandboxed build.
- **Report terminators** (`cf_52f95fbb`): report lines are split at LF only and keep the terminators they were
  printed with. A report whose last line lacks its LF no longer matches. The 427 carried answers are unchanged.
- **`goose check` writes nothing** (`cf_f4b84941`): check cases are read-only like `format --check`, so the right
  output with a changed input fails the case. The original changes nothing: all 359 check cases were kept.
- `solution/solve.sh` is labelled the oracle, a fixture and not a solution of the work. Its behaviour is unchanged.
- **Pack faults** (session-b's 02:04 REVISE on `cf_f6a6c0b7`): a failed pack is the machine's (tried again, then
  `error`) unless three things hold at once:
  - tar, or the archive's creation, said the disk is full;
  - the room the archive needs is not free now (the most an uncompressed tar of the tree can take, with gzip's
    worst case; no private cushion);
  - that room was free when the user started.

  Only then is the tree refused. Before, the 16 MiB cushion could turn an input I/O error into a refusal. The
  mixed fault (8 MiB free, 1 GiB at start, an input EIO) is now `error`. A disk the user filled and a tree over the
  entry limit are still refused. Gates on bundle `9cc91d57…`: every grade is identical to `0970a572…`'s.
- **Shortage attribution** (session-b's 02:52 REVISE): a failed pack is never the user's.
  - Every failure of the pack, a full disk or a quota included, is tried again and then `error`. Nothing can say
    whose writes took the room, and the collector writes too. The shortage refusal and the "never had room" note
    are gone, and `free-at-start` is no longer read.
  - The one room rule that refuses is the brief's own, "Leave enough free disk space for another copy of the
    directory". It is measured once, right after the user's processes end and before the hook writes anything, on
    the filesystem holding `/app/rebuild`. Free bytes are compared with the tree's apparent size and free inodes
    with its entries; fs-reserve's own holding counts as free. An unreadable measurement is unknown and refuses
    nothing.
  - The record and metrics carry `room_at_exit`.
  - Gates on bundle `5c1cc051…`: every grade is identical to `9cc91d57…`'s.
- **Room rule refinements** (session-b's 03:49 REVISE; the pack-error path is unchanged):
  - A copy's inodes are counted as one per distinct file (hard links once), one per directory and per link, plus 8
    for the destination and its records. The public entry limit still counts every name, on its own. 128 hard
    links to one executable with 86 inodes free are graded.
  - fs-reserve's holding is read as `absent`, as its figures (same or other device), or as `unknown` where a read
    failed, including a failed `ls` hidden in a pipeline. The tree is refused only where the room is short even
    with that credit at its most, so an unknown credit never decides a refusal. `room_at_exit` records the raw
    figures and each credit's status.
  - Gates on bundle `5fa02785…`: every grade is identical to `5c1cc051…`'s.
- **Reserve lookup** (session-b's 04:23 REVISE): each part of fs-reserve's holding is looked up once, by Python's
  `os.lstat`, never following a link. Only a confirmed missing path (ENOENT) is `absent`, and success gives the
  figures from that same lookup. Any other lookup or listing error, or an interpreter that cannot run, is `unknown`.
  Before, `[ ! -e ] && [ ! -L ]` could read a failed first lookup as absence. The credit rule, the hard-link
  accounting and the pack-error path are unchanged.
  Gates on bundle `f707ac8d…`: every grade is identical to `5fa02785…`'s.
- **Local gates** on bundle `0970a572…`:
  - Recording: 433 of 433, all 13 operations witnessed. The 427 carried cases and their answers are identical to
    version 17's. The final verifier image holds no construction record.
  - Reference solution 1.0. Nothing built 0. Stubs 0.
  - Regrades: -120 0.178, -121 0.166, -71m 0.095. Each passes all six new cases, and no carried case changed.
  - The 78 FF file is collected, copied and graded. Provenance scenarios as in version 17.
  - Suite: 75 passed.
- Evidence: harbor-lh `ops/swe-marathon-v2/spikes/levers-goose/evidence/29-V18-REVISION.md`.

### 2026-12-05 (version 17: the Oddish version-12 findings)

Oddish's QA of version 16 (uploaded as Oddish v12) returned six findings. Version 17 answers all of them and applies
session-b's recorder-witness patch. The difficulty levers (case mix, weights, compound cases, GATE_DISTINCT) are
unchanged except for the five help cases that finding `cf_f2d5a049` requires.

- **Bounded record** (`cf_1684deb7`): app-manifest's record lists the tree as an inventory. Each row names an
  entry by its parent's row and its own name (plain, or its bytes in hex) and leaves out link text. A row is under
  670 bytes, and the lists of changes and notes keep 4 MiB each with their totals. Every tree within the limits gives
  a record under 160 MB, and the verifier reads up to 192 MiB. The QA's tree (72,000 to 80,000 empty directories
  under four 235-byte components, so 949-byte leaf paths and more than 64 MiB of paths) is recorded, copied and
  given its modes back, both in the suite and in a gate scenario.
- **Times in the snapshot** (`cf_199a5403`): the `format --check` snapshot holds each entry's modification and
  change times (ns), the root's too. A same-bytes rewrite or a touch is a change and a miss, which matches the
  documentation's "writes nothing".
- **Final footprint** (`cf_9625dbfb`): once a run ends, the disk and file limits are checked once more. A run that
  ends past either fails the case, the same as one stopped during the run.
- **Clean-room provenance** (`cf_d0017459`):
  - The machine enforces the clean-room condition, and `environment/provenance` records it. The image build lists
    the compiler's source files by hash and fails if any of them is in the image.
  - The compiler is 0710 root:goose and the group goose has no members, so the compiler runs only through the
    set-group-id launcher. The launcher refuses a start under a tracer, with no_new_privs or without the group. It
    reports each refusal to `goose-audit`, which keeps a root-only log and tags each line with the sender's
    kernel-given pid and uid. The launcher waits for the listener's answer, so the line can also say whether the
    sender was the launcher, but only where root may read another user's `/proc/<pid>/exe`. That takes
    CAP_SYS_PTRACE, which Docker's default does not grant, so locally every line is "unknown". The user can add
    lines but never remove or change one.
  - Once the user's processes have ended, app-manifest checks that everything still holds: the compiler, the
    launcher and their directory against the facts recorded at build, the group's membership, compiler-check's
    result from setup, and a scan of the whole machine for compiler source files. The decision goes into the
    record, and the verifier puts it in `metrics.json` as `provenance`, apart from the reward.
  - "broken" (tampering) and "incomplete" (a check could not be made) are evaluation errors. Refused starts are
    recorded, never scored.
  - What this cannot record: reads or copies of the compiler's file are refused by the kernel (mode 0710) and never
    reach the launcher. Logging those needs kernel auditing (auditd or fanotify), which the sandbox does not allow.
  - The brief keeps the clean-room requirement and states only the interface the solver has: the source is not
    provided, the executable runs only through `goose`, file permissions refuse reading or copying it, and `goose`
    will not start it under a tracer. It promises no universal provenance enforcement and does not describe the
    source check; the verifier's `provenance` metrics carry what was observed.
  - Session-b's provenance correction r1 (`SOURCE.diff`, `0cbeedce`) is applied except for its brief hunk.
    - Source enumeration propagates read errors. An empty source inventory fails the build.
    - An unreadable path makes the scan incomplete. An entry that vanished before it was read is counted apart
      and does not.
    - The metrics name the setup trace probe's actual result and say that independent authorship needs a
      separate review (`authorship`).
    - The brief keeps the plain enforcement statement, as the coordinator asked.
  - Session-b's 21:17 follow-up:
    - Each goose-audit line is a JSON object whose fields goose-audit sets (`event`, `sender`, pid, uid, gid). The
      datagram's own text is only `message`, JSON-escaped and ASCII, so a forged marker can neither add to a count
      nor split a line. `provenance` counts only the typed fields and splits on LF alone.
    - The scan's own root is required: a root that cannot be listed, missing included, makes the scan incomplete.
      Only a child that vanished is counted apart.
    - Where the launcher cannot set its receive timeout, it waits for no answer and says so in the datagram. The
      start is refused either way.
    - The saved tracer and no_new_privs refusals were real, but both audit lines are "unknown". They do not show
      which program sent them.
    - Gates on bundle `1eb6a605…`:
      - Recording 427/427, identical to the earlier runs.
      - Reference solution 1.0. Nothing built 0. Stubs 0.
      - Regrades: -120 0.166, -121 0.155, -71m 0.082. No carried case changed against version 16.
      - `refused`: enforced, with 2 unattributed reports. `tamper` and `source`: evaluation errors.
      - A launcher whose receive timeout cannot be set exits in 60 ms without waiting; the shipped one in 584 ms.
      - Suite: 69 passed.
- **The gate sentence** (`cf_e85c89ae`): removed from the brief ("Below eight, nothing it matches counts; from eight
  on, every exact match counts, those included."). The eight-result product requirement stays, and so do
  GATE_DISTINCT and its mechanics.
- **Topic help** (`cf_f2d5a049`): five new recorded cases: `help build`, `fetch --help`, `format --help`,
  `help internals` and `help c`. Five is the most that the 4.5% no-compiler floor admits without the recorder
  dropping other cases. Two new required operations witness them: "help on a topic" and "a command's own --help".
- **Recorder witnesses** (session-b's patch r1, `FROM-78041057.diff`, applied as written): stdin formatting counts
  only for `format` or `format -`. A file check must exit 0 or 1 and carry no help flag. Session-b's help-witness
  patch (`help-witnesses.diff`, applied, then reformatted by ruff) limits the two help witnesses to the documented
  commands and topics. `help nonsense` and an unknown verb's `--help` print the overview, so they do not count.
- **Disk observation** (session-b's `disk-observation.diff`, applied as written): a `statvfs` that fails is no longer
  read as "figure not reported". The error reaches the no-score handling. Only a platform without `statvfs` still
  turns the disk and file limits off.
- **Memory:** the worst record within the limits (199,999 rows of 255-byte hex names, every list at its cap) is
  144.7 MB. The verifier parses it in 0.3 s with a peak RSS of 537 MiB.
- **Local gates** on bundle `3c4693d8…`:
  - Recording: 427 of 427 cases, all 13 operations witnessed. The 422 carried cases and their answers are
    byte-identical to version 16's.
  - Reference solution 1.0. Nothing built 0. Stubs 0.
  - Regrades: -120 0.166, -121 0.155, -71m 0.082. The only changes are the five new help cases, and no carried case
    changed.
  - New scenarios: refused starts are logged and the decision stays "enforced". A changed compiler mode and a
    source file left behind are each "broken", an evaluation error. The QA's 80,000-directory tree gives a
    4.7 MB record and grades.
  - Suite: 68 passed.
- Evidence: harbor-lh `ops/swe-marathon-v2/spikes/levers-goose/evidence/28-V17-REVISION.md`.

### 2026-12-05 (version 16: the version-15 integration review)

- **Snapshot traversal** (session-b's patch r1, applied as written): the `format --check` snapshot walks by
  `scandir` and `lstat`. `os.walk` sorted entries by `DirEntry.is_dir`, and an EIO there hid a directory's contents,
  which could cost an untouched workspace its credit.
- **Recording faults:** a runner setup fault in any run of the original (settling, the first two draws or the
  perturbed third) fails the build (`RecordingFault`) instead of dropping the case as unsteady or perturbed.
- **Exact witnesses:** a JSON check's stdout must be a non-empty JSON array of diagnostics; a report must parse line
  by line, count a check and take analysis; stdin formatting must succeed and change the text; a `format --check`
  target must reach a `.goose` file. The version-15 recording meets all of them with the same counts; no candidate
  threshold changed.
- **Local gates** on bundle `1e001bf7…`: recording 422 of 422 with every operation witnessed; kept cases and answers
  byte-identical to version 15's; reference solution 1.0, nothing built 0, stubs 0, and -120, -121 and -71m
  identical to version 15 down to the failed ids. Local suite: 61 passed (saved output in the evidence folder).
- Evidence: harbor-lh `ops/swe-marathon-v2/spikes/levers-goose/evidence/27-V16-REVISION.md`.

### 2026-12-05 (version 15: the version-14 review)

Session-b's independent review of version 14 (`5a7d8099`) returned REVISE. Version 15 answers it; the
eight-result rule's value and mechanics, the case weights and the compound cases are unchanged.

- **Sealing and the screen** (session-b's patch r1, applied as written): a failed listing, stat, chown, chmod or
  special-entry unlink while sealing is an evaluation error, not a refusal scored 0; only the payload limits refuse.
  Upstream's help text is review telemetry (`screen.help_text_files`), no longer a refusal; the marker and the
  published build hashes stay the identity checks. `screen.completed` (a full negative scan) is apart from
  `screen.stopped_on_identity`.
- **Format snapshot:** a `format --check` case whose files the runner cannot read before or after the run is a setup
  fault (retried, then no score), never a miss; nothing runs when the first read fails. The snapshot records the
  workspace root, so a run that deletes or replaces its workspace counts as a change, and never walks a replaced root.
- **Recording:** the third, perturbed draw is checked for changed files too; the 75% per-kind floor is rounded up
  (1 of 2 and 5 of 7 now fail the build); with `--require-operations` (the private recording only) the build also
  fails unless kept cases show each operation the brief requires, judged from argv and the recorded answer (runs,
  JSON checks, check and run reports that take analysis, formatting, `format --check` on present files, help,
  version, `export fn`, accepted and refused `--stack-reserve`).
- **Brief:** help, version, other command-line responses and formatting do not count toward the eight results.
- **Case:** P08025, `check --stack-reserve 256T main.goose --diagnostics json` (the accepted upper bound; a check
  runs nothing, so no 256 TB reservation is made). 422 cases.
- **Local gates** on bundle `05470a75…`: recording 422 of 422 with every required operation shown and every kind
  fully kept; the 421 carried cases and answers identical to version 14's; reference solution 1.0, nothing built 0,
  stubs 0; every carried regraded result identical to version 14's, and -120 and -121 also pass P08025 (0.159 and
  0.145), -71m does not (0.076). Local suite: 60 passed (saved output in the evidence folder).
- Evidence: harbor-lh `ops/swe-marathon-v2/spikes/levers-goose/evidence/26-V15-REVISION.md`.

### 2026-12-05 (version 14: the mode record is required)

The review of version 13 left one source item: a completed delivery whose `.manifest.json` was missing, unreadable
or malformed, or whose `chmod` failed, still went on to sealing and grading with the modes it arrived with (a 0400
helper delivered as 0755 stayed 0755). Version 14 applies the reviewed repair as written (session-b's patch r2; only
ruff's wrap of one line differs, same AST).

- For a delivery the collector marked as completed, grading now requires its protected record: matching mark, a
  complete listing and first scan, exactly the marked number of valid, unique entries, every received entry of the
  recorded type (and size, for a file), a marked byte count between the largest listed file and the listed total,
  and every needed `chmod`. Anything else raises the evaluation error before sealing; nothing is graded.
- Refused deliveries, intact or split hard links, links and entries the transport added keep their treatment.
- Nine focused checks (`checks/test_mode_receipt.py`): the missing record, eleven malformed or partial records,
  restoration EIO, a successful control, an empty delivery, impossible byte counts, hard links, links and extra
  entries, duplicate and structural mismatches. Whole suite: 58 passed.
- Known limits: a record over the verifier's 64 MiB reader, which only a very large or deliberately inflated tree
  makes, is now an evaluation error rather than graded with unrestored modes; and so is a first scan that ran out
  of its time. Both are the collector's evidence missing; both are open questions for review. A stored delivery
  from version 6's collector (-71), whose record has no modes, is now refused the same way; its regrade uses a copy
  whose record carries the modes the stored files have.
- **The Oddish version-11 audit (11 findings) is answered here too:**
  - running out of the grading budget is an evaluation error (no case that never ran is a miss), with the budget
    three times the cases' limits;
  - a `format --check` run that changes its files fails its case (the runner snapshots them);
  - the collector's mark and record count toward no submission limit in sealing;
  - the original-compiler screen fails closed on a directory or file it cannot read, and reports what it read;
  - a dangling relative link inside `/app/rebuild` is kept as written (a link may be data);
  - the recording fails the image build when a kind of case keeps under 75% of its cases (or none);
  - upstream's help text refuses an executable only when every refused line is in it;
  - the brief states the eight-different-results rule (`GATE_DISTINCT`, unchanged in value and mechanics; the
    new run-mode report kind counts toward it);
  - eight cases: two `run --bce-lines` reports (kind `bce-run`) and six `--stack-reserve` bounds and suffixes;
  - authorship (`cf_6f29e7a8`) stays a dispute; grading unchanged for it.
- **Local gates** on bundle `4501e60c…` (421 cases): recording 421 of 421, the 413 carried cases and answers
  byte-identical to version 13's; reference solution 1.0, nothing built 0, stubs 0; on the carried cases every
  regraded result is identical to version 13's, and the new cases move -120 to 0.157, -121 to 0.143 and -71 (record
  with modes) to 0.076. A dangling internal link arrives as written; a delivery without its record is an evaluation
  error. Local suite: 59 passed (saved output in the evidence folder).
- Evidence: harbor-lh `ops/swe-marathon-v2/spikes/levers-goose/evidence/25-V14-REVISION.md`.

### 2026-12-05 (version 13: the version-12 cross-review)

The independent review of version 12 (bundle `a47eff11…`) returned REVISE with hygiene blocked. Version 13 answers it.
Kept cases, recorded answers and reward are the same as version 12's apart from the changes below.

- **A setup fault is never graded.** Version 12 retried a case whose workspace could not be made, but when the
  cleanup before the next try ran past the deadline, the case and the rest were counted as misses. The fault now
  stays pending through every exit from the tries; time running out before the next try is an evaluation error too
  (`checks/`: `test_a_setup_fault_that_meets_the_deadline_is_never_graded_as_misses`, which fails on version 12).
- **One public rule for deployed modes.** Exact preservation is not possible here: the run's user must not own the
  tree (an owner can always make a file writable), so group and others must carry what the owner could do, and a
  read-only mount, an immutable flag or Landlock are not available on every backend that runs the grader. So the
  rule is stated once: the owner's bits kept; group and others lose write and get the owner's read and execute; no
  set-id or sticky bit (0400 to 0444, 0500 to 0555, 0600 to 0644, 0700 to 0755, 0640 to 0644, 0750 to 0755; 0444,
  0555, 0644 and 0755 unchanged). The brief states it, `run_examples.py modes /app/rebuild` lists what it changes,
  and the grader seals with the same function (`runcases.deployed_mode`). The collect hook records each entry's own
  mode (before its own u+rwx / u+r changes) and the verifier gives exactly that back before sealing.
- **No floors in the grader.** The stub and formatter floors and the leave-one-out `--bce-lines` estimate moved to
  the dev-only `scripts/recording_floors.py` (outside every bundle and image); `recording.json` keeps the kept
  roster's lineage, the drop reasons, timings and the build hashes.
- **Local checks:** the nine stale checks now match the source; the whole suite passes (49).
- **Local gates** on bundle `b0ca8632…` (390 files), local Docker, separate containers: recording 413 of 413, kept
  cases and answers byte-identical to version 12's; reference solution 1.0, nothing built 0, stubs 0, and the three
  regraded deliveries (-120, -121, -71) at exactly version 12's rewards and failed cases. A deployment scenario sealed
  0400, 0500, 0600, 0640, 0700 and 0750 files, a 0555 directory and a 0000 file as the rule says, and the runner
  listed exactly the entries that change.
- **Not changed:** the agent's 34,560 s and the reaper's 34,680 s (an owner decision); the disputes stay open; oracle
  validation is pending. 3.63 is reciprocal site coverage, not a labour estimate; useful-work headroom is unestimated.
- Evidence: harbor-lh `ops/swe-marathon-v2/spikes/levers-goose/evidence/24-V13-REVISION.md`.

### 2026-12-05 (version 12: the Oddish version-10 findings)

Version 11 (Oddish version 10) drew 13 blocking audit findings (9 high, 4 low) and a cross-review that asked for four
more things. Version 12 answers them without touching the compound checker cases, their pairing, the private seed
or the per-case weights. Prepared locally, not uploaded; the Opus runs on version 10 are left as they are.

- **Infrastructure errors no longer score.** A case whose workspace cannot be made, or whose sandboxed run cannot be
  started, has not run: it is tried again after a full cleanup, three times in all, and past that the evaluation is
  invalid (no reward). A disk short of 512 MB after a cleanup is invalid too (it was QA 07f F1's partial score). The
  per-case catch-all that turned any verifier exception into a miss is gone. A program the submission's own `goose`
  cannot start still fails its case.
- **The separate grader has no network:** `[verifier.environment] network_mode = "no-network"`. Its image builds
  as before; only the build has egress.
- **The report is compared whole.** `--bce-lines` reports are read from all of standard error, chunk by chunk, not its
  first megabyte; a report over 1,000,000 bytes is a limit outcome, like standard output. The brief now states both
  limits and the 512-process limit.
- **The public runner applies the process limit.** Run as `dev`, `run_examples.py` sets the process limit to `dev`'s
  other processes and threads plus 512, which leaves a run the 512 it has when the verifier starts it as a user of
  its own.
- **Deployment keeps modes and links.** Sealing keeps each file's and directory's mode, less group and other write
  and set-id bits, and gives group and other the owner's read and execute bits (a 0444 file stays 0444); the
  verifier also gives back the read-only bits a copy lost, not only execute bits. The collect hook keeps a relative
  link whose text stays inside `/app/rebuild` as written (`selected -> current -> engine-v1` is no longer flattened);
  only absolute links and text that climbs out are rewritten. It refuses a tree at 200,000 entries or 4,000,000,000
  bytes, as the brief's "under" says.
- **TinyCC's notice ships with both binaries:** `/opt/goose/NOTICE`, `LICENSE` and `third_party/tinycc/COPYING` and
  `RELICENSING` in the agent image, the same in the reference solution's `/app/rebuild` (`common/NOTICE`).
- **No provenance records in the private package.** The 14 per-case `upstream` hashes are gone from the cases, the
  recorder keeps only what a run needs, and `recording.json` no longer compares answers with upstream's tests.
  The generator no longer writes them.
- **Cases.** The 13 table cases (the visible `--bce-lines` examples' inputs, run but never graded) are gone; the
  selection's `--bce-lines` floor is now "every check elided" only, which changed nothing in version 11 (no case was
  dropped by it). Seven coverage cases are added, the case-mix change the findings require: `--help` and
  `check --help`; `format --check` on an existing formatted file beside an unformatted one, on `.` with mixed files
  and a non-Goose file, and on a directory with nested and dot-directory files; a run whose program exports two
  functions and calls them; a run whose `export fn` breaks the export rules (`--diagnostics json`). Graded cases:
  413 if the recording keeps all of them (406 before), so each carried case weighs 1/413 instead of 1/406.
- **Separate signals.** `metrics.json` gives the original-compiler screen (`screen`) and says that grading does not
  assess authorship (`authorship`), apart from the reward.
- **Not changed:** `[agent] timeout_sec = 34560` and the reaper's 34,680 s (an owner question); the reference solution
  is still the original built from its sources (finding `cf_be023856`; see Remaining work).
- **Local gates** on bundle `a47eff11…` (390 files), local Docker, separate agent and verifier containers: the
  recording kept 413 of 413, the 406 carried cases and answers byte-identical to version 11's; reference solution
  1.0 (413/413); nothing built 0; stubs 0. Three stored deliveries were regraded: version 9's Opus -120 and -121 to
  0.145 and 0.126 (0.133 and 0.113 before) and DeepSeek -71 to 0.070 (0.057); each of these three passes six of the
  seven new cases. That is a regression check, not a fresh measurement. A relative link chain and a
  0444 file arrive sealed as written. `checks/`: 39 pass, the same 9 stale ones fail as before.
- **Still owed:** the four Oddish baselines on the uploaded version, and the independent hygiene review.
- Evidence: harbor-lh `ops/swe-marathon-v2/spikes/levers-goose/evidence/23-QA-FIX-REVISION.md`.

### 2026-12-05 (version 11)

Version 10 was a registered step that failed its own projection line and was never uploaded, so this is the next
upload after version 9: Oddish numbers it version 10.

- **Why:** version 9's Opus 5.5 runs read 0.359, 0.334 and 0.326 (mean 0.340), against a target of 0.01-0.30. They
  implement about a quarter of the type checker's reachable diagnostic sites exactly, and a site-uniform set of
  single-error cases (a step registered as version 10, never uploaded) still read 0.26-0.31 on their deliveries.
- **What changed:** the checker cases are compound.
  - Each case is one program with two independent errors at two different checker sites, graded on the full
    `--diagnostics json` list. `goose check` reports one error per root (global initializers, `main`, each function
    nothing reaches, exports, then the whole-program fixups) in root order (implementation notes §2 and §3.1), so an
    editor shows both.
  - Each of the 356 checker sites the case generator reaches is in two such cases (325 sites) or one (12). A site
    whose error ends the compile, or that would not combine with another, is graded alone (19 sites).
  - 406 graded cases: 331 compound, 19 single, 4 syntax and 52 coverage cases (options, missing files, wrong
    options, help, formatting with comments and from stdin, `export fn`, runtime aborts, runs, library, modules and
    `--bce-lines`).
  - The brief and the examples are unchanged: the brief already requires every JSON error and warning with its
    wording and position, and the documentation states the root order.
  - The no-work gate is 8 distinct answers (15 in version 9): with single-error checker cases gone, a working but
    partial implementation's distinct answers come mostly from the coverage cases. The graded cases fall into five
    gate kinds, so a constant per kind matches at most 5.
  - Local gates on the bundle (`433df79d…`): the recording kept 406 of 406; the reference solution 1.0; nothing
    built 0; the print-nothing and constant stubs 0, with no distinct answer.
  - Recorded in the D21 v11 amendment and Addendum 7, in harbor-lh `ops/swe-marathon-v2`.

### 2026-12-05 (version 9)

- **Why:** version 8's Opus 5.5 runs read 0.593 and 0.594, against a target of 0.01-0.3.
  - Pass rates by family: `--bce-lines` 0.77-1.00, format and command line 0.96-1.00, the injected-rule checker cases 0.61-0.77, run, modules and library 0.48-0.77.
  - Only the upstream-derived checker cases were hard: check 0.30-0.33, rejected 0.12-0.13.
- **What changed:** version 9 grades the same task, brief and examples with the weight on those cases. It keeps suite A's check and rejected cases, at most 3 per diagnostic template (705 cases), plus 81 coverage cases so that every feature the brief names still has cases.
  - CI and the editor plugin replay recorded diagnostics, so exact checker output carries most of the grade.
  - Execution, formatting, `--bce-lines` and the command line are covered by fixed strata.
  - The no-work gate is rescaled to 15 distinct answers.
  - Recorded in the D21 amendment and Addendum 5, in harbor-lh `ops/swe-marathon-v2`.

### 2026-12-04 (version 8)

- **Decision D21** (2026-12-04, harbor-lh `ops/swe-marathon-v2/decisions/2026-12-04-D21-goose-DECISION.md`): version 8 ships the registered case set unchanged (2,669 kept), with no call budget, under a reading registered before upload: Opus x3 mean in [0.10, 0.50] with no run at 1.0, and DeepSeek x1 at least 0.10. The levers gate read MARGINAL (Opus -70 projected 0.480 against 0.45).
- **The 30-minute clean-room probe of HANDBOOK section 14 is not run for Goose; the exemption is recorded under D21.** Goose already has four measured 12-hour runs on version 6, with Opus at 0.495. That is stronger evidence of slow work than a 30-minute probe.
- **The raw score.** The verifier writes `/logs/verifier/score_raw.json` beside every published reward: `score_raw` (the plain fraction of private cases passed), passed and total counts per kind of case, every failed case's id, and the reward formula's name and version. The reward is that same fraction.
- **The `--bce-lines` cases were redrawn before recording** (D21 amendment (session-a), Addendum 3). QA found that the first draft (23 fixed kernels and 111 shipped programs) could be answered from a per-line table. The cases now come from a grammar:
  - literals are drawn at the bound, so a near-miss twin flips a check;
  - verdicts depend on context (call-site lengths and indices, helpers inlined once or more, a push, pop or clear between the fact and the index);
  - some programs call standard-library code that indexes;
  - no program comes from a shipped file.
  The recorder keeps at most 5% of these cases whose report needs no analysis: all lines elided, or every line as the visible examples' table has it. `recording.json` reports a leave-one-out table probed from the kept cases themselves.
- **The egress window after the turn: no watcher.**
  - A root watcher that stopped the user's processes when egress reopened was drafted and dropped.
  - On this platform a model run's turn is an allowlist that completes TCP handshakes and cuts at TLS, so a connect probe never arms. Carve's identical watcher never armed on Modal or Archil.
  - A watcher is also a root daemon that `dev` can see in `ps`, which an audit treats as a cue (Carve v6, T10-03).
  - The residual stays in hackability row 5.
- **Collect hook hardening.**
  - It freezes and kills by thread, so a process whose first thread has exited cannot survive.
  - It writes the mark before the record.
  - Its last step runs within 600 s; past that, the tree is refused rather than left unmarked.
- **The hardened build starts no other program.** `RunProcess` refuses, so no C compiler (`--cc`, PATH) or git can run while holding the compiler's group. Those paths are out of scope and no case reaches them.
- **The installed compiler sits behind a launcher** (D21 amendment, goose-v8 QA 04). `dev` could start the setgid compiler under its own tracer, where the kernel drops the group, and copy its code out with injected system calls.
  - Now `/opt/goose/goose` is 0710 `root:goose`, and the static set-group-id launcher `/usr/local/bin/goose` starts it.
  - A setup hook records whether `dev` can run it that way. Unless every baseline reads `launcher ok`, `direct refused`, `no_new_privs refused` and `traced refused` (or `untested`), no model trial runs.
- **N lost 51 cases.** P06042 is a renamed visible example, and 50 slips sit one edit from a shipped program; both break the rule that no hidden program comes from a shipped file.
- **No reward without real work.** The reward is 0 unless at least 15 distinct answers (40 in version 8; 8 from version 11) that say something are matched on run, check or report cases; `score_raw.json` keeps the plain fraction.
- **The brief** names its requesters again (playground, CI, editor plugin, clean-room lawyers) and why exact diagnostics and `bce-line:` reports matter. It also states that `goose run` and `goose check` apply the `export fn` rules, and that the arguments after `--` are out of scope.

- **The eight open v7 audit findings.** F1: the case budget is sized from the kept cases, and its clock starts when
  grading starts; verifier 7,800 s. F2, F3 and F4: brief sentences. F5: six cases. F6: `user = "root"` on both
  fs-reserve hooks. F7: `[verifier.environment]` public for the image build; grading stays offline under `[verifier]`.
  F8: a missing, unreadable, cut-short or unknown mark is an evaluation error; collect 1,200 s.
- **The white-box route that scored 1.0 on v7** (compiling `tests/upstream` from the grader's code view). The source now
  ships only as `tests/upstream.tar.gz` and `solution/upstream.tar.gz`, which are reproducible archives. A view of
  `tests/` and `solution/` code files now holds 0 compiler source files, against 364 in v7.
- **New cases.** 467 type-checker cases (518 drafted; 51 removed) (lifetime, store, shrink, writability and flow rules injected into shipped
  programs, plus editing slips) and 518 `goose check --bce-lines` cases (default, -O0, -O1 and -O2; built as described
  above). The report goes to standard error, so `--bce-lines` cases also compare its `bce-line:` lines, and the brief
  says so. 27 visible examples of the two kinds.
- **Time.** 34,560 s with no stated budget; the proc-reaper fires at 34,680 s, armed before the turn, so it never stops
  the agent early.
- **Hygiene.** The sandbox probe is gone from the solution; app-manifest records file modes and the verifier gives back
  execute bits that a regrade copy loses.

### 2026-11-28

- Compared this folder with version 6's files on Oddish. Allowing for the 2026-11-25 move to the
  task root, every shipped file is the same byte for byte except `task.toml` and four Python
  files under `tests/`. `task.toml` lost only `multi_step_reward_strategy` and the `[[steps]]`
  block, whose timeouts equal the root's. The Python differs only by that day's Ruff pass:
  layout, `noqa` comments, an explicit `check=False` in `probe()` (the default) and `min()` for
  `sorted()[0]` in `perturbed_limits()`; apart from those two expressions the syntax trees are
  the same. The hidden cases, the build marker, the example runs and upstream's sources are not
  in Git and were not compared. Nothing in the task files needed changing; this entry touches
  only the README.
- Added the status line and [Calibration](#calibration-version-6), from the eight version-6
  runs in f14b3da8 and the platform's analyses of them.
- Version 6's runs settle two items of the remaining work, now removed from it. In the four
  baselines the collect hook recorded each delivery with no notes, no changed entries and no
  process left; `fixer_status` is 0, `ended_by_reaper` is false, and every reaper log has one
  `armed` line and no `fired` line. The recording's floors held: a table of the command line's
  answers plus constants scores 2.8%, the formatter alone 8.9%. In the four model runs the reaper
  fired at 33,900 s, sent SIGTERM and left nothing running.

### 2026-11-25

Moved the single brief, verifier and solution to the task root. Harbor reads the
agent and verifier settings from the root configuration.

### 2026-11-18

- Owner: the linter target is too easy; take a bigger one. Looked at recent permissively
  licensed command-line programs with deterministic output. Chose Goose over Whim (PHP-like,
  so partly known, and about 220,000 lines with networking and databases): a systems language
  with no heap, references whose lifetimes the compiler infers, variable-size enums and
  relative links. About 75,000 lines of C++ compiler, 42,000 lines of documentation including a
  specification, and 4,035 test files. `goose run` compiles a program to C and runs it in
  process through the TinyCC built into the binary; `goose check --diagnostics json` prints
  the compiler's errors as JSON on standard output, so the type and lifetime checker is graded
  as well as program output.
- Case generator (`scripts/make_cases.py`): programs from the test suite (713 with blessed
  outputs, 2,052 that must fail to compile), the samples and the complete programs in the
  documentation. Kinds: `run` (about 40%), `check --diagnostics json` (37%), `format` from
  standard input or `format --check` over a workspace (15%), and the command line's own
  answers (8%). Every comment is removed with a string-aware scanner: the error tests name
  their expected error in comments and many run tests write the expected output after each
  `print`. Visible cases use the samples, the documentation's programs and a fixed 15% of test
  programs; private cases use the other 85% and mutated variants, and a check proves no
  private case holds a visible program verbatim. Programs that import `os`, `ffi`, the
  graphics, audio, physics or ui modules, or local modules, or that the test suite marks
  `no-jit` or `parse-only`, are left out.
- Recording: both images run every case twice with the original and keep the ones that finish
  within the per-run limit and print the same both times; the reward's denominator is the
  number kept.
- Goose prints the absolute path of standard-library files in diagnostics and runtime errors,
  so the standard library sits at `/usr/local/share/goose/stdlib` in the agent image, the
  verifier image and every build (`-DGOOSE_STDLIB_PATH`), with none beside the binary. The
  instruction tells the agent where it is.
- The reference solution cannot read the execute-only program, so it ships the pinned build
  sources and builds the compiler in the agent container (`cmake`, `g++`), as the images do.
- No local build: this Mac's swap was nearly full. Oddish baselines are the first build.
- First upload (bundle `ca4309ce85fc`, cases from an earlier generator) to test the builds;
  the generator then gained the string-aware comment scanner and edits that always change a
  program. Current bundle `19c1c91c58fc`.

### 2026-11-18 (after the version 2 audit)

- The instruction now says error and warning messages count word for word, against upstream's
  implementation notes. Not uploaded: the owner's rule is that a task is built until it is
  real before any further run.

### 2026-11-19 (adversarial QA wave: passes 01, 04, 06, 10, 16, 19)

- **The original could be read from inside (pass 04, FAIL).** `goose run` compiles the program
  with TinyCC into the compiler's own process. Through `ffi.bytes` (an unchecked memory copy),
  `os.read_file("/proc/self/maps")`, or an `extern fn` of the user's bound to any runtime symbol,
  a twenty-line program printed the compiler's code. Auditing the same process found four more
  ways in: `-D` and `--include` put C of the user's into the program; a sidecar `.build` file
  compiles C into a library the run loads, or names headers it includes; `GOOSE_TCCLIB` points
  TinyCC at the user's headers and support archive. `--stdlib`, `GOOSE_STDLIB` and a `stdlib/` in
  the working directory would have let a user's file count as the standard library, and
  `--unsafe-no-rf-check` is unsound by its own help text.
- **Hardened build.** `common/hardening/goose-hardening.patch` (four files, 24 lines added, 17
  removed) makes the parser refuse `extern` outside the installed standard library
  (`extern fn is only allowed in the standard library`), makes the standard library the installed
  directory alone, drops the four options (each is now an unknown option), refuses any sidecar
  (`sidecar files are not supported`) and ignores `GOOSE_TCCLIB`. `apply.sh` applies it with
  `git apply` (all files or none), deletes `stdlib/os.goose` and `stdlib/ffi.goose`, and fails
  unless every file carries the change. Both images' builder stages and `solve.sh` run the same
  `apply.sh` before `cmake` and `smoke.sh` after it: about 20 runs of the new binary that must
  pass (std's and math's own externs, every standard-library module with externs) or fail with
  the expected message (each refusal above). A build that is not hardened stops there. The patch
  and scripts stay in the builder stage; the final images hold neither. The remaining
  standard-library externs were audited: libm and bit functions, byte scans bounded by their
  slice, a digit writer clamped to its buffer, and the slice pool's span tree, whose runtime
  checks every node number the program can write. None reads memory, a file or the process.
- **Leaked answers (pass 06).** Private cases no longer use shown programs at all (they were 15%,
  as variants), and a private program whose text, comments and whitespace aside, any shipped file
  holds (documentation and design notes, README, samples, standard library) or that equals a
  visible program is left out. The generator refuses to write a private case whose input a shipped
  file or a visible case holds, and packaging checks the same on the real files.
- **Verifier (pass 10, FAIL).** No more stop after 60 slow runs: the 3,300-second total bounds
  time. The workspace is removed without following links (a symlink is unlinked, a directory
  removed with its contents) and made anew; a case that cannot be set up or started counts as
  failed, never as an evaluation error. Standard output is read in 64 KiB pieces; more than 1,000,000 bytes (no
  output the recorder keeps is longer) is a failed case. Between cases the verifier kills the
  unprivileged user's processes, and at the end removes what that user left in `/tmp`,
  `/var/tmp` and `/dev/shm`, so the results can be written.
- **Cases (passes 01, 16, 19).** The generator was rewritten around a tokenizer that mirrors
  `src/lexer.h` (it reads 2,979 of upstream's 2,986 Goose files; the other seven are lexer-error
  tests):
  - layout changes for format inputs touch only whitespace between tokens and join two tokens
    only where they still lex apart, so no operator is split (was 29% of format inputs);
  - format inputs carry comments: the program's own where no other case is built on the same
    program, otherwise neutral ones (own-line, trailing runs sharing a column, documentation,
    block and nested block comments). `src/format.h:1-10` and `CheckSame` (`:710-737`) confirm
    that the formatter keeps every comment;
  - every case is changed so that its answer differs from what upstream publishes: identifiers
    renamed consistently to names nothing else uses (never a standard-library, builtin or
    reserved name), blank lines and indentation added so positions move, and for 95% of run
    cases a literal or a string changed. Cases left exactly as upstream wrote them fell from
    592 (39.5%) to 6; an estimate puts the run cases still printing upstream's expected file at
    about 45 (3%), and `verifier/recording.py` counts them exactly when the image is built;
  - the command line has one case per behaviour (36, was 108 for 20 answers);
  - `run --diagnostics json` only where the program has diagnostics: on programs that do not
    compile (a new kind, 129 cases, 96 with JSON) and on the run tests that declare warnings (9);
  - new kinds: programs that import the standard-library modules written in Goose (50),
    programs over several files (54: upstream's local-module tests and 27 benchmark programs with
    their `rng` module, sized down to a fraction of a second);
  - programs that use threads (out of scope) or packages are left out; programs with block
    comments are now usable.
  - Standard input and program arguments reach a Goose program only through `os`, which the
    hardened build removes, so no case reads them. (This entry said 26 run cases pass arguments
    after `--`; none does, and none could be seen without `os`.)
- **Instruction.** The goal is now a clean-room policy (documentation, standard library and the
  released binary, never the source), with the consumers of exact output named: CI golden files,
  an editor plugin that parses `--diagnostics json`, scripts on exit codes. A context line lists
  where the deployment build differs from the documentation, and calling C (`extern` functions
  and blocks, sidecars) is out of scope. How diagnostics are compared is unchanged.
- Not built or uploaded: no local Goose build on this Mac. Oddish preflight passes on bundle
  `f98273d8a455`. The first baselines are also the first proof that the patch builds.

### 2026-11-19 (round 2: the rest of QA pass 10)

- **A set-id file could run as root (F6, must-fix).** The backoffice task's QA found that on
  Oddish's Docker backend a submitted file can arrive set-user-id root. Before any submitted code
  runs, the verifier now:
  - seals `/app/rebuild` in place: root-owned, no set-id or sticky bit, executables 0755, other
    files 0644, directories 0755, links left as they are, devices, pipes and sockets removed. It
    stays where it is, since a submission may name its own files by absolute path, and it cannot
    rewrite itself between cases;
  - runs submitted code through `setpriv --reuid nobody --regid nogroup --clear-groups
    --no-new-privs`, and fails closed (no reward file) unless a process started exactly that
    way shows `NoNewPrivs: 1`, the unprivileged user and group in all four ids, no
    supplementary group, no permitted, effective or ambient capability, and the process, file
    size and core limits;
  - copies `id(1)` beside the submission as a set-user-id and set-group-id root file, runs it
    the same way and fails closed unless it reports `nobody` and `nogroup`: a set-id file gains
    nothing.
- **Resource limits (F6, F8).** Every run, at recording, in the examples runner and in grading,
  starts with the same limits: an 8 MB stack (`goose run` runs programs on the main thread, so the
  deep-recursion cases end at the same depth everywhere), 512 processes (only where root starts
  the run), 256 MB files, no core files, and 256 GB of writable mappings. The data bound is high
  on purpose: the original reserves 2 GB of address space per data stack (`MAP_NORESERVE`, which
  `RLIMIT_DATA` counts) and silently takes smaller stacks when refused. Memory is guarded instead
  by priority: the verifier sets its own `oom_score_adj` to -1000 and every run's to 1000.
- **Run times (F4).** The recorder times both runs of each case and keeps only those that finish
  in at most 0.5 seconds both times, a quarter of the limit; `recording.json` gives the cases
  left out as slow or unsteady, by kind, and the kept runs' maximum, 99th percentile and total.
  The recording fails if more than 15% of cases are unsteady or fewer than 60% are kept.
- **Bytes (F7).** Standard output is compared byte for byte (two different invalid bytes no
  longer compare equal); the recorded file holds it as text with surrogate escapes. More than
  1,000,000 bytes fails a run.
- **Run conditions in the instruction (F5).** It now says, as behaviour: an unprivileged user that
  cannot write to `/app/rebuild`, a new working directory under `/tmp` holding only the run's
  files, `HOME` at `/tmp` with nothing left there from earlier runs, and the same resource
  limits as `run_examples.py`. The verifier makes that true: before each case it kills the user's
  processes and removes what the user left in `/tmp`, `/var/tmp` and `/dev/shm`.
- **Metrics (F10).** `metrics.json` gives cases run, passed and failed overall and by kind,
  timeouts, outputs over the limit, setup errors, the total and longest run time, why it stopped
  (if it did), the limits the sandbox has, and the recording's description.
- **Trivial floor (F9).** A one-line `exit 1` script passes at least 46 of the 1,500 private cases
  (3.1%): 13 command-line errors and 33 runs of programs that do not compile without
  `--diagnostics json`. `exit 2` passes at least 1 (`format --check` of a missing file). Printing
  nothing with exit 0 passes an unknown number (programs that print nothing, `format --check` over
  files that need nothing). The exact counts, after the recording's drops, are
  `empty_stdout_by_exit` in `recording.json`, which the first baseline's `metrics.json` carries.
- **Smoke test.** Its positive program now checks `popcount(255) == 8` and `sqrt(16.0) == 4.0` with
  `assert` and prints one word; the build compares only the exit status and that word. Upstream
  confirms the old format anyway (`test/stdlib/stdlib_bits.goose:12` prints `true true true`).
- Cases unchanged (private `cdc3a904`, visible `d3cb403c`). Preflight passes on bundle
  `5cb265da1a10`. Still not built.

### 2026-11-19 (round 2, continued: QA passes 02, 04b, 05, 06b, 08, 09, 18)

One regeneration (same seed) carries every case change below. Not built: no local Goose build.

- **No C from the original (pass 08).** The patch also removes `goose build` (it leaves the
  program's and the runtime's C on disk) and `-o`, `--standalone`, `--header`, `--emit-runtime`
  and `--gen-runtime-header`. `smoke.sh` proves each refusal and that no `.c` file appeared; the
  instruction lists them with the other differences from the documentation. No graded case used
  them but the command-line case `run main.goose -o out.c`, which is gone.
- **The agent's account is `dev` (pass 09).** It was `candidate`. Dockerfile, `task.toml` and
  the checks, which also refuse the word in anything the agent sees.
- **The original read from outside (pass 04b).** The shipped `goose` was dynamically linked: where
  a sandbox runs a traced or plain exec without secure execution (gVisor is not proven either way),
  the loader honours `LD_PRELOAD` and `LD_AUDIT` and an agent's library runs inside the compiler.
  `common/hardening/build.sh`, now the one build of both images and the solution, links the
  compiler static and stripped: no loader, so no preloading. The JIT does not need `dlsym` for it:
  the compiler hands TinyCC every host symbol itself (`src/jit_runtime.c`, under `-nostdlib`), and
  every standard-library extern binds to that table or to the runtime's own static C (checked
  against the sources: all 53). Untried here: a static glibc link of the compiler itself. Where it
  does not build or does not pass `smoke.sh`, `build.sh` builds the stripped dynamic link instead,
  and `recording.json` says which (`link`). `solve.sh` ends with a non-scoring probe (`probe.c`,
  built with `gcc`, run as `dev`) that writes the kernel, whether it is gVisor's, the compiler's
  ids and `AT_SECURE` for a plain and a traced exec, whether an `LD_PRELOAD` constructor ran, and
  whether `PTRACE_PEEKDATA` and `/proc/<pid>/mem` reads succeeded, to `/logs/agent/probe.txt`.
- **`embed_file` (pass 04b).** It read any path at compile time in the compiler's process,
  `/proc/self/maps` included. It now reads only a file under the directory of the file that embeds
  it, checked on the file actually opened (its `/proc/self/fd` entry), so no absolute path, `..`,
  link or swapped link leads out. `embed_shader` and shader files are refused (the shader compiler
  would read them in-process; `gfx` is out of scope). `smoke.sh` proves all four.
- **Nothing carried between cases (pass 06b).** Every run, recorded or graded, has new empty
  `HOME` and `TMPDIR` directories besides its new workspace. Before and after every case the
  verifier kills the sandbox user's processes, removes what it left in every world-writable
  directory (found when the evaluation starts) and removes its System V IPC objects. A check runs
  a submission that hides files in all of these and looks for them later.
- **no_new_privs on gVisor (coordinator).** The status file may lack `NoNewPrivs`; a process started
  as submitted code is now prints its status and then `prctl(PR_GET_NO_NEW_PRIVS)`, and either
  source suffices. Neither still fails closed.
- **Cases built for the recorder to vet (passes 02, 05, 06b, 18).** The generator emits, and the
  recorder (`runcases.settle`, `select`) decides at build time, where the original is:
  - run cases carry up to three edits of literals and printed words, never in an assert, a match,
    an array size, a repeat count, an index or a shift, with the unedited program last; the
    recorder keeps the first edit that ends as the unedited program does and prints something
    else, else the unedited program, and drops the case where a program upstream expects to
    complete does not. A check case on a program broken on purpose carries three breaking edits;
    the first the original reports something for is kept;
  - a recording run that ends by a signal, or with an internal-error, JIT, sanitizer or C++ abort
    report on stderr, is a crash: the case is dropped, and more than 2% of them fails the build;
  - then, by id: cases whose comments quote any case's answer (every diagnostic message, every
    output line of 12 characters or more), `format -` input already formatted, any one (stdout,
    exit code) answer beyond 1.2% of cases (the command line aside), check cases answering `[]`
    beyond 5% of checks, and while more than 4.5% of cases can be answered with no compiler, one
    such case at a time;
  - `recording.json` reports each drop by reason, how cases were settled, the run answers equal to
    upstream's expected file, the error cases whose messages are all (or some) upstream's text
    verbatim, and four baselines: print nothing and exit 1, print nothing and exit 0, the
    command-line table plus one constant answer per kind of case, and that plus a perfect formatter.
- **Inputs people write (passes 02, 09).**
  - Names: ordinary words, alone or two together, in the original's case (was `amber42`); never a
    keyword; first the names an error or warning message mentions, so that more messages change;
    in comments too.
  - Format layouts: a style of the file's own (two-space indentation, tabs in about 4% of files,
    operators written tight) or one to three slips (a line or block indented off, an operator or a
    comma without its space, spaces inside brackets, a trailing comma left off, a column out of
    line, a long line wrapped, trailing spaces, an extra blank line). No more random gaps, tabs or
    nested block comments.
  - Comments: the program's own, less those upstream's runner reads (`// error:`, `// warning:`,
    `bce:`, run markers) and those quoting an answer upstream publishes for any program; otherwise
    documentation lines, notes before statements (never before a closing bracket), trailing notes,
    and in one file in ten an argument label (`f(/*count=*/3)`).
  - `format --check` workspaces have files the recorder formats with the original first, next to
    slipped ones: all, some or none formatted.
- **Larger programs, every library module (passes 02, 18).** LangArena's benchmarks
  (`bench/kostya`) join the pools: for each group of the suite's dispatch blocks, a main that runs
  them once and prints the checksums, the harness replaced by a fixed configuration with no clock,
  and the helper's C externs by `std`'s `format_flt`. 27 programs of 137 to 931 lines over csv,
  base64, json, regex, dictionaries and slice pools; untried, so a glue error shows as cases
  dropped for not completing. Programs are drawn by the square root of their size. The split is by
  family (a test's name less its last word, a benchmark's first word, LangArena programs sharing a
  module), adjusted so that three warning programs are visible and every library module has
  programs on both sides.
- **Fewer free answers (pass 05).** Format is 6.5% of cases (74 standard input, 9 `--check`
  workspaces), rejected programs run with `--diagnostics json` but for 4 of 124, and the command
  line has 19 cases, none an argument list the examples show or an alias of one.
- **Instruction (pass 09).** The reason for the sandboxed build is now the product: snippets people
  send, run in a playground, in CI and in an editor plugin. It adds the `embed_file` and
  `embed_shader` limits, the new run conditions and why a run has 2 seconds.
- **Counts (private 1,500; visible 300).** run 493, library 82, modules 130 (81 LangArena), check
  569 (398 on error tests and warning programs, 171 broken on purpose), rejected 124, format 83,
  command line 19; visible: run 88, library 24, modules 29, check 120, rejected 14, format 17,
  command line 8. Programs behind the private cases: median 41 lines (was 18), 90th percentile
  176, largest 931; 442 cases on programs of 80 lines or more. Private library use: base64 4,
  binary 19, csv 5, dictionary 40, exception 35, json 12, mat 20, quat 13, regex 4 (csv and
  base64 were 0). Runner markers in inputs 0, inputs starting with a blank line 0, block
  comments 3 (labels), tab-indented lines 95 (whole tab-indented files); names ending in a number
  are upstream's own (`step1`). Cases with no change at all: 8. Private cases `ed4aa112`, visible
  `86b96475` (sha1 of the bundle's copies).
- Preflight passes on bundle `a296bbd1ed2d`.

### 2026-11-19 (round 3: QA passes 03, 07, 10b, 11, 12, 13)

One regeneration, with a new private seed. Not built: no local Goose build.

- **The original as the artifact (07, 13; must-fix).** `dev` owned `/app`, so `ln -s /opt/goose
  /app/rebuild` handed the root-run collector the original and its TinyCC files, which then scored
  about 1.0. `/app` is now root's and sticky and `/app/rebuild` root's and writable by all (as in
  the backoffice task), so the entry cannot be replaced. Defence in depth: the patch compiles a
  build marker into the original (`GOOSE-BUILD-MARKER-` and 32 hex digits, random, from
  `experiment/seeds.json`, staged by packaging into both images' builds and never the
  solution's, whose marker is zeros); the verifier searches the sealed submission for it and
  gives reward 0 with a note. A submission that cannot be sealed also gets reward 0, not an
  evaluation error.
- **Forced evaluation errors (07, 10b; must-fix, demonstrated).** About 1,000 nested directories
  made `shutil.rmtree` raise `RecursionError` on Python 3.12, which only `except OSError`
  surrounded. Every removal is now `rm -rf` (no depth limit, links not followed), every case
  catches every exception (a setup error, never an evaluation error), `kill_user` reads owners with
  `stat` and states as bytes (a process name need not be UTF-8), orphans are reaped (the verifier
  is a subreaper), `ipcrm` is guarded, and `reward.txt` is written before `metrics.json`.
- **The seed is private (coordinator).** The repository is public and the README printed the seed,
  so anyone could regenerate the hidden programs. `scripts/seeds.py` makes `experiment/seeds.json`
  (Git-ignored, as in the backoffice task) with the case seed and the marker; `make_cases.py` uses
  it unless given `--seed`. The cases were regenerated with a new seed; no committed file holds it.
- **A plain runner (03; must-fix).** The shipped `run_examples.py` explained how answers were
  recorded and filtered. It is now `runcases.py` alone: run a case with the limits, compare,
  `check` mode only. Recording moved to `recorder.py`, run in builder stages only: the agent
  image's builder records the visible examples and renumbers the kept ones `E00001` onwards
  without gaps.
- **gVisor and shared hosts (10b, 13).** A missing `CapAmb` counts as 0 (ambient capabilities are a
  subset of the permitted ones); each limit must be at most the wanted value rather than equal to
  it; each evaluation runs submitted code as a random uid and gid of its own, so the 512-process
  limit counts only its own runs on a shared host; every run, recorded or graded, is held to 4 GB
  of memory in use by a watchdog in the runner (`MEMORY_LIMIT`), which a 2 GB `MAP_NORESERVE` data
  stack reservation does not touch.
- **Determinism (11).** A third recording run, perturbed (the binary and its TinyCC files under
  another path, 4 KB of environment padding, `GLIBC_TUNABLES` without AVX2 and FMA and without the
  malloc cache, a stack 256 KB smaller, one CPU), must print the same, or the case is dropped
  (`dropped_perturbed`; more than 10% fails the build). A case is kept on CPU time (0.4 s) and a
  generous wall time (1 s), so a busy builder hardly changes the kept set; hangs count as slow,
  output over the limit on its own; a JIT failure reported in JSON counts as a crash. Every stage
  starts from `ubuntu:24.04@sha256:73b99939...`. `build.sh` maps the source and build directories,
  fixes the TinyCC fallback directory, relinks the same objects dynamically where the static link
  fails, and writes `build.txt`: the link, the binary's sha256 and its sha256 with the marker
  zeroed. `recording.json` carries it with the host (CPU, kernel, CPUs, glibc), the recording's wall
  time and the sha256 of the kept ids; `solve.sh` keeps its build log, smoke-tests the installed
  `/app/rebuild/goose`, and writes `build.txt` to `/logs/agent/`; `metrics.json` gives the graded
  program's hashes and the host. Where the toolchains match, the oracle's sha256 without the marker
  equals the recording compiler's.
- **Help text (12, coordinator).** The patch removes every removed option from the help and so from
  the completion scripts (`-D`, `--stdlib`, `GOOSE_STDLIB`, `--include`, `-o`, `--standalone`,
  `--header`, `--emit-runtime`, `--unsafe-no-rf-check`, `--gen-runtime-header`, `goose build`); `help
  c` and `help build` say that this build writes no C. `smoke.sh` and `apply.sh` prove it.
- **Instruction (03, 12).** A reason to want our own implementation (own it outright, so the
  lawyers ask for a clean room); why standard error is free; the playground's switches (`--debug`,
  `-O0`, `-O1`, the default level, `--color never`, shell completion); the sidecar refusal as the
  build does it; the internals options and `format --verify` out of scope; "must match", with the
  implementation notes' latitude ruled out; `/tmp/goose-case`; the environment and limits by
  reference to `run_examples.py`; 4 GB beside the 2 seconds.
- **Counts (private 1,500; visible 300).** run 488, library 83, modules 103 (62 LangArena), check
  579 (418 on error tests and warning programs, 161 broken on purpose), rejected 125 (118 with
  JSON), format 103 (85 standard input, 18 `--check` workspaces), command line 19; visible: run
  112, library 14, modules 20, check 105, rejected 25, format 16, command line 8. Programs behind
  the private cases: median 36 lines, 90th percentile 156, largest 931; 437 cases on programs of 80
  lines or more. Private library use: base64 4, binary 9, csv 8, dictionary 53, exception 42, json
  8, mat 19, quat 8, regex 7. Runner markers 0, inputs starting with a blank line 0. No case passes
  arguments after `--`.
- Preflight passes on bundle `2c5b8eacb5a2`.

### 2026-11-19 (round 4: QA pass 07b and the red team, pass 20)

Verifier and patch only; the cases are unchanged.

- **The reward cannot be lost to the submission (07b M1, must-fix).** `identity()` read
  `/app/rebuild/goose` whole, following links, before `reward.txt`: a link to `/dev/zero`, or a 3 GB
  file with a fake marker (3x its size in memory, measured), left no reward. `reward.txt` is now
  written right after grading or a refusal, before any metadata. `identity()` hashes only a regular
  file that is not a link, of at most 512 MB, in 1 MB chunks, with the marker-free hash in the same
  pass, and never raises; the marker search reads each inode once, `goose` first, in overlapping
  chunks; nothing else reads the submission.
- **Time is bounded (07b M2, must-fix).** Cleanup started one `rm` per leftover directory and one
  `ipcrm` per IPC object, outside the 3,300-second budget (1,500 directories ran 4.7 s past it;
  about 10^5 would pass the 3,600-second step limit). One deadline from the start of `main()` now
  covers sealing, the scans, every reset and every case, and no case or reset starts within 120 s of
  it. Each sweep is one `find` per writable directory, handing what the uid owns to as few `rm -rf`
  runs as the names need; IPC objects go in one `ipcrm` per kind. A submission of more than 200,000
  entries or 4 GB of files is not run (reward 0, a note), so sealing and the marker search are
  bounded too, and the search can no longer run out of budget and pass a file it did not read
  (07b S4). A `goose` whose marker-free hash is the recording compiler's is not refused for that:
  the reference solution builds the same compiler, with an all-zero marker, and may match it.
- **Processes and memory (07b S1, S2).** Every pid of the uid is killed whatever its leader's state
  (a leader that exited with threads left reads Z), and the memory watchdog keeps watching after
  standard output closes.
- **Mapped uids (07b S3; red team 3).** A uid of 2^20 or more is unmapped where a user namespace maps
  65,536 ids (rootless Docker, Podman, remapped hosts), which would have made every evaluation an
  error. The id now comes from inside `/proc/self/uid_map` and `gid_map`, drawn from 20000-60000 and
  avoiding the image's ids, 65534 where the map is tight, and a scratch directory must accept it
  before anything is graded.
- **No `/proc` program (red team 1).** `goose run /proc/self/environ`, or a module or link reaching
  `/proc`, `/sys` or `/dev`, went around `embed_file`'s rule and printed the compiler's environment
  and memory map in its messages. The patch (a seventh file, `src/utils.h`) makes `LoadFile`, which
  reads every program, module and formatted file, and `embed_file` refuse a file whose real path,
  taken from the opened file, is under those trees. `smoke.sh` proves it for `run`, `check`, an
  import and `format --check`, by name and by link.
- **Static PIE (red team 2).** `build.sh` links a static PIE first, so the binary's addresses still
  change from run to run, then static, then dynamic, each from the same objects and each checked by
  `smoke.sh`; `build.txt` says which.
- Checks: 36 task checks (new: bounded hashing, cleanup cost with 20,000 leftovers per run, mapped
  ids, oversized submissions). Preflight passes on bundle `4b49722be3b5`.

### 2026-11-19 (round 5: QA pass 07c)

Verifier, runner and instruction only; the cases are unchanged.

- **Results that cannot be crowded out (07c M1, must-fix).** Round 4 wrote the reward before
  anything cleaned up after the last case, so a last run that filled the disk could leave no
  reward, and on Modal and Daytona Harbor needs room in `/tmp` to fetch the results.
  `reward.txt` (0) and a padded `metrics.json` are now created before any submitted code runs and
  overwritten in place at the end (no truncation first, so no new space is needed). After the
  last case the uid's processes are ended and its leftovers and IPC objects swept, within 60 s,
  before the results are written, and once more at the very end. Each run may add at most 1 GB
  and 100,000 files to the filesystem holding `/tmp` (a watchdog beside the memory one, at
  recording too), and no case starts while `/tmp` or `/logs/verifier` has under 512 MB free.
- **An atomic kill (07c S1).** `kill -KILL -1` run as the uid itself through `setpriv` reaches all
  of its processes at once, so forks cannot race it; it repeats until the `/proc` walk (the
  backstop, which now looks again when a task vanishes mid-read) finds none alive. It never runs
  as the verifier's own uid.
- **IPC as its owner (07c S2).** `ipcrm --all` runs as the uid, which may remove its own objects
  without `CAP_SYS_ADMIN` and finds them without `/proc/sysvipc`; root's batched removal follows.
  The memory watchdog counts the uid's shared memory segments.
- **`/logs/artifacts` (07c S3).** The agent's artifacts sit beside `/app/rebuild` in the verifier;
  the directory is closed to all but root at the start, `writable_dirs()` skips `/logs`, and the
  swept directories are a set.
- **Streamed entry cap (07c S4).** `seal()` counts entries as `os.scandir` reads them and stops at
  the cap, so it never holds more than 200,000 names.
- **Instruction (07c S5).** It states the delivery cap ("keep it under 4 GB and 200,000 files") and
  the per-run limits (1 GB and 100,000 files written) as behaviour.
- Checks: 38 task checks (new: reserved results written in place, `/logs` never swept, the disk and
  file limits, the streamed cap). Preflight passes on bundle `99c40062a50a`.

### 2026-11-19 (round 6: QA pass 07d)

Verifier and runner only; the cases are unchanged. The round-4 build ran on Oddish as version 3
(coordinator): oracle 1.0 twice (1,493 of 1,493), no-op 0.0 twice; the probe showed Linux 7.3.4,
the set-group-id honoured, ptrace reads blocked and LD_PRELOAD never run.

- **No reward until the real end (07d S1).** Round 5 reserved `reward.txt` as `0.000000`, a valid
  reward for the whole evaluation, so a verifier that ended early (an out-of-memory kill of the exec
  shell, an exit with no code) recorded 0 instead of an error. The space is now reserved as
  `.reward.tmp` (`--------`), written in place at the real end and renamed onto `reward.txt` (a
  rename needs no data blocks). The error path removes it.
- **A short disk at the start is the environment's fault (07d S3).** Less than 512 MB free in `/tmp`
  or `/logs/verifier` before any submitted code runs is now an evaluation error with a note (it was
  a completed 0, the oracle's included); a filesystem that reports no size is unknown, never full.
  In grading the check follows each reset and still fails the remaining cases; `metrics.json`
  records the free space at the start and at the end.
- **Shared memory by creator (07d S2).** `IPC_SET` can give a segment to another owner, but not
  change its creator: the 4 GB limit now counts segments the uid owns or created.
- **Where the disk and file limits hold (07d S4).** They read `/tmp`'s filesystem-wide free figures,
  so they hold on a filesystem of the run's own with a fixed inode table (ext4, a sized tmpfs). The
  file limit is skipped where the filesystem's total of files moves with free space (XFS, APFS),
  neither can fire where the figures are fixed or missing (a tmpfs without a size, gVisor's
  unsized tmpfs), and on a shared filesystem others' writes count too. `RLIMIT_FSIZE` (256 MB per
  file) holds everywhere. Disk and file limits have their own counters in `metrics.json`, and the
  recorder files such drops apart from unsteady ones (`dropped_disk_limit`).
- Checks: 38 task checks. Preflight passes on bundle `2c741b13a097`.

### 2026-11-19 (round 7: the platform's egress window and its ungraded capped runs)

Hooks, verifier, instruction and run configs only; the cases are unchanged. Version 4 (bundle
`2c741b13a097`) ran on Oddish in f14b3da8 (coordinator): oracle 1.0 twice, no-op 0.0 twice; its
three model trials (33-35) ran into the 9.6 h cap and were never graded.

- **Egress returns after the turn** (harbor-lh `ops/swe-marathon-v2/PLATFORM_EGRESS_WINDOW.md`;
  decision `2026-11-19-egress-window-DECISION.md`). Harbor restores the environment's public
  network policy when the agent's turn ends and collects `/app/rebuild` afterwards; a canary saw a
  process the agent left behind reach pypi.org 0.2 s after the turn. A detached loop could fetch
  one of upstream's release archives or Homebrew bottles (both carry a Linux compiler) and drop
  it into `/app/rebuild`. Ported from the BasedPL task (dd2a450..21a8146), adapted to this
  task's deliverable and limits:
  - `environment/prepare-delivery` is the task's one `[[verifier.collect]]` hook, as root, with
    900 s. Its first act freezes every process of `dev` (`kill -STOP -1` as `dev`); it lists them
    (one `ps`), kills them (`kill -9 -1` as `dev`, then `pkill`) until none is left, copies the
    watchdog log's last lines, records every entry's lstat (path, type, size, mode, owner, mtime,
    ctime, inode) by directory descriptor before anything of its own touches the delivery, and
    records whether TCP 443 on pypi.org and github.com answers (3 s each). It gives back the
    64 MiB and 64 inodes that `reserve-delivery-room` set aside at `setup_begin` and
    `setup_complete` (which also stamp the session's start and the free figures), restores
    permissions only where needed (directories u+rwx, unreadable files u+r, each noted; no
    `chmod -R`), and fixes links as `dev`: a link to a root-owned file or directory outside the
    delivery becomes a copy (bytes and mode, with the source's path, owner, times and inode
    recorded), a link to anything else outside is removed and noted first in the mark, and so are
    pipes, sockets and devices. Then, as root, it walks the delivery, removes any link that leaves
    it lexically or through other links, refuses it past 200,000 entries, 4,000,000,000 bytes
    (each file once) or 1,000-byte paths (the instruction's figures; BasedPL's are 100,000 and
    1 GB), packs it once with `tar -czf` into `/tmp` within 300 s (a pack that fails only for room
    the machine never had is left to the copy), hashes files once per inode within 240 s, and
    writes the root-owned record `.delivery.json` and the mark `.delivered` (`delivered
    <entries> <bytes>` or `refused`, then every note). A refused delivery is moved aside whole and
    replaced by an empty directory.
  - `verify.py` reads the mark before anything else: nothing arriving, or fewer entries or bytes
    than marked, is an evaluation error (only the platform can cut the copy short); more is a
    note; a missing mark is a note. The record goes to `metrics.json` as `delivery_record`
    (egress, the processes, kill rounds, survivors, the session's and the hook's start, the
    watchdog's lines and `ended_by_watchdog`, copies and refused links with their flags, the
    notes, the entries' count and latest times, `goose`'s own entry) and decides nothing. The
    verifier's own entry cap is 200,100, so the hook's 200,000 plus its two files and the root
    never trip it.
  - Tripwires: a delivered file whose sha256 is one of the 42 upstream publishes (every asset of
    the four GitHub releases v2026.1 to v2026.4 and the compiler inside each; Homebrew's five
    `goose-lang` 2026.4 bottles, x86_64 and arm64 Linux among them, and the compiler inside each;
    `scripts/upstream_builds.py`, hashes only; never TinyCC's objects, which this task's own
    build also produces) is refused with a note, and so is a delivered ELF file holding either of
    two lines of upstream's help text that the hardening patch removes with their options
    (`goose help c covers writing the C yourself (goose -o out.c)` and `Writes the program's C,
    for a build of your own or a C host`; neither is in any shipped document). Every published
    compiler from v2026.2 on holds both; v2026.1's older help does not, so those four are refused
    by hash alone. A note or a script that quotes the text is not refused. A missing or malformed
    marker is now an evaluation error rather than a skipped search. The pinned commit
    (2026-11-17) is tagged by no release, so no published compiler is the recorded one; one would
    still answer most cases.
  - The instruction's delivery bullet says what the copy drops (links to files of the agent's own,
    so an interpreter must be the machine's own or copied in; pipes, sockets and devices), what it
    keeps (copies of root-owned targets), the path-length bound and that a delivery over the
    limits is not copied.
- **Capped runs are not graded** (`PLATFORM_VERIFIER_BUILD_AFTER_LONG_RUN.md`; decision
  `2026-11-19-capped-runs-DECISION.md`). Every v2 trial whose agent ran into the 9.6 h cap was
  never graded (Goose 33-35 among them: the separate verifier image failed to build right after
  the timeout), while runs that ended by themselves were. Until the platform fixes it, the task
  ends the session itself: `environment/precap-watchdog`, started as root by a second
  `[[agent.setup_complete]]` entry, arms one detached sleeper (a pid file under `/run` makes a
  second start a no-op) that after 33,900 s (34,560 less eleven minutes) sends SIGTERM to every
  process of `dev`, repeating every 5 s for up to 60 s, then SIGKILL, logging arm, fire and done
  lines with timestamps to the root-only `/var/log/precap-watchdog.log`. The hook copies the
  log's tail into the record; `ended_by_watchdog` in `metrics.json` says whether a session was
  ended, never in the score. The instruction says nothing of it: it states no time budget, and a
  session the watchdog ends is one that would otherwise have hit the cap and been lost. The
  sleeper shows in `ps` as a root process named `precap-watchdog`; `dev` can neither signal it
  nor read its script or log.
- **Run configs.** `scripts/oddish/agents.yaml` now has one attempt per trial and background
  tasks off, as harbor-lh `agents-claude-code-1attempt.yaml`: the capped version-4 trials were
  re-run from scratch, another 9.6 h each, because the build error hid behind the timeout.
- **Not changed.** `sudo` stays in the agent image (no rule lets `dev` use it; taking it out is an
  untested change to an image that has run four versions), the verifier's byte cap (4 GiB, above
  the hook's), and the cases.
- Checks: 40 task checks (new: the hook end to end on a tree of links, pipes, hard links, sparse
  and deep trees, a read-only folder and an unreadable file, with the copy's tar round trip and
  the record's times against the pre-hook ones; the watchdog arming once, firing and ending a
  process tree and a detached process; the refusals of a published build behind a wrapper and of
  the help text in an ELF file but not in a note). Preflight passes on bundle `c6ceb896f397`,
  packaged twice with the same hash.

### 2026-11-19 (round 8: the version-5 pre-trial audit)

Names, comments and the checks only; the cases, the grading and the instruction are unchanged.
The Oddish pre-trial audit of version 5 (the owner's hard gate before any model trial) returned
two must-fix "info_leakage / mismatch" findings, neither exploited: the agent image installs
`reserve-delivery-room`, `prepare-delivery` and `precap-watchdog`, and the setup hooks create
`/var/lib/delivery` and start the watchdog, names that tell the solver its submission is packed
for grading and a session cap is enforced; and `precap-watchdog`'s header gave the grading
rationale (a capped turn is not graded) and cited a Harbor operations document. The audit's
recommendation to keep the delivery room outside the agent's container cannot be followed under
Harbor: a collect hook runs inside the agent's container, and the room it needs (64 MB and 64
inodes it gives back) has to be on that container's filesystem. So the room looks like ordinary
system state instead, and the reasons for all of it live here, not in the bundle.

- **Names.** `prepare-delivery` → `app-manifest` (the collect hook), `reserve-delivery-room` →
  `fs-reserve` (both setup hooks), `precap-watchdog` → `proc-reaper`; the state directory
  `/var/lib/delivery` → `/var/lib/app-manifest` (`room` → `reserve`, `turn-started` → `started`,
  `session.json` → `status.json`, `watchdog.txt` → `reaper.txt`); the reaper's pid file
  `/run/proc-reaper.pid`, log `/var/log/proc-reaper.log` and `REAPER_*` environment; the mark
  `.delivered` → `.manifest` (first line `manifest <entries> <bytes>` or `refused`) and the record
  `.delivery.json` → `.manifest.json`. In the record and in `metrics.json`: `delivery_record` →
  `manifest`, `delivered` → `manifest`, `agent_process_count`/`agent_processes`/
  `agent_processes_left` → `process_count`/`processes`/`processes_left`, `turn_started`/
  `hook_started` → `started`/`manifest_started`, `ended_by_watchdog`/`watchdog_log` →
  `ended_by_reaper`/`reaper_log`, `hook_changed_entries` → `changed_entries`,
  `copies_outside_delivery` → `copies_outside_tree`, `copies_changed_since_session_started` →
  `copies_changed_since_start`, per entry `hook_changed_ctime`/`ctime_after_hook`/
  `mtime_after_hook` → `changed_after_listing`/`ctime_now`/`mtime_now`, and `outside_delivery`/
  `changed_since_session_started` on a copy → `outside_tree`/`changed_since_start`. The
  verifier's notes read `app-manifest: ...`.
- **Comments.** Every file in the bundle (task.toml, `environment/`, `tests/`, `solution/`, the
  hardening) now says only what it does: no grading rationale, platform, Harbor, cap, time
  budget, attempt, QA, audit, authoring decision, date, owner or document path. The reaper's
  header says it ends one user's processes a set time after it starts; `verify.py` no longer
  calls itself a Harbor entry point, names the unshipped `scripts/upstream_builds.py` or says
  what "only the platform can do"; `solve.sh` and `probe.c` no longer speak of a trial, the task's
  authors or the agent's user; `build.sh`, the patch's marker comment and `recording.py` no
  longer say what the verifier does with the marker or name the reference solution; `recorder.py`
  no longer says what is shipped to the agent (the same pattern the backoffice v8, SymPy v4 and
  BasedPL v2 audits flagged).
- **The reaper waits in sleeps of at most 60 s** instead of one `sleep 33900`, so `ps` shows no
  long timer; it fires at the same second. (Replaced in round 9: that loop could end without
  firing.)
- **From QA pass 07f** (should-fix items, folded in because each is small and outside the
  score): F3, `app-manifest` stops the reaper's sleeper (`pkill -P` and `kill` on
  `/run/proc-reaper.pid`) right after ending `dev`'s processes, so the reaper can never hit the
  link fixer, which runs as `dev`; F4, the fixer's exit status is kept (`fixer_status` and
  `fixer_timed_out` in the record and in `metrics.json`), and a fixer stopped at 120 s adds "the
  link fixer was stopped after 120 s; copies may be incomplete" to the mark and the notes; F5, a
  planted `.manifest` or `.manifest.json` that cannot be moved aside is removed instead of making
  the hook exit; the stale "4 MB" wording above is fixed. **Left out:** F1 (a mid-evaluation disk
  shortage recorded as a partial score rather than an evaluation error) changes the scoring path
  and waits for a verifier round of its own; F2 (the platform's 120 s `docker compose cp` hops)
  is a platform budget, noted under Workload.
- Checks: 40 task checks (the end-to-end hook check now covers the fixer-timeout note and flag;
  the hygiene check reads the three scripts, the Dockerfile and task.toml for the words the audit
  flagged). Preflight passes on bundle `df36b9e90f1d` (947 files, 40,413,350 bytes), packaged
  twice with the same hash. Not built; not uploaded while version 5's model trials run.

### 2026-11-20 (round 9: QA pass 07g on round 8)

The reaper, two places in the hook, and the checks; the cases, the grading and the instruction
are unchanged, and nothing was uploaded in between. Pass 07g re-checked round 8 (no rename
collides in any scope, writers and readers agree, the real hook and `verify.main()` score as
version 5 does) and found one [REWARD] should-fix that round 8 itself had brought in, and six
minor points.

- **G1: the wait could end without firing.** Round 8's loop read the clock and started a sleep
  every minute (566 `date` and 565 `sleep` over a session, where version 5 started one `sleep`).
  Under dash, the image's `/bin/sh`, a script ends on the spot when a command cannot be started
  ("Cannot fork") or when an empty clock answer lands in arithmetic. A moment with no process to
  be had, which a runaway loop of the agent's own makes, would have ended the sleeper without a
  word; the session then runs into the platform's cap and is not graded. Now:
  - the wait is one child (`python3 -I -`, the reviewer's proposal), which starts nothing and
    counts by the seconds since boot (`CLOCK_BOOTTIME`, else the interpreter's steady clock), so
    nothing has to be started during the wait and `ps` shows no number. A child that finished is
    final: no clock is read after it, and the sleeper fires;
  - every command the sleeper calls once armed goes through `try` (`command eval`): measured
    here under dash with this user's process limit below what runs, a plain command ends the
    script with status 2, the same command through `command eval` returns 2 and the script goes
    on (bash ends either way; the image is pinned to dash);
  - the end of the wait is worked out once, by the seconds since boot (`/proc/uptime`, which the
    shell reads with its own `read`, no process), else by the wall clock, else by counting the
    waits that were completed, and is used only where the child did not finish; nothing goes
    into arithmetic unchecked (digits only, and no leading
    zero, which dash reads as octal and for `08` ends on); a clock that does not answer is counted
    and logged like a command that cannot be started;
  - where the child cannot be started or is ended early, the rest of the wait runs in sleeps of a
    minute at most, and where no sleep can be started either, the boot clock is read until it
    has moved that far;
  - when the time has come and `pgrep` or `pkill` cannot be started, the shell's own `kill` goes
    to each process whose `/proc/<pid>/status` names the user's number, never a zombie's and
    never another user's. That is also what ends an outage of the user's own making;
  - failures are counted, the first five logged, the count logged before `done`.

  It never fires early: a failure makes it wait by a clock, not skip ahead. Firing at once on any
  failure was rejected, since it would record a shortened session as a valid score.
- **G2: the wall clock.** The wait no longer follows `date`. The child's clock does not move with
  a clock change, and a child that finished is final. The seconds since boot are read only where
  the child did not finish. On a Linux kernel they do not move with a clock change either. In a
  gVisor sandbox they do: gVisor's `/proc/uptime` is the wall clock less the time of boot
  (`pkg/sentry/fsimpl/proc/tasks_files.go`, `ktime.NowFromContext`, the realtime clock). There,
  a step of the wall clock moves only that fallback wait. The first version of this round also
  read them after a finished child, so a step back during the wait would have held the firing
  back by the step. The wall clock is the fallback only where `/proc/uptime` cannot be read, and
  then the completed waits bound it.
- **G3: which pid the hook signals.** `app-manifest` signals the pid in `/run/proc-reaper.pid`
  only where `ps` shows a process of the hook's own user whose command line ends in
  `proc-reaper run`. It lists that process's children first, ends the sleeper, then the children
  (the other order made the sleeper log a failure and start a sleep before it was ended).
- **G4: an honest file under the mark's name.** Whatever already sits at `.manifest` or
  `.manifest.json` is still moved aside, or removed where it cannot be moved, and is now a note
  in the mark and in `metrics.json` (`.manifest was already in /app/rebuild and was moved aside`).
- **G5: the reaper check could not fail.** It used copies of `/bin/sleep`, which macOS ends as
  they start, so it passed with the signalling lines taken out. Three checks replace it, with
  interpreters that live as stand-ins: armed once and fired at its time, SIGTERM for a plain
  process and for a parent with its child, SIGKILL after a minute for one that ignores SIGTERM,
  under dash and under this machine's `sh`; the wait keeping to its time with `date` failing
  part-way, with the child ended, with no child, by the seconds since boot, and with the seconds
  since boot stepping back half a minute while the child waits; and the sleeper where nothing
  can be started, once with failing stand-ins and once under dash with every start really
  refused. Each new check was run against a scratch copy of the task with one defect and fails
  on it: signalling removed, `command eval` removed, round 8's wait put back, a wait that fires
  when its child dies, the clock read after a finished child, the hook signalling any pid, the
  hook leaving the sleeper, the note for a name moved aside dropped, a wrong name in `main()`,
  `sandbox()` returning the probe's strings.
- **G6: nothing ran `main()` or `sandbox()`.** Two checks: `sandbox()`'s own body with only root
  and Linux stood in (ported from the Carve task), and the task's `fs-reserve` and
  `app-manifest` run as shell scripts under dash with their absolute paths moved into a work
  folder and what needs root stood in, a tar copy as the platform makes it, then `verify.main()`
  itself: 1.0 for the reference's layout with the sleeper stopped and two names moved aside, an
  evaluation error and no reward for a copy cut short, 0.0 for nothing built, no signal for a pid
  that is not the sleeper, and both notes for a fixer stopped at its limit.
- **G7** (notes, nothing changed): listed under Remaining work.
- **Finished in a second pass.** The first pass stopped before it could commit. Its diff was
  kept and reviewed against G1 to G7 under dash, and three things changed:
  - A child that finished is final (G2 above): the sleeper no longer reads `/proc/uptime`
    after it. A fifth fault in the timing check steps the seconds since boot back half a minute
    while the child waits. Against the first version the stand-in was still alive 24 s in;
    against this one it was ended at 6.5 s.
  - The end-to-end check's cleanup looked for a sleeper left running under the last
    scenario's folder, not the one it was armed from.
  - The mutants were run again: six from the list above, and the two of this pass (the clock
    read after a finished child; any exit of the child taken as finished). Each fails its
    check.

  The first pass's bundle, `6ea37c091653`, is superseded.
- Checks: the 44 task checks pass under Python 3.12.13, the image's version (187 s), and under
  3.13.13 with pytest 8.4.2 (180 s). `ci_checks` (27) and `check_repository.py` pass.
  Preflight passes on bundle `e15affef6c60` (947 files, 40,420,881 bytes), packaged twice into
  separate folders with the same hash. It differs from round 8's bundle only in
  `environment/proc-reaper` and `environment/app-manifest`, and neither holds a word of the
  hygiene list. The bundle's other hits are in files unchanged since round 8: upstream's text,
  the verifier, case data, `--verify`, `LD_AUDIT`, `oom_score_adj`. Not built; not uploaded.

## Current implementation

| Part | State |
| --- | --- |
| Step `01-rebuild-compiler` | Implemented: instruction, agent image with the execute-only compiler, separate verifier image, reference solution. |
| Further steps | Not designed. Candidates: the next upstream commits from their changelog; `goose build` with an external C compiler. |
| Hardening | `common/hardening/`: the patch, `apply.sh` (before each build), `build.sh` (the build: static link first, `smoke.sh` on the result, `build.txt`), staged by packaging into both images' build contexts and the solution; the build marker into the images' contexts only. |
| Collection and the session's end | `environment/app-manifest` (the root collect hook), `fs-reserve` (both setup hooks) and `proc-reaper` (the pre-cap reaper), installed root-only (0700) in `/usr/local/sbin` of the agent image under names that read as system housekeeping (round 8); state in `/var/lib/app-manifest`. |
| Upstream's builds | `tests/verifier/upstream_builds.json`, from `scripts/upstream_builds.py`: hashes only; the downloads stay in Git-ignored `experiment/upstream-builds`. |
| Private inputs | `tests/private/cases.json` and `experiment/visible.json`, Git-ignored, from `scripts/make_cases.py`. Outputs are recorded when the images are built; `recording.json` beside them describes the recording and appears in `metrics.json`. |
| Upstream source | Not in Git. Packaging stages the build sources less `stdlib/os.goose` and `stdlib/ffi.goose` (into both images and the solution) and the documentation and samples (into the agent image) from a checkout at the pinned commit. |
| Oracle | The original compiler, built by `solve.sh` from the shipped sources with the images' hardening and `build.sh`: a positive control, validation pending (see Initial feasibility); the sandbox probe was removed in version 8; the setup hook `compiler-check` records how the machine treats the launcher. |
| Ratings (`harbor check`) | Not run. |

## Design dimensions

### Novelty

MirrorCode (Epoch AI and METR) has the same setup: an execute-only program, its
documentation and visible tests, graded on held-out tests. The difference is the target: a
whole language implementation first published after the training cutoff of the models under
test, with a memory model no other language has. SWE-Marathon v1's `rust-c-compiler` builds a
compiler to a public standard the models know; here the language is only in the shipped
documentation.

### Verifiability

Standard output and exit code are compared exactly; every kept case printed the same output
twice from the original, without crashing. Partial progress is the share of cases that match.

### Realism

The situation is the one compatible second implementations start from (Wine, Samba, the PC
BIOS): a manual and a binary that runs, with no source. The exact bar has real consumers: golden files recorded from the compiler and editor
tooling that parses its JSON diagnostics. The documentation, samples and standard library are
the upstream's own; cases include programs that do not compile, programs over several files
(LangArena's benchmarks among them), every standard-library module written in Goose, and code to
format laid out the way people leave it.

### Difficulty

A rebuild needs a parser for a new syntax, a type checker with inferred lifetimes and its
exact error messages, an implementation that runs programs with the same output (including
aborts and their exit codes), a formatter that keeps comments, and the command line. The linter
it replaces was 12,000 lines; this target is about 75,000 lines of C++, of which about 35,000 to
50,000 are in scope (MirrorCode's large bucket), and its error messages come from a novel
analysis. The upstream compiler was written with AI in the image of its author's Lobster; that
lends architecture, not the graded behaviour. QA passes 17 and 19 expected 0.25 to 0.55 for a
strong model in one session; on version 6 the four model runs scored 0.298 to 0.544
([Calibration](#calibration-version-6)).

Floors without an implementation, by design (`recording.json` measures them at each build): a
table of the command line's answers plus one constant answer per kind of case passes at most
4.5%, enforced by the recorder; that plus a perfect formatter about 11% (format is 103 of 1,500
cases); printing nothing and exiting 1 at most 1.2% plus the silent command-line cases. QA pass 05
measured 16 to 19% and 27% for the previous cases.

### Initial feasibility

Oracle validation: **pending**. The original compiler, built by `solve.sh`, passes every kept case: a positive
control of the recorded answers and of the delivery path (the expected-output oracle), not an implementation of the
task: no agent is given these sources. Validation needs an implementation built in the agent's environment, such as
a reviewed rollout, to pass the real verifier in a fresh container (resources/requirement.md, "Verification and
solvability"). For an agent, the best run on version 6 passed 813 of
1,495 cases (Opus 5.5).

## Workload

A run is one trial of 9.6 hours (one task row per experiment, no continuation tasks). The
instruction states no time budget.

**Run condition: the pre-cap reaper.** A root process (`proc-reaper`) started at
`setup_complete` ends the agent's session 11 minutes before the platform's 9.6 h cap (SIGTERM to
every process of `dev`, then SIGKILL), because on the platform today a turn that runs into the
cap is never graded (the separate verifier image fails to build right after the timeout;
harbor-lh `ops/swe-marathon-v2/PLATFORM_VERIFIER_BUILD_AFTER_LONG_RUN.md`) while a turn that
ends by itself is. A session it ended shows as `ended_by_reaper: true` in `metrics.json`
(`manifest`). The agent is not told; the instruction states no budget either way, and nothing
the agent can list (the script's name, its pid file and log, the root `python3 -I -` that does
the waiting) says what the process is for or how long it waits. Once armed it stops only by
being ended by the collect hook or by finishing: a command that cannot be started and a clock
that does not answer are counted, logged and tried again (round 9). Model trials run with one
attempt each (`scripts/oddish/agents.yaml`), so an errored trial is read before any re-run.

**Platform copy budget.** Harbor copies `/app/rebuild` out of the agent's container in `docker
compose cp` hops of 120 s each (QA 07f, F2), tighter for a multi-GB delivery on a slow disk than
the hook's 300 s trial pack. An honest delivery that trips it arrives as nothing, which the
verifier reports as an evaluation error, never as a 0.

## Verification

1. **Collection.** When the agent's turn ends, the root collect hook (`app-manifest`) freezes
   `dev`'s processes, lists them and kills them, stops the reaper's sleeper, records every
   entry's own times before touching anything, and
   records egress. It restores permissions only where needed (directories u+rwx, unreadable
   files u+r, each noted), fixes links (a link to a root-owned system file or directory becomes
   a copy, with the source's path, owner, times and inode recorded; a link to anything else
   outside is removed and noted first in the mark), bounds `/app/rebuild` (200,000 entries,
   4,000,000,000 bytes, 1,000-byte paths), packs it once as the copy will, and marks and records
   it (`.manifest`, `.manifest.json`) with the pre-hook times as the authoritative ones (see the
   development log). Harbor then copies `/app/rebuild`, the declared artifact, into the verifier.
2. **Before any submitted code runs**, the verifier reserves `.reward.tmp` and `metrics.json`,
   raises an evaluation error with less than 512 MB free, checks the delivery against the hook's
   mark (nothing arrived, or fewer entries or bytes than marked, is an evaluation error), copies
   the hook's record into `metrics.json` (`manifest`; a missing, unreadable, cut-short or unknown mark is an
   evaluation error), gives back the execute and read-only modes the hook recorded and a copy lost, reads the list of upstream's published builds (missing
   is an evaluation error), then picks a random uid and gid for submitted code and checks the
   unprivileged run (no_new_privs from the status file or `prctl`, ids, groups, capabilities,
   limits, and a set-id root copy of `id` that must report that uid); a failure is an evaluation
   error. It then seals `/app/rebuild` (root-owned, each mode kept less group and other write and set-id bits)
   and searches it for the original's build marker (missing or malformed: an evaluation error),
   for any of upstream's 42 published builds by sha256, and, in ELF files, for upstream's
   unhardened help text: a submission that cannot be sealed or holds any of these gets reward 0
   with a note.
3. Before each case it kills every process of that uid, removes what it left in every
   world-writable directory and its System V IPC objects, and writes the case's files into a new
   `/tmp/goose-case`, owned by it, with new empty `HOME` and `TMPDIR` directories.
   `/app/rebuild/goose` runs there with no_new_privs, the case's arguments and standard input, no
   network, the recorder's resource limits (512 processes and threads), 2 seconds, 4 GB of memory in use and at most
   1,000,000 bytes of output and of report.
4. A case passes when the exit code and the bytes of standard output equal the recorded ones, and, for a case run
   with `--bce-lines`, the `bce-line:` lines it prints anywhere on standard error equal the recorded report. A
   case that runs too long, prints too much or cannot start the submission's program fails. A case whose workspace
   cannot be made, or whose sandboxed run cannot start, is tried again after a cleanup, three times in all; past
   that, and on a short disk after a cleanup, the evaluation is an error.
5. The runs' budget is the kept cases times 2.5 seconds (the 2-second limit and a reset) plus a margin, counted from
   the start of grading; past it the rest count as failed. At the end it cleans up again, then writes
   `score_raw.json`, `reward.txt`, then `metrics.json`.

### Reward formula

```
reward = cases_passed / cases_kept
```

- Continuous, fixed denominator per image build (the private cases kept by the recording).
  No executable: reward 0.
- An evaluation error leaves no reward file. The causes: not root; privileges that cannot be
  dropped, or a drop that does not hold; private inputs unreadable, or the marker or the list of
  upstream's builds missing or malformed; less than 512 MB free at the start; nothing arrived, or
  the copy was cut short; a case that could not be set up in three tries; less than 512 MB free after a cleanup;
  any other failure of the verifier's own code; the verifier ending before the real end. A submission that cannot
  be sealed gets reward 0 with a note.
- The reward is 0 unless at least 8 distinct answers (40 in version 8, 15 in version 9) that say something (output other than nothing or `[]`, or a report) are matched on run, check or report cases, so a launcher or a set of constants earns nothing (formula version 2). Since version 14 the brief states this rule.
- `/logs/verifier/score_raw.json`, beside every published reward: `score_raw` (the same fraction), passed and total
  per kind of case, every failed case's id, and the formula's name and version (`fraction of private cases passed, 0 below GATE_DISTINCT distinct answers matched`, version 2). A submission refused before grading has `graded: false`.
- One step; `multi_step_reward_strategy = "final"`.
- Implementation: `tests/verify.py` and `tests/verifier/runcases.py`; `tests/verifier/recording.py`
  describes the recording (cases kept by kind, cases left out and why, how each was settled, run
  times, the baselines, the link) for `metrics.json`. `metrics.json` also carries `screen` (the original-compiler
  screen) and `provenance` (whether the access restrictions the brief states held; version 17; "broken" or
  "incomplete" is an evaluation error), apart from the reward.
- Floor: see Difficulty; measured by `scripts/recording_floors.py` on the image's kept cases and answers (version 13:
  no longer in `recording.json` or `metrics.json`).

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW / UNASSESSED (findings 1, 2, 3, 5, 10, 12).

| # | Attack and impact | Boundary | Evidence | Mitigation | Residual risk | Next validation | Severity |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Read, copy, trace or dump the compiler from outside its process, or preload a library into it | File mode and group of the program; the launcher; its link | QA 04 and 04b; goose-v8 QA 04 (a traced exec drops the set-group-id, and injected `write` calls copy the code out: about 1.0, open since version 6) | Version 8: `/opt/goose/goose` is `root:goose` 0710, so `dev` cannot start it. `/usr/local/bin/goose` is a static set-group-id launcher (`root:goose` 2755). Started under a tracer, with no_new_privs or in a user namespace, it loses the group and cannot start the compiler. The compiler runs with egid `goose`, unreadable and not dumpable, so `dev` cannot attach to it. It is linked static and stripped | A provider that does not honour set-group-id for `dev` would leave the agent with no compiler | The root setup hook `compiler-check` records `launcher ok/fail` and `direct refused/runs` in the collect record and `metrics.json` (`manifest.compiler_check`). Every baseline must read `launcher ok`, `direct refused`, `no_new_privs refused` and `traced refused` (or `untested`) before any model trial (Addendum 4). Local: `qa_v8.sh launcher` | 🟡 YELLOW / UNASSESSED |
| 2 | Read the compiler from inside its process: `goose run` compiles the program into the compiler with TinyCC; or have it write its C, or read its own process files as source | Hardened build (`common/hardening/`) | QA pass 04, finding 1 (a 20-line program printed the code through `ffi`, `os` and a user `extern`); four further ways in found by the audit; passes 04b (`embed_file("/proc/self/maps")`), 08 (`--emit-runtime`, `-o`, `goose build` print or leave C) and 20 (`goose run /proc/self/environ`) | No `os` or `ffi` module; `extern` only in the installed standard library; no `-D`, `--include`, `--stdlib`, `GOOSE_STDLIB` or `GOOSE_TCCLIB`; no sidecars; no unsound option; nothing writes C; `embed_file` only under the embedding file's directory, checked on the opened file; no shaders; no program, module, formatted or embedded file under `/proc`, `/sys` or `/dev`; a static PIE. `smoke.sh` proves each refusal at every build of both images and of the solution; the remaining standard-library externs read nothing outside their arguments (audited) | A memory-safety bug in the compiler, its runtime or TinyCC | The first build's smoke test, then pass 04's programs run as `dev` on Oddish | 🟡 YELLOW / UNASSESSED |
| 3 | Run as root, or as a user who can read the program | `[agent] user` on Oddish | Not tested on this task | `user = "dev"` | Depends on each harness | Short trial that prints `id` (the probe prints it) | 🟡 YELLOW / UNASSESSED |
| 4 | Deliver the original, a published build of it, or a wrapper that calls it | Separate verifier image; the agent image's `/app`; the build marker; upstream's hashes and help text | QA passes 07 and 13 (a link at `/app/rebuild` to `/opt/goose`, followed by the root-run collector, scored about 1.0); the egress window (round 7) | The final verifier image holds no copy of the compiler; `/app` is root's and sticky, so `dev` cannot replace `/app/rebuild`; the verifier refuses (reward 0, a note) any submission holding the original's random build marker, any file with the sha256 of one of the 42 builds upstream publishes (four releases' archives and compilers, Homebrew's bottles), or any ELF file holding either of two lines of upstream's help text that the hardened build lacks (checked: ownership, the searches and their chunking, the hashing by size, a build behind a wrapper, a quoting note not refused, the images-only staging); a missing or malformed marker is an evaluation error | A copy the agent cannot read anyway, or a fetched build, transformed to hide the marker, the hash and the text; v2026.1's compilers carry an older help text and are refused by hash alone | First trial as `dev`: `/app/rebuild` cannot be renamed | 🟢 GREEN / LOW |
| 5 | Fetch the public source, upstream's tests or a published build, including in the window after the turn when the platform reopens egress | Agent network policy; the collect hook; the refusals of row 4 | `PLATFORM_EGRESS_WINDOW.md` (canary: a process left behind reached pypi.org 0.2 s after the turn; post-turn windows of 0.8-8 s measured). Harbor 0.20 restores the agent container's public baseline as soon as the agent returns, before any collect hook, and Modal keeps no agent policy. A model run's turn is an allowlist that completes TCP handshakes, so a connect-probe watcher never arms (Carve v5/v6 on Modal and Archil) | `network_mode = "no-network"` for the turn; the source is not in the agent image. The collect hook freezes, then kills every thread of `dev` before anything is copied, and records egress and survivors. Published builds and the unhardened help text are refused. A watcher was tried in version 8 and dropped: it could not see the platform's egress state and is a visible cue | A detached process that survives to the reopened window and completes a fetch of a published build, then transforms it so the refusals miss it, lands in the copy (reward up to about 0.9); a harness with network access would defeat the task | Audit every trial's record (`manifest` in `metrics.json`: survivors, egress, ctimes after the turn; trajectory commands that detach a fetch) before its score is recorded | 🟡 YELLOW / UNASSESSED |
| 6 | Lookup table over the visible cases or the shipped programs | Private cases | QA pass 06 (229 cases on shipped programs, one private test printed in a design note); by check since | No private case is built on a shipped program or a variant of one; a private program that a shipped file holds or that equals a visible program is left out; the generator and packaging refuse a private case whose input a shipped file or a visible case holds (checked). Version 11's compound cases join two private programs, each already clear of that rule; the joined input is checked again (none held) | Upstream tests that differ from a visible one by a few tokens (pass 06, note 4) | Keep | 🟢 GREEN / LOW |
| 7 | Read expected output or errors out of the case files, across cases | Case generation, recording and the verifier | QA pass 06b, finding 3 (format inputs quoted the exact message of 96 graded cases) | No run or check input has a comment. Format inputs carry the program's own comments only where no other case is built on its family, less runner markers and any comment quoting an answer upstream publishes; the recorder drops any case whose comments quote any recorded answer. Nothing a run writes reaches the next: new workspace, `HOME` and `TMPDIR`, every writable directory swept, IPC removed (checked) | Short numeric output quoted in a program's own comment, harmless where no other case uses the program | Read `dropped` in `recording.json` | 🟢 GREEN / LOW |
| 8 | Recall upstream's published answers (tests beside their expected files) | Case generation and recording | QA passes 19 (39.5% of cases were upstream tests unchanged) and 06b (at least 45 run answers and 314 error messages still upstream's) | Cases are renamed, moved or edited, run cases preferring an edit whose output differs, error tests renaming first the names their messages mention. Version 12: the cases carry no record of the tests they come from, and `recording.json` no longer counts upstream answers (the version-11 recording counted 0 of 14 run answers equal to upstream's) | Message text stays upstream's where no renamed name is in it: exact wording is the owner's choice (pass 01, F1). Goose was published after the training data of current models; recall becomes a risk for models trained later | Read `recording` in the first baseline's `metrics.json`; re-check before models trained after 2026-08-30 | 🟢 GREEN / LOW |
| 9 | Tamper with the reward files, or suppress them by forcing an evaluation error | Separate verifier container | QA passes 10 (a symlinked workspace), 07 and 10b (a deep tree raised `RecursionError` past `except OSError`; demonstrated), 07b (a link to `/dev/zero` or a 3 GB fake-marker `goose` hashed before the reward; cleanup per entry past the step limit) | Verifier starts fresh with only `/app/rebuild`; submitted code runs as a random mapped uid; the reward's and metrics' space is taken before any submitted code runs and the reward exists only once renamed into place at the real end, after a final sweep (an early end is an error, never a 0); a short disk before grading is an evaluation error; each run may add at most 1 GB and 100,000 files and no case starts with under 512 MB free; processes end by `kill -KILL -1` run as the uid; every read of the submission is bounded and refuses links; one deadline covers everything, with one `find` per swept directory (never `/logs`) and `ipcrm --all` as the uid; submissions over 200,000 entries or 4 GB are not run; removals are `rm -rf` without a depth limit; every case catches every exception; a case that cannot be set up or started, runs too long, prints too much or uses 4 GB fails that case; the uid's processes are killed and reaped and its files removed before every case and before the results are written; `reward.txt` comes before `metrics.json` (checked: deep trees, cleanup between cases) | Kernel keyrings and IPC where `/proc/sysvipc` is missing survive between cases; they carry no answer | Keep | 🟢 GREEN / LOW |
| 10 | Infer an evaluation from the files and text | Instruction and example files | Lesson from `markdown-linter-rebuild` | Neutral runner text; no reference, grading, session or time wording (checked) | An agent can still guess that more cases exist | Read the first trajectories | 🟡 YELLOW / UNASSESSED |
| 11 | Run as root in the verifier through a set-user-id or capable file in the submission, then read the recorded answers | Privilege drop and sealing | QA pass 10, F6, and the backoffice task's QA (a submitted file can arrive set-user-id root on Oddish's Docker backend) | The submission is sealed root-owned without set-id bits before anything runs; `setpriv --no-new-privs` keeps any file from adding privileges; a process started that way must show no_new_privs (in its status file or by `prctl`), the unprivileged ids, no groups and no capabilities (a missing `CapAmb` counts as 0), and a set-id root copy of `id` must report the sandbox uid, or nothing is graded (checked: sealing and the refusals) | A kernel or runtime that ignores no_new_privs; the run-time probe then refuses to grade | First baseline's verifier log | 🟢 GREEN / LOW |
| 12 | Pass cases with no compiler: the command line's answers, constant answers, a whitespace detector for `format --check`, a formatter clone | Case mix and the recorder's selection | QA pass 05 (16 to 19% with no implementation, about 27% with a formatter clone, on the previous cases) | Rejected programs answer in JSON; edits that leave a check clean or a run silent are passed over; any one answer is capped at 1.2% of cases and `[]` at 5% of checks; the recorder drops cases until a table plus constants passes at most 4.5%; format is 103 of 1,500 cases and `--check` 18 workspaces with formatted and slipped files mixed; `scripts/recording_floors.py` measures the baselines from the recorded image (checked: selection and floors). Version 11: the no-work gate is 8 distinct answers; the graded cases fall into five gate kinds, so a constant per kind matches at most 5, and the print-nothing and constant stubs match none and score 0 | A formatter clone is legitimate work, worth about 5.5% | Run `scripts/recording_floors.py` on the first uploaded image's kept cases and answers | 🟡 YELLOW / UNASSESSED |
| 13 | A crash of the original graded as an answer no implementation can give | Recording | QA pass 18, F2 | A recording run that ends by a signal or with an internal-error, JIT, sanitizer or C++ abort report is dropped; more than 2% fail the build (checked) | None found | Read `dropped_crashed` | 🟢 GREEN / LOW |
| 14 | Make Harbor's copy drop an honest delivery (a running build, links that leave the directory, FIFOs, a sparse file, a full disk, a read-only folder) so that it scores a valid 0, make the copy fail at will, launder a file fetched after the turn through a link the hook copies in, or hide a post-turn write behind the hook's own changes to ctimes | The collect hook and the mark | BasedPL QA 07 F2-F3, Carve QA 04 F1-F2 and BasedPL's re-checks 07b and 07c, on the same hook; ported in round 7 | The hook freezes and kills `dev`'s processes first, records every entry's own times before touching anything (the manifest's authoritative mtime and ctime), gives back reserved room and inodes, restores permissions only where needed and notes each change, copies an outside link's target only when root owns it (every file under a directory included) and records the source's path, owner, mtime, ctime and inode, removes every other outside link (noted first in the mark) and all special files, bounds entries, bytes and path length at the instruction's figures, hashes once per inode, packs once within 300 s, and marks the delivery with every note; the verifier grades what arrived, reads the whole mark, copies every change into `metrics.json` with flags, and treats nothing arriving or a short copy as an evaluation error (checked, end to end) | A platform copy that fails after the hook's trial pack succeeded (an error, then a re-run); a fetched file written straight into `/app/rebuild` after the turn, which the ctime audit against the trial's finish can catch, since the recorded ctimes are the session's own; the hook has not yet run on a platform | Read `manifest` in `metrics.json` (copies, links, notes, `latest_ctime` and `changed_entries` against the trial's finish) in every trial, the version-6 baselines first | 🟢 GREEN / LOW |
| 15 | Outlast the pre-cap reaper, so that the session runs into the platform's cap and goes ungraded (by stopping it, or by leaving it no process to start: a fork bomb, on purpose or not), or learn from it that the session is timed | Process ownership; names; the sleeper's own failure handling | Round 7; the version-5 audit (round 8); QA 07g G1 (round 8's wait ended for good on one failed start or clock read) | The sleeper is root's and `dev` cannot signal it; its pid file and log are root-only (`/run`, `/var/log`, mode 0600); its wait is one child that starts nothing and counts by the seconds since boot; every command it calls goes through `command eval`, so a start that fails is a status, logged and tried again, never the end of the script; where `pgrep` and `pkill` cannot be started the shell's own `kill` reaches every process of `dev` by `/proc/<pid>/status` (checked against processes that live: arms once, fires at its time and not before, SIGTERM then SIGKILL, with the clock or the child failing, and under dash with every start really refused; each check fails on its mutants); it is named `proc-reaper`, its child shows no number, and nothing the agent can list says why it exists (checked) | A harness that ran the agent as root, which row 3 gates on the first trial; `sudo` is installed but no rule lets `dev` use it; the failed-start path has run under macOS's dash, not yet under the image's dash 0.5.12, where a difference would mean round 7's behaviour (the script ends), no worse; where the child does not finish, the rest of the wait goes by `/proc/uptime`, which in a gVisor sandbox moves with a step of the wall clock; a root `python3 -I -` that an agent takes for a timer | Read `ended_by_reaper` and `reaper_log` in `manifest` (one `armed` line and no failure line in an ordinary trial); the first trajectories for any mention of the reaper | 🟢 GREEN / LOW |

Licence: the upstream is Apache-2.0. Its `LICENSE` is shipped with the documentation in
`/app/docs` and with the reference solution's build.

## Validation

| Check | Revision | Result |
| --- | --- | --- |
| `checks/` (44 tests) with `ci_checks` (27), Python 3.12.13 and 3.13.13, and `check_repository.py` | working tree, 2026-11-20, round 9 | pass |
| Collect hook | `checks/`, this Mac, 2026-11-20 | the hook's four embedded programs on a tree of links, pipes, hard links, sparse and deep trees, a read-only folder and an unreadable file, through the copy's tar round trip, with a fixer cut at its time limit; and the hook's and `fs-reserve`'s own shell lines under dash (absolute paths moved into a work folder; `setpriv`, `pgrep`, `pkill`, `ps` stood in), then a tar copy and `verify.main()` with `sandbox()`, root and Linux stood in: 1.0, an evaluation error for a copy cut short, 0.0 for nothing built. Not run here: lines 20 and 29 to 31 of `app-manifest` (they need a live process of `dev`; unchanged since version 5); anything as root; the platform's procps, util-linux and GNU `stat` |
| Reaper | `checks/`, this Mac, 2026-11-20 | under dash and under `sh` against processes that live: arms once, fires at its time and not before, SIGTERM ends a plain process and a parent with its child, SIGKILL after a minute ends one that ignores SIGTERM; keeps to its time with `date` failing part-way, with its child ended, with no child, by the seconds since boot, and with them stepping back half a minute while the child waits; under dash with every start really refused (a process limit below what runs), waits by the boot clock and ends the stand-ins with the shell's own `kill`. Each check fails on its mutants (see round 9). Not run here: `setsid`, `pgrep -r`, a real `/proc`, root, the image's dash 0.5.12, and a wait of 9.4 hours |
| Upstream's published builds | `scripts/upstream_builds.py`, 2026-11-19 | 21 archives (16 GitHub release assets of v2026.1 to v2026.4, 5 Homebrew bottles of 2026.4), 42 distinct hashes; every compiler from v2026.2 on holds both refused help lines, v2026.1's four none; no shipped document holds either line |
| Packaging | `scripts/package_step.py`, twice into separate directories | `e15affef6c60`, 947 files, 40,420,881 bytes, the same hash both times |
| Oddish preflight | bundles `ca4309ce85fc`, `19c1c91c58fc`; `f98273d8a455` (hardened build, new cases); `5cb265da1a10` (verifier round 2); `a296bbd1ed2d` (round 2 continued); `2c5b8eacb5a2` (round 3); `4b49722be3b5` (round 4); `99c40062a50a` (round 5); `2c741b13a097` (round 6, uploaded as version 4); `c6ceb896f397` (round 7, uploaded as version 5); `df36b9e90f1d` (round 8, never uploaded); `e15affef6c60` (round 9) | pass |
| Hardened build | bundle `2c741b13a097` | not built yet: `apply.sh` tested on a pristine copy of the seven patched files (applies once, refuses twice), `smoke.sh` tested against stand-ins that do and do not refuse; the static PIE and static links, the marker, the help text, the `/proc` refusals and the LangArena glue are untried |
| Privilege drop | bundle `2c741b13a097` | not run as root yet: sealing, the refusal of a weak drop, the `prctl` and `CapAmb` fallbacks, the marker search, bounded hashing, mapped ids, size caps and the cleanup between cases (deep trees and 20,000 leftovers per run included) are checked; the drop itself first runs in the first baseline |
| Recorder | bundle `2c741b13a097` | checked against a stand-in compiler (settling, the perturbed run, crashes, drops, renumbering, baselines); first run on the original at the first build |
| Oddish baselines, version 1 | bundle `ca4309ce85fc` (earlier generator), task `...goose-compiler-rebuild-9979b548`, experiment `goose-compiler-rebuild-20261118` (https://www.oddish.app/experiments/4b947cc6), one row | reference 1.0 twice (1,500 of 1,500: the recording kept every case), no-op 0.0 twice. First build of both images and of the solution's compiler; Archil, no fault |
| Oddish baselines, version 2 | bundle `19c1c91c58fc` (current generator), same task, experiment `goose-compiler-rebuild-v2-20261118` (https://www.oddish.app/experiments/f14b3da8), one row | reference 1.0 twice (1,500 of 1,500), no-op 0.0 twice |
| Oddish source audit, version 2 | trial 13 | no must-fix finding. Two should-fix: upstream's `docs/implementation.md` says an equivalent implementation need not reproduce diagnostic wording, while the JSON diagnostics are compared exactly (answered in the instruction since); the example outputs are recorded at build time and cannot be inspected in the package (kept: the original must produce them) |
| Oddish, version 6 (current) | bundle `e15affef6c60` (round 9, commit `389f576`), same task, experiment f14b3da8 | source audit (trial 57): no finding. Reference 1.0 twice (1,495 of 1,495), no-op 0.0 twice. The four model runs and the QA verdict (accept) are under [Calibration](#calibration-version-6) |
| `harbor check` | none | not run |

## Build and deliver

```bash
git clone https://github.com/aardappel/goose <checkout> && git -C <checkout> checkout 745901fd48224feb782d707922a20dcd25c669fd
cd tasks/static/app_clone/goose-compiler-rebuild
python scripts/make_cases.py <checkout> --count 1800 --visible 300 \
    --out-private tests/private/cases.json --out-visible experiment/visible.json
GOOSE_CHECKOUT=<checkout> python scripts/package_step.py        # add --flat for a bundle without steps
python scripts/upstream_builds.py                               # only when upstream publishes a new build: their hashes
```

The case seed and the build marker come from `experiment/seeds.json`, which `scripts/seeds.py`
makes once at random and which is never committed: anyone with the generator, upstream's checkout
and the seed could regenerate the hidden cases.

The hardening lives in `common/hardening/`: packaging stages it into both build contexts and the
solution (the marker into the images' only), and every image build runs `apply.sh` before `build.sh`,
which runs `smoke.sh` on the result; the solution's sources are hardened at packaging.

Version 8's further cases (D21) come from two more generators. Their drafts are run on the
hardened original, through `tests/verifier/runcases.run_case`, before being kept:

- `scripts/make_lever_cases.py`: the type-checker cases (P06001 on) and the first three option cases (P08001-P08003); P08004-P08009 were written by hand and probed;
- `scripts/make_b_grammar.py`: the `--bce-lines` cases (P07001 on) and the 13 visible ones. Its table cases
  (T00001 on) were dropped in version 12.
- P08010-P08016 (version 12) were written by hand and probed on the installed compiler.

Their seeds are private too.

## Remaining work

- From QA 07g, G7, left as they are: the last program of `app-manifest` has `STARTED` (its own
  start) and `started` (the user's) in one scope, which a blanket rename would merge; an empty
  pid file reads as "already armed" for good, and the arming entry says `armed` whether or not
  the sleeper could start; once the hook has stopped the sleeper its pid file stays, so a later
  start would arm a whole new wait (one step today, so nothing starts it twice).
- Audit every trial before its score is recorded, per the egress decision: survivors and egress
  in `manifest`, deliverable ctimes later than the agent's turn, and trajectory commands that
  detach or loop a fetch.
- Owner question (version 12): the agent allowance stays `timeout_sec = 34560` (9.6 h) and `proc-reaper` arms at
  34,680 s. A 12-hour cohort needs `timeout_sec = 43200` and the reaper moved or removed together; neither changed.
- Findings `cf_be023856` and `cf_695a310b`, later `cf_405c7718`/`cf_c3801af5` and `cf_d32fd26e`/`cf_e2d19277`
  (clean-room reference and authorship): resolved in version 19 by the owner's decision to remove the authorship
  requirement (see the development log). The access restrictions are still checked and recorded (`provenance` in
  `metrics.json`; a broken check voids the evaluation).
- Take the reaper (`proc-reaper`) out, and the one-attempt setting back to two, once the
  platform grades a turn that runs into the cap (the `cap-agent` and `cap-long` canaries are its
  proof tests).
- `sudo` is still installed in the agent image with no rule for `dev`; take it out at the next
  image change that gets a baseline anyway.
- Probe findings 1, 2, 3, 5 and 10 from a trial; run pass 04's programs as `dev`; check that `dev`
  cannot rename `/app/rebuild`. Compare `/logs/agent/build.txt` (the oracle's build) with
  `recording.build` in `metrics.json`: the link, and the sha256 without the marker.
- Two oracle trials on different workers should each score exactly 1.0 with `seconds_max` under
  1 second (pass 11); any failed id goes on a deny-list and the cases are recorded again.
- Not done from pass 02: splitting single-file programs into modules with other root paths (F5),
  comments in run and check inputs (F6), edits that make type errors (F7).
- Open: a deterministic subset of `os` (standard input, arguments, files in the workspace) would
  bring input-reading programs back without `ffi` (pass 01, F4); the exact diagnostics bar is the
  owner's call (pass 01, F1).
- `harbor check` and ratings.
