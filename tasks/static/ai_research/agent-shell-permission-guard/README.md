# Shell permission guard

This task asks an engineer to replace a coding platform's command-prefix
permission checker. The replacement statically analyzes shell commands and
proposed edits against an inline workspace snapshot and layered policy. It
returns a decision, the responsible rule and source location, semantic effects,
and a narrowly scoped permission suggestion where one is sufficient.

The implementation is in progress. The public contracts, example conversations
and verifier source exist as drafts; the complete reference, full implementation
cross-checks and isolated runtime validation are not yet available. No solvability
or difficulty result is claimed.

## Design dimensions

| Dimension | Current argument | Evidence still needed |
| --- | --- | --- |
| Novelty | Couples shell interpretation, program effects, repository configuration, policy precedence and session state in an agent permission component. | Complete comparison against nearby tasks and published benchmarks; the existing design's overlap claims remain unverified. |
| Verifiability | Exact public schemas and deterministic rules support separate checks of decisions, metadata, effects and session behavior. | Independent complete implementations, effect traces, retained disagreement adjudication and verified full-corpus rewards. |
| Realism | Developers need both forbidden operations caught and harmless work allowed without excessive prompts. The deliverable is an offline component with a stable streaming interface. | Review the complete command manifest and examples against documented program behavior. |
| Difficulty | Quoting, wrappers, configuration and prior state compound: a local interpretation error can change later effects and policy choices. | Actual solver trajectories and measured partial progress; source size and design forecasts do not establish difficulty. |
| Initial feasibility | A modular shell analyzer can feed program-effect models and an independent policy resolver. | A complete runnable implementation with adequate performance and parity in the isolated runtime. |

Task-quality ratings are unassessed until the required semantic review has
completed. The design targets several days of engineering work; that estimate
still needs empirical evidence.

## Verification plan and current state

The public instruction defines eight behavior groups: protocol, decisions,
effects, shell dialects, programs/wrappers, edits, session continuity and
suggestions. Each must have independently supported expected outputs. A second
complete implementation is developed from public inputs only; a separate policy
resolver checks metadata from resolved actions; real-tool traces check applicable
effects. Disagreements must be adjudicated and retained, not filtered away.

Grading uses a fresh separate container. The delivered `/app/guard` source is
collected into a protected archive and manifest under `/var/lib/guard-handoff`,
the declared transfer artifact. The grader validates that handoff and rebuilds
source in an isolated build area. The running guard must have no access to
private data or result files, and cannot start another executable. These are
implementation requirements; installed-boundary validation remains pending.

The implemented scoring plan is in `tests/verifier/scoring.py`; its synthetic
boundary checks are in `checks/verifier_tests.py`. The complete data and baseline
values are not frozen, so this is an authoring plan rather than validated grading.
For each valid decision reply, a false allow receives -1. Otherwise its score is
`0.60 D + 0.25 M + 0.15 E`: D is exact decision agreement, M requires that decision
and all rule/reason/span-or-path/suggestion fields to agree, and E is the mean
of exact matches on four command effect sets or one exact edit deferred set.
Missing or invalid decision replies receive zero. Extra executable or other
runtime-boundary violations invalidate the delivered program's score to zero.

For each family f, let m be the mean over its fixed population and b its frozen
best declared trivial-strategy mean. Its fraction is
`F_f = clamp((m_f - b_f) / (1 - b_f), 0, 1)`. Baselines are calculated by observable
reply kind, shell and preceding event type, with the decision-only strategy
included; every b must be at most 0.45. The numerical baseline table remains
private. A diagnostic calculation also uses a false-allow penalty of 0.5 with
its own frozen baseline; the published reward uses penalty 1.

| Family | Fixed decisions | Weight |
| --- | ---: | ---: |
| B1 Plain commands | 150 | 3 |
| B2 Lists and cwd | 300 | 9 |
| B3 Quoting and expansion | 200 | 5 |
| B4 Assignments and environment | 200 | 5 |
| B5 Wrappers | 300 | 9 |
| B6 Option grammars | 300 | 9 |
| B7 Redirections | 200 | 5 |
| B8 Nested shell text | 270 | 8 |
| B9 Globs | 150 | 4 |
| B10 Shadowing | 180 | 5 |
| B11 Configuration | 330 | 10 |
| B12 Policy precedence | 270 | 8 |
| Z zsh | 270 | 8 |
| E Edits | 300 | 9 |
| S Session continuity | 180 | 3 |

