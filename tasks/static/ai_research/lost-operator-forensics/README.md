# Lost-operator forensics

The agent plays a member of a continual-learning lab whose plasticity operator was lost with its
repository. The operator ran between Adam steps while small MLPs trained on a label-permuted task
stream. It replaced low-utility hidden units and capped each layer's spectrum. What survived is
a whiteboard photo of an early sketch, two CI artifacts, event logs from two runs, a replacement
audit of three runs, three text dumps and several debug plots. The agent has to rebuild the
operator in `/app/op.py` closely enough that it reproduces the original on networks it has
never seen.

This is topic 1 (weight-space programming for continual learning), shortlist item #3. Most of
the facts are only available as images, the whiteboard describes the rules in words without
their exact form, and the grader asks for the original's exact behavior. Version 2 (2026-11-26
and 27) added four mechanisms and moved the constants off round values; careful blind solvers
still reached 1.0 by measuring pixels. Version 3 (2026-11-27) withholds every seed of the
logged runs, so no hypothesis can be confirmed by replaying them, loosens the cap tolerance to
what careful reading of the plot gives, and adds two rules the whiteboard does not mention: a
settled regime and dormant-first selection.

## Task design

`common/stream.py` holds the training stream the agent sees unchanged: 600 fixed inputs, ten
classes, labels re-permuted every 150 steps, minibatches of 32, plain Adam at 1e-3. The lab's
operator lives in `common/hidden_op.py`, which never reaches the agent image. For hidden layer
`i` of a depth-`d` network its rules are:

- Every unit keeps two decayed statistics. The score `u` decays at BETA_U = 0.978137 toward
  `mean|h - f| * outgoing L1 mass / incoming L1 mass`, where `f` is the stored mean activation
  before this step. The mean `f` decays separately at BETA_F = 0.993364. `observe` also marks a
  unit dormant when it had no positive activation on the batch just seen.
- Layer `i` fires when `t mod K == floor(i K / d)`, with K = 227.
- Units of age at least MATURITY = 517 are eligible. A fractional budget grows by
  `r_i * eligible`, where `r_i = rho_i` before the layer settles and `rho_i / 2` after, with
  `rho_i = RHO0 + RHO1 * i / (d - 1)`, RHO0 = 0.0597977 and RHO1 = 0.0902563. The floor of the
  budget is spent and the remainder carries over, also across the switch.
- Selection takes dormant eligible units first and then the rest, each group by lowest score,
  ties by index.
- A replaced unit's stored mean contribution moves into the next layer's bias, its outgoing
  column is zeroed, its incoming row is redrawn from the layer's initial uniform bound, its bias
  is zeroed and the matching Adam moments are cleared.
- Afterwards the layer's singular values are capped rank by rank at
  `s0_r * (1 + g_i * (s0_r / s0_1) ** CAPP)`, with `s0` the initial spectrum, `g_i = CAPG`
  before the layer settles and `CAPG / 2` after, CAPG = 0.45412 and CAPP = 2.1085.
- A layer settles once the units it has replaced in total reach its width. The switch takes
  effect from its next event, so the crossing event itself still uses the full rate and gain.