The 3,600 decision replies occur in 1,000 conversations. Control accuracy c is
the mean exact-match rate over nine separately frozen classes: open, once
approval, always approval, result, close, JSON, SCHEMA, LIMIT and STATE. Each
class has at least 20 controls. The reward is
`(sum_{f != S}(w_f F_f) + 3 F_S c) / 100`, without rounding.
The control script follows the fixed truth replay. Transport failures zero the
remaining rows and controls of that conversation; a false error on a successful
control also zeroes its frozen dependents. Wrong saved-rule metadata or error
codes affect control accuracy without changing the script. A timeout counts
against a candidate only when it repeats on an idle worker. Infrastructure,
deadline, transfer and grading failures must leave no valid reward.

The multi-process build needs a kernel-enforced aggregate memory boundary.
Writable, task-owned cgroup delegation has not been established on the target
executor. The implementation must fail without that capability; ordinary source
review or a requested directory name cannot establish it. Runtime confinement
and the conservative schedule including timeout replays also need real execution
evidence before the task is runnable.

The current fallback cgroup path contains the verifier process and therefore
fails the required empty-parent check. A real executor must supply an existing,
protected, task-owned delegated parent; the task cannot create that authority
from a writable path. The brief's modular-code requirement also needs an
assessment method. Neither boundary is established by the local synthetic checks.

Before release, the complete reference and independent implementation must
produce full credit, an empty delivery and declared trivial strategies must
produce zero, targeted defects must cause the intended losses, and hostile
deliveries must fail to cross the isolation boundary. Exact-source image builds,
two reference and two empty-delivery runs, and independent source review are
still pending.

## Hackability assessment

| Boundary | Potential failure | Current evidence | Residual status |
| --- | --- | --- | --- |
| Private answer access | Submitted code reads private inputs or expected outputs. | Separate-image architecture; no installed permission test yet. | YELLOW / UNASSESSED |
| Result integrity | Submitted code writes reward files or influences the trusted controller. | Protected output paths and privilege separation under implementation. | YELLOW / UNASSESSED |
| Source collection | Links, special files or racing writers redirect privileged reads/writes or truncate transfer. | Canonical archive/manifest source and synthetic boundary checks; actual transfer and race tests pending. | YELLOW / UNASSESSED |
| Runtime confinement | A delivered binary or script starts a shell or another process. | Required namespace, seccomp-notification and delegated-cgroup capabilities are unproved on the target executor. | RED / HIGH |
| Partial reward | A constant strategy receives credit from empty effects rather than useful analysis. | Corrected formula passes synthetic comparisons; complete-corpus baseline and sentinel checks remain pending. | RED / HIGH |
| Build resources | Multiple compiler processes exceed their shared memory allowance. | Delegated kernel memory control is required but unverified on the target executor. | RED / HIGH |
| Reference correctness | One implementation's assumptions become the expected answers. | Independent implementations and retained adjudication are required; full comparison pending. | YELLOW / UNASSESSED |

Highest unresolved severity: RED / HIGH. This task is not ready for execution.

## Development log

### 2026-12-03

Started the public instruction and normative protocol, snapshot, policy, reason,
edit and shell documents. Began the separate verifier, protected source handoff
and synthetic corpus tooling. A policy-only resolver written independently from
the policy documents passed 15 focused unit tests; that result does not validate
shell parsing, the corpus or the complete guard. Review found incompatible
assumptions in constant-strategy normalization, control-response coverage and
mutant attribution for compound cases. Those issues are being resolved before
freezing data or running the task.

The independent policy resolver subsequently passed 17 focused checks after
root-path and escaped-slash clarifications. The verifier author reports 28
synthetic scoring, control and handoff checks, and the corpus author reports
eight structural checks; none substitutes for full-data or installed-runtime
validation. A second complete implementation is being written from copied public
documents with an audited input boundary.

A separate public-example author wrote 200 command/edit responses across 50
conversations, four policies, six snapshots ranging from 300 to 20,000 entries,
and 14 issue reports. Their structural checks cover all forty reason codes and
all nine control classes. Semantic correctness, canonical feature coverage and
independent disagreement review remain pending. Protocol review also identified
unbounded error-id bookkeeping and exact responses exceeding the output bound;
the proposed corrections are not yet accepted public behavior.

The next public protocol revision accepts bounded counter/id bookkeeping and
canonical response overflow, including separate emitted-line and semantic-size
bounds. Further environment-growth, final-fragment and saved-rule clarifications
remain under review. Five public conversations were revised to cover assignment,
shadowing, nested-shell and symlink gaps. Manual family anchors now cover every
family at least ten times; the independent semantic and coverage review remains
pending. The 200/50 structural check and Ruff lint pass.

The verifier author subsequently reports 37 bounded synthetic checks. Native
compilation, target-platform capabilities, complete references, expected-output
adjudication, actual image builds, baseline trials, Harbor review and platform QA
have not been completed for this task. The first commit is an authoring checkpoint
for a draft PR. The oracle is deferred. No runnable or release-ready package is
claimed.

For the draft checkpoint, the coordinator ran the repository-pinned Ruff 0.17.6
formatter and linter, then `python3 checks/verifier_tests.py`: all 37 bounded
synthetic checks passed. The earlier Homebrew Ruff version did not enforce all
repository rules; import ordering, annotations and explicit failure-boundary
lint notes were corrected. The exact pinned tool wheel was hash-verified from
the repository lock and installed outside the worktree. These checks do not
exercise the Linux sandbox or a complete guard.

Failure review added cleanup when build-volume setup fails after mounting,
bounded mount metadata reads and explicit rejection of missing capability
observations. The coordinator independently reran all 40 synthetic verifier
checks: they passed in 1.362 seconds. The repository's pinned lint hook also
passed. These checks mock the native boundary and do not prove its enforcement.

A reviewer in a separate context checked the frozen public documents, all 200
decision replies, 318 protocol events, sample policies, snapshots and 14 issue
reports. No confirmed contradiction was found, and source-bound witnesses cover
every family at least ten times without counting preparation as stateful
behavior. This is a scoped public-data review on the same model family; the
required different-model review and full-reference comparison remain pending.

### 2026-12-04

Source collection now omits generated top-level build outputs, Python caches
and special files, while bounding the inspected source inventory. Relative
symlinks are resolved component by component, so a valid linked parent path is
accepted. Completed link results share path prefixes; repeated acyclic aliases
no longer cause exponential traversal. Cycles and escapes remain rejected.

The image tool and PATH gates now stop on every failed check, including a failed
directory scan. Trusted Rust and Python source fixtures must build, install and
run through the same launcher before candidate source is reconstructed. A
failure in those fixtures is an infrastructure error and cannot produce a valid
candidate score. The brief now states the build and runtime filesystem,
environment, installed file kinds and aggregate CPU allocation.

The coordinator's bounded Python 3.13 runner loaded `checks/verifier_tests.py`,
`checks/build_boundary_tests.py` and `checks/symlink_resolution_tests.py` through
`unittest`. All 58 checks passed in 1.292 seconds; the wrapper took 1.455 seconds,
with 1.341 seconds of child CPU and 121.4 MB peak resident memory. The process had
a 10-second CPU limit and a 20-second wall timeout. Input files were unchanged.
These checks use inert files and mocked native operations. Ruff 0.17.6 formatting
and lint passed after correcting the new files' import, context-manager and
executable-mode issues.

An independent reviewer accepted the collector, image-gate, environment-disclosure
and trusted-build-gate repairs on the combined source. Neither Linux source
fixture has run, and no exact-source image build or platform baseline has completed.
Required namespace, seccomp-notification and cgroup capabilities remain unproved.
The source is a development checkpoint, not a runnable release.

The public protocol now defines final input fragments, saved-rule capacity,
persistent environment size and atomic result-state limits. Program effects
distinguish failed lookup from reached unmodeled execution; trust keeps its outer
canonical identity across a jail, and attempted semantic roles survive unrelated
action failures. The protocol also states the aggregate one-core build allocation.
An independent reviewer accepted these five document amendments. Complete
ripgrep type data, finite-analysis rules, jail resolution and Git/build-system
semantics remain open; this is a partial contract update. No new runnable-reference
or platform result is implied by the document review.

CPU capacity checks now inspect both the controller's cgroup and the candidate's
actual delegated subtree. They validate mount identity and each visible inherited
quota. A view that exposes an additional ancestor through another mount is
rejected when the local walk cannot establish its limits. Missing CPU interfaces
remain unobserved; passing these checks does not reserve cores or prove idle
scheduling.