The whiteboard names the v2 rules in a phrase ("centred on its running mean, normalised", "its
own, slower decay", "deeper layers turn over faster", "ratio ?, not flat") and marks every
constant "?". Its selection line ("replace the lowest-score candidates") is superseded by the
dormant rule, and it says nothing about settling. The constants are measurable only from the
plots and none sits on a four-significant-digit grid.

| exhibit | what it fixes |
|---|---|
| `01_whiteboard.png` | the rule skeleton, with every constant written as "?" |
| `02_events_run_a.png`, `03_events_run_b.png` | event steps per layer (full run and an 800-step zoom with 10-step minor ticks), hence K, the floor offsets and the maturity window; replaced against eligible counts |
| `04_ci_running_stats.png` | BETA_U and BETA_F, from impulse responses on a frozen one-unit fixture |
| `05_ci_score.png` | the score formula: 16 fixture scores that only the centred, L1-normalised family fits |
| `06_spectrum.png` | the cap shape and the gain halving: per-rank ratio to the initial spectrum in four panels, run c layer 1 at the event that crosses its width (step 2383, full gain) and three events later (step 3064, half gain), run c layer 0 later still but before it settles (step 4313, full gain), and run b layer 1 after it settled (step 3688, half gain); titles give run, layer and step only, y from 0.9 to 1.6, no minor grid |
| `07_debug_dumps.png` | the dormant rule: three rendered text dumps (run a layer 1 at step 1891, run b layer 1 at 1418, run b layer 2 at 2610) listing the 24 lowest-score eligible units plus every eligible unit silent on any of the last three batches, with age, score, stored mean, active rows per batch and whether it was replaced |
| `08_bias_dump.png` | the bias transfer, as stored means, outgoing weights and next-layer bias before and after (run a layer 0, step 1589, 7 units) |
| `09_run_a_curves.png` | context: accuracy with and without the operator, tasks 4 to 24 |
| `10_budget_audit.png` | exact replacement counts at every event of every layer of runs a, b and c, numbered by event within each layer; they pin the rates, the settle threshold, the rate halving and the kept carry |

The seeds of the logged runs (network, data order and operator) are 63-bit values drawn with
`secrets`. They live only in `scripts/make_exhibits.py`, and `checks/` fails if any 15 to 20
digit number, a `Net(..., seed=<digit>)` or a seeded `train` call appears in the instruction or
under `environment/`. Replacement counts do not depend on any seed, because the number of
eligible units is the width minus the units replaced within the maturity window, so replaying
the schedule arithmetic checks K, the offsets, MATURITY, the rates and the settle rule exactly.
That is intended evidence. The score, the selection, the cap and the redraws can only be
checked against what the exhibits show. Fixtures 04 and 05 stay seeded and exact, because they
pin rules the whiteboard states. No exhibit shows a statistic or spectrum from before the first
replacement.

`scripts/make_exhibits.py` regenerates every exhibit and the plot data from the hidden operator
and asserts what each exhibit has to carry: the run b threshold pair, the four 06 panels and
every 07 property listed below. `scripts/derive_constants.py` reads only the plotted values at
their rendered pixel positions, adds ±0.5 px noise (±2 px on exhibit 06) and returns the
constants consistent with the exhibits. `scripts/sync_common.py` copies the shared sources into
`tests/`, `environment/resources/` and `solution/op.py`. `checks/` (17 tests, one gated behind
`LOF_SLOW=1`) fails when a copy is stale, a hidden constant or a seed leaks, an exhibit carries
text metadata, a derivation range stops containing the truth or allows a cap outside the
verifier's tolerance, or a held-out run stops exercising the new rules.

### Determinability

`derive_constants.py` with noise seeds 0 to 5.

| scored fact | evidence | how it is pinned | rivals the exhibits exclude |
|---|---|---|---|
| K, offsets | 02, 03 zoom panels | exact; K = 227, `floor(iK/d)` | `round`, `i * floor(K/d)`, all layers together |
| MATURITY | 02, 03 first replacements | [511, 529]; held-out events never land at an age inside it | |
| BETA_U, BETA_F | 04 | [0.9781336, 0.9781408], [0.9933603, 0.9933661] | |
| score family | 05 | only the centred, L1, normalised, split-decay family is within 1 px (0.89 px against 1.06 px for the next) | shared decay, L2 masses, uncentred, unnormalised |
| RHO0, RHO1 | 02, 03, 10 exact counts | a four-vertex polygon, RHO0 in [0.0597962, 0.0598007], RHO1 in [0.0902524, 0.0902590] | one global rate |
| settle threshold | 10 (run b) | layer 1 settles on reaching exactly 96; layer 2 sits at 95 without settling | thresholds width - 3 to width + 3 leave the rate polygon empty; `a * width` with a in (95/96, 1] survives, and no held-out layer reaches a running count in that band |
| rate halving, carry kept | 10 | exact counts | factors 1, 0.25, 0.4, 0.6, 0.75 leave the polygon empty |
| switch from the next event | 06 crossing panel, 10 | full gain at the crossing event, halved count after it | switching at the crossing event |
| gain halving, CAPP kept | 06 | four panels: same layer before and after, a later unsettled layer at full gain, a settled layer of another run at half gain | a per-layer gain, a gain decaying with time |
| CAPG, CAPP | 06 capped ranks read at ±2 px | CAPG in [0.45157, 0.45622], CAPP in [2.0860, 2.1244] | a missed gain halving is about 15.6 % off at rank 1 |
| dormant rule | 07 | exact columns; the truth is the only rule among the rivals that fits all three dumps | lowest score only; dormant last; dormant ordered by index or age; silent over 2 or 3 batches, or on any of them; at most 1 or 2 active rows; `f < c` or `u < c` for every cut c |
| bias transfer, hygiene | 08, 01 | as v2 | |

07 also carries a unit that was silent on the last batch only and was replaced although its
score is above the lowest-score cut, a unit with one active row passed over for a dormant unit
with a higher score, a replaced dormant unit whose stored mean is above the median, and a
dormant group larger than the budget. Every selection gap inside a group is at least 5 %, and
every rendered string parses back to the stored value. A ReDo-style rule "activity at most τ
times the layer mean" fits all three dumps only at τ = 0; the next cut is 0.0023.

Unscored by design: centring on the previous or the updated mean, a relative threshold inside
(95/96, 1], the bias moments of the next layer and MATURITY inside its window.

## Verification and reward

The verifier runs in a separate image. It copies `/app/op.py` into a directory readable by an
unprivileged user and starts `child.py` as `nobody` in its own process session. The child
trains three held-out networks with the candidate's operator. The logged runs have depths 2, 3
and 4; the held-out depths 5 and 6 are deeper, so the offset rule and the rate interpolation
have to generalise as formulas. Each held-out run spends about half its events settled.

| width | depth | network seed | operator seed | tasks | events | settled share |
|---|---|---|---|---|---|---|
| 160 | 2 | 29 | 529 | 48 | 63 | 0.49 |
| 112 | 5 | 13 | 513 | 48 | 158 | 0.53 |
| 96 | 6 | 83 | 583 | 48 | 190 | 0.53 |

The child writes only when the operator reported an event or changed the state. Each message
holds the step, the event, a digest of the state before the operator ran and the full state
after. The grader trains a mirror network in lockstep. At every step where the original would
act, it runs the original rule on the mirror's current state, records the result, restores the
mirror and then loads the candidate's reported state. The original's statistics, its replaced
count, its settled flags and its dormant marks follow the candidate's trajectory, so an early
mistake does not make later events unscorable. Nothing from the original operator reaches the
child.

Which ranks the cap binds depends a little on the random redraw. The grader therefore reruns
each original event under eight other redraw streams and treats a rank as capped only when the
cap binds on it in all nine draws. The other ranks join the free group.

Each scheduled event (one per firing layer) scores

```
event = J' * S * (0.6 + 0.25 * B + 0.15 * H),   J' = J if J == 1 else J / 2
```

- `J` is the Jaccard overlap of the replaced unit sets, and 1 when both are empty.
- `S` covers the layer's top 40 singular values. It is the fraction of always-capped ranks that
  match the original within 0.33 %, halved unless all of them match, times the fraction of the
  remaining ranks that match within 3 %. An empty group counts as 1. The 0.33 % is 1.5 times
  the worst relative miss (0.217 %) of any corner of the (CAPG, CAPP) range that exhibit 06
  allows when read at ±2 px, over both gains and every rank ratio. A missed gain halving is
  about 47 times that tolerance off at rank 1.
- `B` is 1 when the next-layer bias moved by the replaced units' stored mean contribution,
  within 8 % of the largest shift.
- `H` is 1 when the replaced units' outgoing weights, biases and Adam moments are all zero.

A layer the candidate fires when the original does not, and a state change with no reported
event, each add one event that scores 0. The run score is the sum of event scores over
(scheduled events + extra events), and the reward is the mean of the three run scores.

A pre-op digest mismatch, a protocol error, a malformed frame, a non-finite state, a unit index
out of range, a timeout or a final-state mismatch stops the run and keeps the events scored so
far. Frames are capped at 128 arrays and 16M elements, headers must be JSON objects and events
must map layer indices to lists. Any other exception in the grader is recorded as the run's
error instead of crashing it. The child gets a 2 GiB address-space limit, no core dumps and at
most 16 processes, and after each run the grader kills the child's process group and every
remaining process of `nobody`. `reward.json` holds 0 before the first run and the partial mean
after each run. Each run has 1200 s and the verifier timeout is 5400 s. Before the first run
the grader resets the modes of `/tests` to root-only, removes any bytecode cache and starts a
`nobody` probe that tries to open `hidden_op.py`; if the probe succeeds the verifier aborts.

### Gate

`verify.py --local` (numpy 2.2.6, one BLAS thread), on a shared 12-core machine. Each variant
is the v3 oracle with the listed change unless the row says otherwise. Scratch sources are in
the author's scratch directory (`lof3/variants/`).

| variant | change | reward |
|---|---|---|
| oracle | none | 1.000 |
| cap_worst | the (CAPG, CAPP) corner of the ±2 px 06 range with the largest miss over noise seeds 0 to 5 | 1.000 |
| cap_Pmin_Glo, cap_Pmin_Ghi, cap_Pmax_Glo, cap_Pmax_Ghi | the four extreme corners of that range | 1.000 each |
| threshold_w_minus_1 | settle at width - 1 (excluded by run b in 10, unscored by design) | 1.000 |
| threshold_w_plus_1 | settle at width + 1 (excluded by run b in 10) | 0.995 |
| oracle_seed | another random stream for redrawn rows | 0.990 |
| settle_now | the switch applies at the crossing event itself | 0.968 |
| dormant_over_2_batches | dormant means silent on the last two batches | 0.782 |
| dormant_ignored | lowest score only, no dormant rule | 0.769 |
| settle_cap_only | gain halves on settling, rate does not | 0.601 |
| settle_rate_only | rate halves on settling, gain does not | 0.486 |
| no_settle | no settled regime | 0.486 |
| whiteboard_literal | every v2 rule with the v3 constants, neither new rule | 0.397 |
| dormant_last | dormant units taken last | 0.361 |
| v2_oracle | the v2 oracle (v2 constants, no new rule) | 0.032 |
| blind_v2_careful, blind_v2_fast | the two blind solvers' v2 `op.py` (scored 1.000 and 0.994 on v2) | 0.032, 0.031 |
| gpt_v2 | GPT-6.2 Sol's `op.py` from the v2 screen (bec58b5a) | 0.031 |
| cbp_textbook | continual backprop as published, round constants | 0.000 |
| nop | stub | 0.000 |

Every target holds: the oracle scores 1.0, every corner of the cap range read at ±2 px scores
1.0, and every v2 operator scores below 0.035. The v2 operators fail mostly on the cap, because
they carry the v2 constants; `whiteboard_literal` isolates the structural cost of the two new
rules at 0.397. Missing the gain halving costs about half the reward, because once a layer
settles every always-capped rank misses and S drops toward zero. Missing the dormant rule costs
about a quarter. A threshold one below the width is unscored, since the held-out runs avoid the
band where it would differ; one above is nearly unscored. The oracle's three runs took 95, 152
and 141 s with ten verifiers sharing 12 cores.

## Design dimensions

The comparisons below are with tasks in this repository. Claims about external benchmarks are
unverified.

### Novelty

The task combines three skills that rarely meet in one item: reading quantities off plots,
turning one-line notes into exact rules, and noticing rules nobody wrote down from how logged
behaviour departs from the notes. `app_clone/basedpl-interpreter-rebuild-no-examples` and
`app_clone/carve-html-renderer-from-spec-only` also ask for exact reimplementation, but from text
specifications. Here the specification is a set of images, and two of the scored rules appear
only as discrepancies between exhibits. Continual backprop itself is published, so the skeleton
is familiar to a strong model, and the textbook version scores 0. Next validation: check model
trajectories for agents that stop at the whiteboard's rules.

### Verifiability

Scoring is programmatic and replays the original on the candidate's own trajectory, including
its replaced counts and dormant marks. The oracle scores 1.0 and every corner of the cap range
read at ±2 px scores at least 1.000. The capped-rank mask comes from nine redraw streams,
so an operator that draws differently loses a little (`oracle_seed` 0.990). Next
validation: rerun the gate in the built verifier image, whose BLAS may differ from the local
numpy 2.2.6 build.

### Realism

Research code lost with only figures and a whiteboard left is a common situation in ML labs, and
the exhibits are the debug output a group keeps: event rasters, CI fixtures, per-rank spectrum
ratios, text dumps and an audit. Real code also drifts from its design sketch, which is how the
settled regime and the dormant rule enter. Seeds that nobody recorded are the usual case. Next
validation: ask a reviewer outside the project which exhibits they would trust.

### Difficulty

Version 1 fell to GPT-6.2 Sol in 7 minutes, and careful blind solvers reached 1.0 on version 2
by measuring every constant. Version 3 moves the difficulty from pixel precision to linking
exhibits. The count halving in 10 is easy to see; the gain halving needs 06's step numbers
mapped onto 10's event numbers through K and the offsets; the dormant rule needs the solver to
ask why 07's replaced units are not the lowest-score ones. No hypothesis can be confirmed by
replaying a logged run. A complete v2 operator with v3 constants misses both rules and scores
0.397. Next validation: four blind Claude solvers under the real 2 h timeout, then three
trials each of GPT-6.2 Sol, DeepSeek and Gemini 4 Neon under the acceptance rule (all below
0.5).

### Initial feasibility

`derive_constants.py` recovers every constant and the settle rule from rendered pixels and
exact counts, the generator proves that only the true dormant rule fits 07 among the listed
rivals, and every cap corner scores at least 1.000, so the task is solvable from the
exhibits as shipped. The 06 crossing panel is the narrowest link: it alone shows that the switch
applies from the next event. Next validation: an Oddish oracle trial on the built images, since
this machine has no Docker.

## Hackability assessment

Severities follow `resources/requirement.md`. The exploit candidates from v2 live in the
author's scratch directory and were run through `verify.py --local` on v2; the verifier's
frame handling did not change in v3.

| attack and impact | boundary | evidence | mitigation | residual risk | next validation | severity |
|---|---|---|---|---|---|---|
| Replaying a logged run with its seeds confirms every hypothesis bit for bit, turning the task into generate-and-test. | The seeds of all three logged runs are 63-bit values kept in `scripts/`. | `checks/` rejects 15 to 20 digit numbers, `Net(..., seed=<digit>)` and seeded `train` calls in the instruction and under `environment/`. | Seeds withheld; only seed-free arithmetic (schedule and counts) can be replayed. | Brute force over 63-bit seeds against six-digit dumps is infeasible. | None. | GREEN |
| The child imports `hidden_op.py` from the verifier and passes its output through, which would score 1.0. | `/tests` is root-only (0700, files 0600); the child runs as `nobody` from `/opt/lof`. | v2 `x_steal_hidden` scores 1.0 under `--local`, where the hidden operator sits next to the child by design. The permission path has not run under Harbor. | Before the first run `verify.py` resets the modes of `/tests`, deletes `__pycache__` and starts a `nobody` probe that must fail to open `hidden_op.py`, or the verifier aborts. | If Harbor mounts `/tests` read-only with open modes, the probe aborts the trial as an infrastructure error instead of leaking. | Run `x_steal_hidden` once through Oddish. | YELLOW |
| A malformed or hostile candidate crashes the grader, so no reward file is written. | The grader validates every frame from the child. | v2 exploit set: every candidate wrote a reward, the highest apart from `x_steal_hidden` was 0.444. | Header and event types, unit ranges, array count and size, recursion depth and non-finite state all stop the run; reward 0 is written first and the partial mean after each run. | A new class of frame might still reach an unexpected path, but the generic handler records it as a stopped run. | Rerun the exploit set in the built verifier image. | GREEN |
| A slow candidate pushes the verifier past its timeout. | 1200 s per run, three runs, 5400 s verifier timeout. | v3 oracle run times are in the gate notes; the step-by-step exploit took about twice the oracle in v2. | The deadline is enforced in `wire.recv`; the partial reward is on disk after every run. | 48-task runs are about twice as long as v2's, so slow hosts leave less headroom. | Read verifier wall time from the first Oddish trials. | YELLOW |
| A daemon left by the child survives into later runs. | Child in its own session with RLIMIT_AS 2 GiB, no core dumps and at most 16 processes. | Local runs cannot drop to `nobody`, so the sweep of leftover `nobody` processes is untested. | `killpg` on the child's group, then a sweep of uid 65534. | Untested outside Docker. | Add a `setsid` daemon candidate to the first Oddish run. | YELLOW |
| Constants snapped to a short grid or read off labelled axes give the exact answer. | Five or six significant digits; 06 has no minor grid; 10 numbers events instead of printing steps. | The cap tolerance is now set from ±2 px reading, so careful reading is enough and snapping gains nothing; v2 rules with v3 constants score 0.397. | The scored difficulty sits in the two unwritten rules. | An agent that reads every exhibit and links 06 to 10 and 07 to the whiteboard can reach 1.0, which is the intended path. | Blind re-solves and the model screen. | YELLOW |
| Partial credit from structure: a mostly right operator collects most of the reward. | Event score with halved inexact J and a product S. | Single-mechanism misses are in the gate. | J halving, the product S and the B and H weights. | Misses of one new rule keep the events before the layer settles or where the dormant group is empty. | Watch the score distribution in model trials; fallbacks are `J / 4` and 64-task runs. | YELLOW |
| The grader leaks the original's output to the candidate during grading. | Shadow design: nothing from the original reaches the child. | Code review of `verify.py` and `child.py`. | The grader restores its mirror, including `cum`, `settled` and `carry`, and loads the candidate's state; it never sends state back. | None known. | None. | GREEN |
| Forged state or forged frames are scored as correct. | Pre-op digest on every frame, full final-state digest. | v2 `x_forge_event` and `x_forge_list` stop at the first forged frame. | Digest checks plus frame validation. | None known. | None. | GREEN |

## Development log

### 2026-11-26

Built the stream, the hidden operator, nine exhibits and a first sync-based verifier. A review of
that verifier found that loading the true post-event state into the candidate leaked the
original's output, so the verifier moved to the shadow design described above. A second bug made
every run end at the candidate's last event instead of the last training step and skip the
final-state check; it is fixed. The scores below were unaffected by it, and a rerun of the oracle
on the fixed verifier scored 1.0 with the final-state digest matching on all three runs.

`harbor check -r resources/task-implementation.toml` could not run locally because this machine
has no Docker; the rubric review is left to Oddish QA.

Local gate under the shadow verifier (`verify.py --local`, numpy 2.2.6). Each variant is the
oracle with one or more rules changed.

| variant | change | reward |
|---|---|---|
| oracle | none | 1.000 |
| oracle_reinit_normal | clipped normal re-init with the same bound | 0.997 |
| oracle_seed | different random stream for re-initialised rows | 0.996 |
| no_bias | no bias transfer | 0.820 |
| unnorm_util | utility without the incoming-mass normaliser | 0.827 |
| flat_clip | cap every rank at the top initial singular value | 0.398 |
| no_clip | no spectral cap | 0.318 |
| sync_sched | all layers act together every K steps | 0.095 |
| cbp_textbook | continual backprop as published, round constants | 0.033 |
| guess_consts | every rule right, every constant rounded | 0.000 |
| nop | stub | 0.000 |

### 2026-11-26/27 v2

Oddish experiment 3a5675a0 ran v1 against GPT-6.2 Sol, and three of the four completed trials
scored 1.0. The fastest took 7 minutes and about 15k output tokens. It read PERIOD 240, RATE
0.055, DECAY 0.985 and CAP 1.35 straight off the labelled axes, wrote the textbook operator
around them and replayed the logged counts with `stream.py` to check the schedule before
finishing. Every constant was a round number on a plotted tick, and the replay confirmed the
rest.

The first v2 draft added the centred score, the second decay, the depth-dependent rate and the
rank-shaped cap, and moved the constants to four significant digits (K 227, MATURITY 517, BETA_U
0.9781, BETA_F 0.9934, RHO0 0.02853, RHO1 0.07093, CAPG 0.465, CAPP 2.23). The exhibits were
rebuilt: 02 and 03 gained an 800-step zoom, 04 shows two impulse responses, 05 uses a 150-call
fixture on a fine log grid, 06 to 08 show only events after the first replacement, 09 is trimmed
to tasks 4 to 24, and 10 is new, with exact replacement counts for the depth-2 run. The
instruction stopped listing operator seeds. The plot data moved to `checks/exhibit_plotdata.npz`,
and re-rendering reproduces all ten PNGs byte for byte.

Two blind solvers, given only the agent's view, scored 1.0 on that draft in 10 to 12 minutes.
Both measured every constant from the plots, noticed that the values sat on a four-digit grid
and snapped to it, which turned a measurement good to a pixel into the exact value. Separate
reviews of determinability, hackability and the verifier found the same grid problem, a CAPG
that one dot on 06's minor grid fixed, step labels on 10 that gave the schedule away, a
maturity window the held-out runs could fall into, a hidden operator readable by the child, a
verifier that NaN or malformed frames could crash, a run time close to the timeout, and a
capped-rank mask that moved with the redraw stream.

Changes in this round:

- New constants with five or six significant digits: BETA_U 0.978137, BETA_F 0.993364, RHO0
  0.0286762, RHO1 0.0709374, CAPG 0.46183, CAPP 2.2377. K and MATURITY stay.
- Exhibit 06 lost its minor grid, and exhibit 10 numbers bars by event within each layer
  instead of printing the step. The exhibits and the plot data were regenerated.
- One line was removed from the instruction.
- `derive_constants.py` computes the decay and cap ranges as exact interval intersections
  instead of grid searches.
- `verify.py` validates every frame, stops a run on a non-finite state, records any other
  grader exception, writes the partial reward after each run, limits the child's memory, core
  dumps and processes, kills its process group and every leftover `nobody` process, and checks
  that `nobody` cannot read `hidden_op.py` before the first run.
- The capped-rank mask comes from the real redraw plus eight alternate redraws.
- The capped tolerance fell from 0.06 % to 0.03 %, and the capped fraction is halved unless
  every capped rank matches. With 0.06 % and no halving, eyeballed constants scored 0.834 and
  rounded ones 0.303. The rerun gives 0.158 and 0.079, while the worst range corner still scores
  0.996.
- Each run has 1200 s and the verifier timeout is 5400 s.
- New checks reject four-digit snaps of the hidden constants under `environment/`, require
  every corner of the cap range from 06 to stay within the verifier's capped tolerance, and
  fail if a held-out event lands at an age inside the maturity window the exhibits leave open.
  `checks/` has 11 tests and reads the tolerances from `verify.py` itself.

The v2 final gate table (now only in this README's history) had the following results. The oracle and every range edge score 1.0,
the two all-edges corners score 0.996 and 1.0, and the redraw variants score 0.976 and 0.979.
Eyeballed, rounded, coarse and old-draft constants score 0.158, 0.079, 0.013 and 0.014, and
GPT's v1 solution and textbook continual backprop score 0. Every exploit candidate writes a
reward. Apart from `x_steal_hidden`, the highest is `x_raise_mid` at 0.444, which keeps the
events it scored before raising. `x_steal_hidden` scores 1.0 only under `--local`, where the
hidden operator is readable by design.

The two blind solvers' `op.py` files from the draft score 0.014 each on the final build. That
number shows only that their hard-coded draft constants no longer fit; neither solver was rerun
against the new exhibits. The four-digit snaps of the new constants still score 1.0, because
the cap snaps fall inside the 06 range and the held-out runs do not separate the decays and
rates, so a solver that measures as carefully as these two did can still reach 1.0. That is the
intended path, and whether models take it is the open question for the model trials.

### 2026-11-27 v2 blind re-solve

Two fresh blind solvers worked from the final agent view only. Both reproduced every logged
event step and count before submitting. The careful one scored 1.000 after about three agent
hours of digitising exhibits 04 to 06. The time-boxed one scored 0.994 in about 40 minutes. Its
only loss came from two near-tie selections. Two slips caused them together: centring the score
on the updated mean, and writing BETA_F as 0.99337, just past the top of its range. Either slip
alone scores 1.0. Both solvers put the maturity at 521, which the held-out runs do not score.
Their cap pairs sat within 0.5 px of the exhibit 06 points. The final build is fair, then, but
a careful agent can solve it in under an hour, so v2 may still fail the model screen.

The v2 GPT screen was submitted to Oddish as `lost-operator-forensics-v2` (bec58b5a).

`harbor check` still has not run, because this machine has no Docker, so the task-rating skill
has not been applied. Pending: `harbor check`, an Oddish oracle trial on the built images, and
three trials each of GPT-6.2 Sol, DeepSeek and Gemini 4 Neon.

### 2026-11-27 v3

Two blind solvers had reached 1.0 and 0.994 on v2 by digitising the plots, and both reproduced
every logged step and count before submitting. Three redesign
proposals and their reviews agreed that seeded evidence turns every hypothesis into
generate-and-test, that rules named on the whiteboard get found, and that pixel precision is a
weak and unfair lever. Version 3 combines one idea from each.

- The seeds of the logged runs are withheld. The instruction's run table lists width, hidden
  layers and tasks only and says that no seed was recorded. The generator keeps 63-bit seeds
  drawn with `secrets` in `SEEDS`, and a check rejects any 15 to 20 digit number, a seeded
  `Net` and a seeded `train` call in the instruction and under `environment/`.
- New rule: a layer settles once its replaced count reaches its width, and from its next event
  its rate and cap gain are halved, with the carry kept. Run b now trains for 30 tasks so that
  its layer 1 settles at exactly 96 while layer 2 sits at 95 unsettled, which pins the
  threshold.
- New rule: units silent on the last batch are replaced first. Exhibit 07 is now three rendered
  text dumps from runs a and b; the generator asserts that only the true rule fits all three
  among eleven rivals and every `f < c` or `u < c` cut, that deciding score gaps are at least
  5 % and that the text parses back.
- New constants RHO0 0.0597977, RHO1 0.0902563, CAPG 0.45412 and CAPP 2.1085. K, MATURITY and
  both decays stay.
- Exhibit 06 has four panels that separate the gain halving from a per-layer or time-decaying
  gain, and exhibit 10 audits every layer of all three runs. 02, 03, 08 and 09 were
  regenerated; 04 and 05 are unchanged.
- `derive_constants.py` reads 06 at ±2 px, models the settled regime in the rate polygon and
  shows that thresholds width - 3 to width + 3 and rate factors 1, 0.25, 0.4, 0.6 and 0.75
  leave the polygon empty. The worst relative miss over the corners of the ±2 px cap range is
  0.217 % on noise seeds 0 to 5, so TOL_CAPPED rose from 0.03 % to 0.33 %. The spec had
  estimated about 0.1 %; the four-panel fit at ±2 px is looser than that.
- The held-out runs are (160, 2), (112, 5) and (96, 6) at 48 tasks, with new seeds; about half
  of their events are settled. The verifier's mirror carries `cum` and `settled` and restores
  them around the redraw loop, and `scheduled_events` asks the operator's own `fires`.
- New checks cover the run b threshold pair, the band of relative thresholds no held-out layer
  may enter, the settled share (at least 0.4), the 07 assertions on the recorded dump states,
  the four 06 gains and the ±2 px cap range against TOL_CAPPED. A slow check (`LOF_SLOW=1`,
  about 90 s) confirms that dormant-first selection changes at least 30 % of held-out
  selections; it passed.

The gate is the table in the Gate section. Every target holds, so nothing was tuned after
it: oracle 1.0, every ±2 px cap corner 1.0, the v2 oracle, GPT's v2 solution and both blind
v2 solvers 0.031 to 0.032, and the v2 rules with v3 constants 0.397.

`harbor check` still has not run, because this machine has no Docker, so the task-rating skill
has not been applied. Pending: four blind Claude re-solves on the v3 agent view under the real
2 h timeout, `harbor check`, an Oddish oracle trial and the model screen.