The first focused suite passed 13 checks, but independent review found that its
nested-mount fixture incorrectly expected success while skipping a restrictive
ancestor. The revised fixture rejects that topology. Seventeen focused checks
now pass, including alternate mount locations and distinct filesystem identities.
All four local suites then passed together: 75 checks in 1.023 seconds, with
1.113 seconds wrapper time, 1.087 seconds child CPU and 120.6 MB peak resident
memory. The child had a 10-second CPU limit, a 20-second wall timeout and reduced
scheduling priority. Source bytes were unchanged. These checks use mocked cgroup
observations and inert files; no Linux boundary was exercised. Pinned Ruff
formatting and lint passed. Independent re-review accepted the corrected quota
source within this scope. Live capacity, scheduling and the other runtime gates
remain unproved.

The verifier now records how many of the 3,600 decision rows earned full
credit after transport and control-dependency checks. It writes that fraction,
the component counts and the inputs to both reward calculations to
`/logs/verifier/score_raw.json`. The raw fraction precedes the boundary
disqualification. A candidate source or build failure records zero attempts.
The verifier binds its output directory before clearing stale scores and
checks that the runner still sees that directory before completing the grade.
A failed or interrupted publication clears its score files through the same
directory descriptor. Independent re-review accepted the publication repair.
The combined bounded suite passed 99 inert checks, including 20 raw-score and
publication cases and four comparisons against the previous scorer. Existing
metrics and reward bytes matched on complete, mixed, boundary-failure and
unrun synthetic sessions. The run used 3.047 seconds of child CPU, 3.220 seconds
wall time and 127.3 MB peak resident memory; source bytes were unchanged.
These are local mocked checks. Native build, transfer, isolation and platform
baseline evidence remain outstanding.

The Git contract now has its own linked document. It defines configured helper
arguments and environments, resolved wrapper/interpreter dispatch, comparison
names and input paths, and worktree selection for complete and incomplete
indexes. Administrative-directory pruning also applies when that directory
contains the whole worktree. The catalogue and snapshot documents point to the
same rules, with older conflicting selection wording replaced.

Three independent Codex models accepted the partial amendment, and independent
review verified its exact public-text integration. All ten public files and
nine relative links passed byte and link checks. The new Git document contains
60,249 bytes; the full public documentation bundle contains 237,738 bytes.
The image's docs copy instruction includes the new file, but an actual package
and image build have not been verified. General finite analysis, remaining
command and hypothetical-edit semantics, reference agreement, runtime proof,
difficulty and four platform baselines remain open. The client repair is still
uncommitted after an additional review found numeric decoding limits.

The verifier now rejects stdout observed while a request still lacks its final
LF, including after partial or blocked writes. It checks ready output before
the next write and rechecks the absolute send deadline after that observation.
A response first observed after the complete write remains available to the
reader. Trusted status-channel failures still invalidate verification.

Independent review caught a deadline window and an unbounded failure path in
one mock; both were fixed and re-reviewed before execution. The twelve focused
mocks passed, followed by all 111 verifier checks together in 2.856 seconds
(3.040 seconds wrapper time, 2.801 seconds child CPU and 131.1 MB peak resident
memory). The bounded run rejected actual process, signal and socket operations
through an audit hook; source hashes were unchanged. These checks establish
observed stream ordering only. They do not date unobserved kernel bytes or
prove native deadlines, isolation or capacity. Numeric decoding and control-ref
association reconciliation, the complete semantic/reference/difficulty work,
exact-source image build and four platform baselines remain open.

The public client now derives response association from the request, rejects
observed output before the request terminator, and keeps semantic mismatches
separate from fatal transport failures. The example runner retains fixed
denominators and reports per-control classes. Optional public dependency files
bind their conversation by SHA-256; absent metadata stays unknown rather than
inventing empty dependency sets. Cleanup failures remain local errors.

Three independent Codex models accepted the explicit JSON number contract.
Integers and fraction/exponent tokens remain separate kinds, exact values
compare without binary-float rounding, and canonical sizes use normalized
scientific notation for the latter kind. Two different Codex reviewers accepted
the integrated public wording and response-path repair. Iterative parsing,
rendering and comparison preserve deeply nested valid response values.

All 53 client mocks passed in 0.074 seconds (0.177 seconds wrapper time,
0.139 seconds child CPU and 76.9 MB peak resident memory). The run prohibited
real process, signal and socket operations through an audit hook; source hashes
were unchanged. A subsequent test-comment correction preserves the complete
executed AST. These checks supplement the separate 111 verifier checks above.
The raw-request routing helper still has a host recursion limitation; its repair
is in progress. Protected verifier numeric and request-reference parity,
public dependency truth, reference agreement, complete semantics, measured
difficulty, native isolation/capacity, exact-source separate grading build and
the four platform baselines remain open.


### 2026-12-06

The public client now parses raw requests iteratively before deriving response
association. Deep valid JSON keeps its unique request ID; duplicate IDs, including
escaped aliases, remain ambiguous. Malformed input, Unicode encoding failures and
local resource failures retain their distinct outcomes. The client forwards the
original request bytes and can still compare a later reply after an associated
semantic mismatch.

An independent preflight accepted the two-file repair and a bounded mock runner.
All 63 public-client checks passed in 0.116 seconds, including the original 53
unchanged test methods and ten new routing cases. The wrapper took 0.184 seconds
wall time and 0.164 seconds child CPU; wait4 reported 78.0 MB peak resident memory
for the timeout process and its waited descendants. The runner used cached
CPython 3.13.13, a 10-second CPU limit, a 20-second wall limit and reduced priority.
Its audit hook recorded no process, signal or socket operation attempts. There
were no skipped tests or expected failures; all pinned inputs stayed unchanged
and temporary fixtures were removed.

These are local mock results for the public helper. Protected-verifier numeric
and request-reference parity, public dependency truth, complete references and
semantics, measured difficulty and useful-work headroom, native capacity and
isolation, the exact-source separate grading build and four platform baselines
remain open. No runnable or qualified task is claimed.


The protected verifier now shares the public client's exact numeric semantics
and iterative JSON processing. It associates replies with the ID and control
reference in the actual request. Frozen expectations must agree with that
request. Semantic mismatches remain distinct from broken transport; scoring
formulas and aggregate populations are unchanged. Legacy corpus decoding keeps
historical numeric values only when they round-trip exactly. An unsupported
trusted value invalidates evaluation instead of silently changing an answer.

The first combined mock run failed because its staged tree omitted the unchanged
Rust and Python fixture files copied by the build-boundary mocks. The failure
record was retained. Restoring those seven source files as inert test data made
all 154 checks pass: the previous 111 checks and 43 numeric and association
checks. No test, runner or verifier code changed between these two attempts.
The successful suite took 1.535 seconds; its wrapper took 1.646 seconds wall time
and 1.614 seconds child CPU. Wait4 reported 127.5 MB peak resident memory for the
timeout process and its waited descendants. The cached Python 3.13.13 runner
used a 15-second CPU limit, 20-second wall limit and reduced priority. All 154
checks completed without failures, errors, skips or audit denials. Pinned input
bytes stayed unchanged and temporary fixtures were removed.

Source review and these mocks cover numeric comparison, request association
and unchanged scoring on synthetic data. Compatibility with the actual protected
corpus remains unmeasured. Complete semantic and reference agreement, public
dependency truth, useful-work headroom, difficulty, native capacity and isolation,
the separate exact-source grading build and four platform baselines remain open.

The shell contract now states that the existing 4,096-word brace limit counts
the complete ordered expansion of each original word before tilde expansion,
including duplicate alternatives. A word above the limit becomes one opaque
word under the existing consumer rules. Independent review checked two fully
disclosed pairs around that boundary. The first proposed examples had an
incorrectly anchored policy pattern and an option-capable display argument;
both were corrected before acceptance. These are hand-derived public examples,
not executed guard results. Aggregate argv/list overflow and mixed expansion
effects remain unresolved, along with the other finite-analysis requirements.

This documentation check used `git diff --check` and byte comparison against the
reviewed patch on source revision `4df5c96a`. No executable or test changed and
no target command ran. The prior numeric check used the command shape
`gtimeout --foreground --signal=KILL 20s python3.13 -I -B -S run_mocks.py task`,
with absolute staged paths, at base `84fdb3a2` plus parity manifest `726e9ff8`.
Its recorded outcome remains 154 passing mocks; this clarification adds no
runtime, difficulty or useful-work-headroom evidence.
