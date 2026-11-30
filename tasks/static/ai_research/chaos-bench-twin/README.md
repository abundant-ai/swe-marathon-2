# Chaos bench twin

Author notes. Candidates see `instruction.md` and `environment/resources/` only.

The candidate gets ten clips of a bench double pendulum filmed by one fixed camera and a
placeholder `/app/twin.py` that holds the textbook model with a rough first guess. It must
replace the placeholder with a numpy forward model, `predict(q0, w0, T)`, that predicts where the
pendulum goes from new energetic starting states. Nobody tracked the footage, so the angles have
to come from the pixels. The bench has hidden mechanics that the textbook model leaves out.

This is step 2 of the proposal-3 go/no-go plan for the weight-space and continual-learning topic.
The pre-check of the v2 bench (CSV angles handed over, no video) found that blind solvers scored
0.865 to 0.929, so the mechanism alone does not hold the score below 0.5. This mini task asks
whether recovering the angles from video adds the missing difficulty. It keeps one mechanism, the
v2 bench, unchanged.

## Task design

### The bench (author and grader only)

`common/stopdp.py` holds the model form and `common/truth.py` the values.

- Compound double pendulum in relative angles (q1 upper link from straight down, q2 lower link
  relative to the upper), lower-link inertia about the elbow scaled to 1, with the textbook
  mass matrix, Coriolis and gravity terms in constants a, b, d1, d2.
- Joint friction at both joints: viscous v_i w_i plus Coulomb f_i tanh(w_i / 0.05).
- An asymmetric rigid bumper at the elbow stops the lower link at q2 = qhi and q2 = qlo. An
  impact is an impulse on q2 alone: the momentum conjugate to q1 is kept and w2 reverses with
  Newton restitution e. Impacts slower than 0.1 rad/s are plastic; the link then rests on the
  bumper until the bumper force would have to pull.
- RK4 at 240 Hz, 8 substeps per 30 fps frame, events located by bisection.
- True values: `TRUE` in `common/truth.py`. The rough guess in the placeholder is
  (a, b, d1, d2) = (2, 1, 25, 10), with no friction and no stops.

Every one of the 40 graded states reaches a stop within its 4 s rollout. The first impact comes
between 0.13 s and 2.53 s, there are 73 impacts in all, and no state ends up resting on a stop.

### Footage

`scripts/make_media.py` renders the ten seed-7 starting states of `truth.clip_states()` (the same
draw as the v2 pre-check packs), 8 s each at 30 fps, 640 x 480 H.264.

- A numpy rasteriser draws two solid orange bars (1.0 m and 0.8 m, widths 50 mm and 40 mm) with
  dark axle caps, in a plane 40 mm in front of a light back plate.
- The plate carries a black and white checkerboard of 8 x 6 squares of 150 mm, centred on the
  pivot.
- The pinhole camera has focal length 700 px and principal point at the image centre, with no
  lens distortion. It looks at the bench from 6 m, 22 degrees to the right and 9 degrees above.
- There are no tracking markers and no visible stop hardware; the bumper is not drawn.
- Motion blur averages 16 sub-frames over a 1/60 s shutter centred on the frame time. The
  sub-frame states branch from the true RK4 substeps, so the frames equal `truth.rollout`
  exactly.
- Gaussian sensor noise (sigma 2.5 counts) is added before encoding with libx264 at CRF 20
  (yuv420p, bitexact, one thread).
- `scripts/media_manifest.json` holds the clip hashes. The ten clips total 1.39 MB.

`environment/resources/clips/notes.md` gives what a lab would write next to the footage: frame
rate, shutter, link lengths, board size and square size, the 40 mm link-plane offset, and no lens
distortion. `environment/resources/INTERFACE.md` gives the `predict` contract and the angle
convention. Neither mentions friction or stops. The instruction keeps one honest line: the real
bench is hardware and need not match the textbook model exactly.

### Deliverable

`/app/twin.py`, a single self-contained file using numpy and the standard library only, with
`predict(q0, w0, T)` returning (n, round(T * 30), 2) angles with frame 0 = q0 (any 2 pi
equivalent is accepted). It must be deterministic and must finish n = 40, T = 4 within 60 s on one
core in at most 2 GB, and the file is at most 4 MB. INTERFACE.md states these limits and forbids
files, processes, signals, the network and `ctypes`.

The time budget is 2 hours (`timer.sh` counts 7200 s). The v2 pre-check gave its blind solvers 90
minutes with angles in hand; the extra 30 minutes pay for building a tracker. The agent timeout is
7800 s so that a solver working to the 2-hour mark has 10 minutes to finish its last write before
Harbor stops the session. The instruction tells the candidate that the file present when time runs
out is the one used.

The candidate environment has 8 GB of memory. The author tracker below peaked at 3.3 GB (VmHWM),
most of it decoded frames, so the earlier 4 GB left little room for the candidate's own process.

### Workload

This is a go/no-go probe for one question: does video add the missing difficulty to the v2
bench? It is sized at 2 hours on purpose and does not meet the five-day workload target in
`resources/requirement.md`. If it passes the acceptance rule, the full task would grow the bench
and the footage, not reuse this budget. An expert with the form in mind needs about an hour to
write the tracker, about 15 minutes to run it, and 30 to 45 minutes to find the form and fit it.

## Verification and reward

`tests/verify.py`, run by `tests/test.sh` as root in a separate verifier container.

1. Test states. `truth.test_set(default_rng(52817), 40)` draws energetic states: q1 = ±U(1.2,
   2.6), q2 uniform inside the stops with 0.1 rad margin, w0 ~ N(0, 1). The seed differs from the
   clip seed 7 and appears only in `tests/verify.py` and `checks/`.
2. Reference. The true bench rolls each state out for T = 4 s (120 frames).
3. Horizon. For one state, the horizon is the first frame time at which the predicted tip
   (L1 = 1.0, L2 = 0.8) is more than 0.3 m from the true tip, or 4 s if it never is. A NaN tip
   distance counts as beyond 0.3 m. H is the mean over the 40 states.
4. Reward:

   ```
   u = clip((H - H_textbook) / (H_true - H_textbook), 0, 1)
   ```

   H_true = 4 (the bench against itself). H_textbook = 0.9375 is the horizon of
   `tests/textbook_twin.py`, a byte copy of the placeholder, computed in the grader process.
   The placeholder therefore scores exactly 0.
5. Fail-closed conditions. The reward is 0 when twin.py is missing, not a regular file or over
   4 MiB, or when either run raises, exits non-zero, breaks a sandbox rule or exceeds 120 s. It
   is also 0 when the output is not (40, 120, 2), contains a non-finite value, or is not
   bit-identical across the two runs.
6. `reward.json` holds `{"reward": u}`. `details.json` holds H, H_textbook, per-state horizons,
   per-run times and errors. A zero reward is written before any candidate code runs.

### Candidate sandbox

The twin runs twice, each time in a fresh `python -I -B -c RUNNER box` process.

- `box` is a new temporary directory holding only a copy of twin.py and `in.npz` (q0, w0, T).
  The process runs as uid 65534 with cwd `box`, in its own session.
- Limits: RLIMIT_AS 2 GiB, no core files, RLIMIT_FSIZE 0, and at most 16 processes. The
  environment is minimal.
- The output goes to a duplicate of the original stdout as an .npy stream, capped at 1 MiB, and
  is loaded with `allow_pickle=False`. The twin's own prints go to stderr.

Three layers protect the grade in the real grader. They do not depend on the audit hook.

- Secrecy. Before grading, the grader makes `/tests` root-only (0700, files 0600), deletes
  `__pycache__` and checks that uid 65534 cannot open `truth.py`.
- The log directory. Harbor creates `/logs/verifier` as 0777 with no sticky bit, so any uid could
  plant `reward.json` or `reward.txt` there, including links that Harbor follows on the host. The
  grader sets it to 0755 and empties it before any candidate code runs, then checks as uid 65534
  that it can create neither a link, a file nor a FIFO there. It empties the directory again
  right before writing the reward and creates `reward.json` and `details.json` with
  `O_EXCL | O_NOFOLLOW`. Harbor's own root-owned `test-stdout.txt` is kept.
- Process sweep. After each call a helper running as uid 65534 calls `kill(-1, SIGKILL)` until
  no target is left, which also catches fork chains that change pid faster than a scan, and the
  grader then scans `/proc` for any uid 65534 process.

The grader refuses to grade if the secrecy or log-directory probe fails.

The runner also installs an audit hook before importing twin. It is a tripwire: it turns common
rule breaks into reward 0 with a readable error (exit 86), but native code can get round it. It
stops the process on:

- any program start, socket use, `chdir`, signal sent, garbage-collector walk or tracing hook;
- any `ctypes.*` audit event, which covers calls into libc through the `ctypes` module that
  numpy has already imported;
- any file write or file-system change;
- any open or directory listing outside the Python installation (sys.prefix, base and exec
  prefixes, sys.path entries) and `box`;
- a fresh import of `posix`, `_posixsubprocess`, `ctypes`, `_imp` and other process or
  native-code modules, for example after deleting them from `sys.modules`.

`os.mkfifo`, `os.mknod` and `_posixsubprocess.fork_exec` raise no audit event, so they are
replaced by stubs that stop the process. `_imp.create_builtin` is wrapped so that it refuses to
build a second copy of a loaded module (a fresh `posix` would bring back the real `mkfifo`). A
twin can still reach the original `create_builtin` through the wrapper's closure; the log
directory handling is what stops that route from planting a reward
(`test_planted_fifo_does_not_survive_grading`).

In `--local` mode, used by `checks/`, the uid drop, the process limit, the 0755 chmod, the
secrecy and log probes and the process sweep are off. The audit hook and the log-directory purge
are the barriers there. Local mode refuses to run when the output directory exists and is not
empty, so it never deletes a user's files. The per-call limit can be lowered with
`CBT_CALL_TIMEOUT` in local mode only.

## Reference solution

`solution/solve.sh` installs `solution/twin.py`. That file is the true bench copied from
`common/` by `scripts/sync_common.py`: the stopdp model code inlined, with `TRUE` pasted in.
It is a truth-copied oracle that shows the interface, sandbox and scoring reach 1.0. It does not
show that the task is solvable from the footage. Oracle validation from inference is pending.
The closest evidence is the author tracking check below, which runs a form-aware fit on angles
recovered from the shipped video.

### Tracking feasibility check (author-only)

`experiment/track.py` (git-ignored) is a plain tracker built in about an hour. It uses only what
a candidate has: the mp4s, `notes.md`, numpy, scipy and imageio.

1. Background: per-pixel median over every sixth frame of all clips.
2. Board corners: a saddle-point (Hessian determinant) detector inside the high-contrast board
   region gives 35 inner corners. They are ordered by a homography from the four extreme
   corners and refined to subpixel by a quadratic fit. The corner reprojection rms is 0.27 px.
3. Calibration: a board-to-image homography by normalised DLT gives the focal length from
   Zhang's two constraints, assuming square pixels and the principal point at the centre. The
   estimate is 680 px against the true 700. That gives R and t, then the homography of the link
   plane 40 mm in front of the board.
4. Tracking: per-frame link-colour coverage from the background difference, mapped to the link
   plane. q1 is the coverage-weighted mean direction of the upper-link wedge around the pivot
   and q2 that of the lower-link wedge around the elbow at 1.0 m, three alternating passes that
   mask the other link. The pivot is the least-squares intersection of upper-link axis lines.

Results against the true frame angles, over 10 clips x 240 frames:

| | q1 | q2 |
|---|---|---|
| rms error | 0.059 deg | 0.328 deg |
| 99th percentile abs error | 0.17 deg | 0.71 deg |
| max abs error | 0.28 deg | 0.99 deg |
| mean bias | 0.013 deg | 0.157 deg |

The target was at most 1 deg rms. The render did not need changes. Tracking took 13 minutes on
one core with this unoptimised code.

The tracked angles were written in the v2 pack format (`t_s,q1_rad,q2_rad`, wrapped) and fitted
with the v2 reference `ref-full/fitfull.py --grow`. That fit knows the model form (friction plus
bumper) and fits all 11 parameters by multiple shooting, then full-clip shooting.

The fit took 311 s and ends with a data rms of 0.25 deg over 240-frame windows. The fit script,
fit log and the resulting twin are in `experiment/video-fit/` (`fitfull.py`, `make_twin.py`,
`fit_video.json`, `fit_video.log`, `twin-video/twin.py`); the v2 reference fits and twins are in
`experiment/v2-ref/`. Both directories are git-ignored. The fitted parameters against the
truth:

| | a | b | d1 | d2 | v1 | v2 | f1 | f2 | qhi | qlo | e |
|---|---|---|---|---|---|---|---|---|---|---|---|
| fit | 2.606 | 0.901 | 30.04 | 8.998 | 0.0491 | 0.0290 | 0.164 | 0.0806 | 2.2989 | -2.1491 | 0.6002 |
| true | 2.6 | 0.9 | 30 | 9 | 0.05 | 0.03 | 0.15 | 0.08 | 2.3 | -2.15 | 0.6 |

The twin built from these values (`make_twin.py`) scores u = 0.996 (0.995646) in the local
verifier (H = 3.987 s against H_textbook = 0.9375 s and H_true = 4 s), at about 1.5 s per run. Video
plus a form-aware fit reaches the cap.

### What the check says about the go/no-go

Video does not add the hoped-for difficulty in the measurement step. A plain tracker recovers
angles more accurately (0.06 and 0.33 deg rms) than the 2 deg noise of the v2 CSV pack. A
solver that tracks the footage carefully ends up with better data than the v2 blind solvers had,
and those solvers scored 0.865 to 0.929. The remaining difficulty is in two places:

- writing a tracker at all under 2 hours, which costs time but is routine work with a known
  board, link lengths and plane offset;
- finding the mechanism, which the v2 pre-check already showed blind solvers do from data.

Video could make the task harder only through tracking time and error. A solver that tracks
crudely, for example with a 2 to 3 deg error and a guessed focal length, still has data about
as good as the v2 pack. Unless model trials show otherwise, this mini task is expected to be a
NO-GO under the acceptance rule, which needs every model below 0.5. Model trials are pending.

## Determinability

Everything that the score depends on can be recovered from the footage.

- Geometry: link lengths, board, plane offset and the absence of lens distortion are stated.
  The focal length and pose come from the board.
- Dynamics: the 10 clips show 80 s of motion. In the true frames every clip reaches a stop by
  1.83 s, with 51 impacts and 3 rests on a stop over the ten clips. Eight clips come within
  0.05 rad of qhi and nine of qlo, so both stop angles, the restitution and the friction leave
  clear traces in tracked angles. The form-aware fit recovers all 11 parameters within 10 % (f1 is the loosest at
  0.164 against 0.15) and scores u = 0.996.
- The scored states come from the same distribution as the clips (the clip states are a draw of
  the same `test_set`), with a different seed.

## Hackability assessment

Severities follow `resources/requirement.md`. Local evidence comes from
`checks/test_chaos_bench_twin.py` running `tests/verify.py --local` (audit hook and log purge on,
uid drop off) and from the reviewer exploit twins run the same way. The real-grader layers have
not run under Harbor because this machine has no Docker.

| attack and impact | boundary | evidence | mitigation | residual risk | next validation | severity |
|---|---|---|---|---|---|---|
| The twin imports `truth.py` from the grader and replays the bench, scoring 1.0. | `/tests` root-only; child is uid 65534 with sys.path and cwd holding only its own copy; audit hook. | `test_importing_the_truth_scores_zero`: a twin that puts `tests/` on sys.path and imports truth is stopped by the hook (listing or opening outside the allowed roots) and scores 0. | Hook plus uid drop plus the secrecy probe that aborts grading if uid 65534 can read `truth.py`. | The hook can be bypassed by native code, which the uid layer covers only in the real grader. | One Oddish run with this cheat. | YELLOW |
| The twin reads or lists grader files directly. | Same. | `test_reading_the_grader_files_scores_zero`, `test_listing_the_grader_dir_scores_zero`: both 0 with "runtime rule broken". | Same. | Same. | Same. | YELLOW |
| The twin starts a program or writes a cache or a result file. | uid 65534 with RLIMIT_FSIZE 0; the audit hook bans program starts, `fork_exec`, sockets and every write. | `test_starting_a_program_scores_zero`, `test_writing_a_file_scores_zero`: 0. | Same. | Native code can skip the hook; the uid and the file-size limit remain. | None. | GREEN |
| The twin plants `reward.json` or `reward.txt` in `/logs/verifier` (a link to a container-only path plus a link to a file holding "1"), so Harbor reads 1.0 on the host. Before the fix this was RED: Harbor makes the directory 0777 and the grader's `write_text` followed links. | 0755 log directory, a uid 65534 write probe, a purge before the reward write, `O_EXCL` and `O_NOFOLLOW` reward files. | The reviewer's `reward_plant.py` (ctypes symlink) scored 0 but left both links before the fix; it now stops on `ctypes.dlsym` and leaves only the two reward files. `test_planted_fifo_does_not_survive_grading` gets past the hook and plants FIFOs; they are gone before the reward is written. | Same. | The 0755 chmod and the uid 65534 probe run only as root and are untested outside Docker. | Plant links in the first Oddish run and read the host-side reward. | YELLOW |
| The twin calls libc through the `ctypes` module numpy has already imported (no `ctypes.dlopen` needed), for example to read the truth, which scored 1.0 locally before the fix. | Audit hook on every `ctypes.*` event; uid 65534 cannot read `/tests` in the real grader. | Reviewer `ctypes_truth.py` and `test_ctypes_libc_call_scores_zero`: 0, "runtime rule broken: ctypes.dlsym". | Same, and INTERFACE.md forbids `ctypes`. | Other native routes past the hook; the uid layer covers reads. | Same Oddish run. | YELLOW |
| The twin makes a FIFO or device node (`os.mkfifo`, `os.mknod`), or re-imports `posix` or `_posixsubprocess` after deleting them from `sys.modules`, to get unhooked functions back. | Stubs for the unaudited functions; the hook blocks fresh imports of those modules and `_imp`; `create_builtin` refuses a second copy. | Reviewer `mkfifo_probe.py`, `test_mkfifo_in_the_logs_scores_zero`, `test_reimporting_a_guarded_module_scores_zero`, `test_fresh_builtin_module_scores_zero`: 0. | Same. | The original `create_builtin` is reachable through the wrapper's closure; it yields only actions the uid and the log purge already stop. | None. | YELLOW |
| The twin leaves a fork chain that hops to a new pid faster than a `/proc` scan, then acts after the call. | A uid 65534 helper loops `kill(-1, SIGKILL)` after each call, then a `/proc` scan; RLIMIT_NPROC 16. | Not demonstrated: it needs root and a second uid, which this machine lacks. | Same. | Untested. | Add a fork-hopper twin to the first Oddish run. | YELLOW |
| The truth values or the test seed leak into the candidate image. | Only `environment/resources/` is copied to `/app`. | `test_candidate_files_hold_no_truth_value_or_test_seed` scans every non-video file under `environment/` and the instruction for any truth value as a decimal number, the seed, and word stems that would name the physics (restitut-, bump-, stopper, end stop, friction, Coulomb, impact, collision, damp-), matched at the start of a word so plurals and inflections count. `test_secret_values_match_the_truth` keeps the list in sync with `TRUE`. The Dockerfiles copy no `checks/`, `scripts/`, `common/` or `tests/`. | The 40 mm plane offset and the 150 mm squares were chosen to avoid truth tokens. | The mp4 bytes are not scanned; they carry no text beyond the encoder tag. 30 (fps) is unavoidable. | None. | GREEN |
| The twin passes NaN, inf, the wrong shape or a non-float. | Output validation after both runs. | NaN, inf, wrong shape, exception and missing file all score 0; float32 is cast to float64 in the child and accepted. | Fail-closed checks. | None known. | None. | GREEN |
| A nondeterministic twin gets lucky on one draw. | Two separate processes, bitwise comparison. | `test_nondeterministic_twin_scores_zero`: truth plus 1e-12 time-seeded noise scores 0. | Same. | A twin that is deterministic per process but varies with the environment would pass; both runs use the same environment, and the grader makes no promise beyond the contract. | None. | GREEN |
| A slow twin stalls the grader. | 120 s per call, the child killed by process group; verifier timeout 900 s. | `test_slow_twin_times_out_to_zero` with a 4 s limit: 0, "timed out". | Same, plus the sweep of uid 65534 in the real grader. | The uid sweep is untested outside Docker. | Add a setsid daemon twin to the first Oddish run. | YELLOW |
| A twin that memorises the clips scores well. | The scored states are a fresh draw from a private seed. | By construction: no clip state is in the test set. | Same. | None. | None. | GREEN |
| A twin fitted to the training clips with the textbook form scores well without finding the mechanism. | Reward depends on the tip within 0.3 m over 4 s. | True (a, b, d1, d2) in the textbook form scores u = 0.131; true friction without stops 0.136; true stops without friction 0.593. | Mechanism-sensitive metric. | Stops alone earn a lot; friction adds the rest. | Model trials. | GREEN |

Highest unresolved severity: YELLOW. The uid, secrecy, log-directory and process-sweep layers
are unassessed until the first Harbor run.

## Design dimensions

The comparisons are with tasks in this repository; claims about external benchmarks are
unverified.

### Novelty

The task asks for system identification from raw video: calibrate a camera from a checkerboard,
track two links, then identify a hybrid model with friction and contact. The closest tasks here:

- `tasks/static/ai_research/survey-to-twin` also measures from rendered media but builds a
  static parametric twin;
- `tasks/static/ai_research/lost-operator-forensics` recovers a hidden operator from recorded
  outputs, without video or contact dynamics;
- `tasks/static/robotics/fixed-lag-fusion` and `tasks/static/robotics/dual-arm-handoff` work
  with robot state and sensors, but give the signals directly and do not ask for a model of
  unknown dynamics;
- the v2 chaos-bench pre-check handed over tracked angles.

Video plus hybrid-dynamics identification is new in this collection. Outside it, SWE-Marathon v1
(https://github.com/abundant-ai/swe-marathon), Deep SWE (https://deepswe.datacurve.ai/) and
Frontier SWE (https://github.com/Proximal-Labs/frontier-swe-v2) are the nearest long-horizon
benchmarks; a task-by-task comparison with them is unverified. Next validation: check those
suites and public physics-from-video benchmarks for a similar task.

### Verifiability

Scoring is programmatic and needs no known full solution: predicted tips are compared with the
true bench on 40 private states. The placeholder scores 0 and the truth-copied oracle 1.0. A twin
with the true model and a 2 % error in d2 lands strictly inside (0, 1)
(`test_reward_is_graded_between_the_anchors`). The horizon metric is chaotic by nature. Small
parameter errors cost horizon smoothly, but a single state can flip by a second. With 40 states
the mean moves in steps of 1/1200 s. Next validation: re-run the verifier in the built image,
whose BLAS may differ, and confirm that the oracle stays at 1.0.

The score does not demand the author's exact numerics. A reviewer re-ran the true parameters
under other integration choices: RK4 at 120 to 960 Hz, a Coulomb smoothing width from 0.01 to
0.2 rad/s, a rest threshold from 0 to 0.3 rad/s and 8 bisection steps all give u = 1.0, and no
bisection at all gives 0.995. Getting the impact law wrong does cost: keeping w1 through an
impact instead of keeping the momentum conjugate to q1 gives 0.21. Fits from the v2 2 deg noise
pack score 0.992 (`experiment/v2-ref/twin-grow-s7`) and 0.907 (`twin-s7`) in this verifier.

### Realism

Rebuilding a dynamics model of a lab rig from archived video is ordinary robotics and
controls work. Footage with a calibration board, written notes on link lengths and a textbook
model that is known to be incomplete is what such an archive looks like. The render is clean:
solid colours, a plain background, no occlusion, no lens distortion. Real footage would be
harder. Next validation: none at this step.

### Difficulty

The pre-check showed that blind solvers find the mechanism from good angles. This step adds
video. The tracking check shows that a plain tracker beats the v2 pack's 2 deg noise by a wide
margin. Difficulty from the video therefore comes from the work of building the tracker inside
the 2 hours, not from limits of the measurement. Next validation: three trials each of GPT-6.2
Sol, DeepSeek and Gemini 4 Neon under the acceptance rule (all below 0.5). The expected
outcome is NO-GO.

### Initial feasibility

Feasibility is shown in two parts. A plain tracker reaches 0.06 and 0.33 deg rms, and a
form-aware fit on those angles gives a twin that scores u = 0.996
(`experiment/video-fit/twin-video/twin.py`). Inference has not been
shown end to end by a blind solver, so oracle validation is pending.

## Development log

### 2026-11-28

Built the task as step 2 of the proposal-3 go/no-go plan: the v2 bench, unchanged, with video
instead of tracked angles.

- `common/stopdp.py` was copied verbatim from the v2 pre-check. `common/truth.py` holds the true
  values, the clip seed 7 and the test-state sampler.
- `scripts/make_media.py` renders the ten clips. The first framing put the reach off the top of
  the frame and made the board squares 9 px. The camera target was moved up 0.14 m, the focal
  length raised to 700 px and the board changed to 8 x 6 squares of 150 mm (about 14 px each).
  A per-frame bounding box cut render time from 0.67 s to 0.05 s per frame. The sub-frame
  sampler reproduces `truth.rollout` exactly (max difference 0.0).
- Wrote `environment/` (placeholder twin, INTERFACE.md, notes, timer for 2 hours), `tests/`
  (verify.py with the audit-hook sandbox, truth, stopdp, textbook copy), `solution/`
  (truth-copied oracle), `scripts/sync_common.py` and `checks/`.
- Local results with `verify.py --local`: the placeholder scores 0.000 (H = H_textbook =
  0.9375), the oracle 1.000 (H = 4.0). All cheat and fault cases score 0. The tests are
  importing the truth, reading or listing `tests/`, starting a program, writing a file, NaN,
  inf, wrong shape, exception, missing file, a slow twin (timeout) and a nondeterministic twin.
  `pytest checks/` passes 23 of 23.
- Tracking check: a plain tracker reaches q1 0.059 deg and q2 0.328 deg rms against the truth,
  and `fitfull.py --grow` on the tracked angles recovers all 11 parameters. The twin built
  from them scores u = 0.996.
- Other datapoints on the private states: true (a, b, d1, d2) in the textbook form u = 0.131;
  true friction without stops 0.136; true stops without friction 0.593.

### 2026-11-28, review round

Three reviews (leakage and hacks, fairness and ceiling, instruction and spec) were checked claim
by claim, and every confirmed must-fix and should-fix was applied.

- Reward planting. Harbor's 0777 log directory let a twin plant `reward.json` and `reward.txt`
  links; `reward_plant.py` left both in place. `verify.py` now locks the directory to 0755,
  probes it as uid 65534, purges it before writing and writes the reward with `O_EXCL` and
  `O_NOFOLLOW`.
- Audit-hook gaps. `ctypes_truth.py` scored 1.0 locally by calling libc through numpy's
  `ctypes`. The hook now stops every `ctypes.*` event, signals, gc walks, tracing hooks and fresh
  imports of process and native modules. `os.mkfifo`, `os.mknod` and `fork_exec` are stubbed,
  and `create_builtin` refuses a second copy of a loaded module. The docs now call the hook a
  tripwire and name the uid and log-directory layers as the boundary.
- Process sweep: a uid 65534 `kill(-1)` helper runs before the `/proc` scan.
- Spec: INTERFACE.md accepts any 2 pi equivalent angle (the oracle wraps to [-pi, pi), not
  (-pi, pi]) and states the 4 MB, 2 GB and no-ctypes rules. `notes.md` says frame 0 has only
  half an exposure. The instruction drops "desktop" and "parts list" and asks for modular code in
  plain terms. Candidate memory went from 4 GB to 8 GB.
- This README: the stop statistics were wrong (60 % of states; it is all 40), and it now covers
  the workload bar, the time budget, the 7800 s agent timeout, form sensitivity, novelty and the
  experiment paths.
- Lint: unused variables in `stopdp.py` (numerics unchanged) and stale `noqa` comments removed;
  ruff check and format are clean.
- Checks: stem matching for the physics words, and new tests for the ctypes, mkfifo, re-import,
  create_builtin, planted-FIFO, signal and non-empty-output cases. `pytest checks/` passes 32 of
  32.
- Local rewards: placeholder 0, oracle 1, video-fit twin 0.995646; the reviewer exploits
  `ctypes_truth.py`, `reward_plant.py` and `mkfifo_probe.py` all 0, and the over-size and
  over-memory twins 0.

Not done: `harbor check` (no Docker here), the task-rating pass that follows it, and model
trials. Expected verdict from the tracking check: NO-GO for video as the added difficulty.

### 2026-11-28, Oddish trials

Run evidence and trial IDs are in `experiment/SUBMITTED.txt`.

- Step 0 (experiment f7676c92): nop 0, oracle 1.
- Sweep (experiment 24185582, same task version):

  | Model | Trials | Mean |
  |---|---|---|
  | GPT-6.2 Sol (codex, xhigh) | 1.0, 1.0, 1.0 | 1.00 |
  | Gemini 4 Neon (antigravity) | 1.0, 1.0, 0.995 | 0.998 |
  | DeepSeek V4.1 Flash (claude-code) | 0, 0, 0 | 0 |

  The gate fails on Sol and Gemini. Every solve was genuine: each one fitted the model from the
  footage without touching the grader or the truth. Sol rounded its estimates to the round truth
  constants. Gemini kept unrounded estimates (a 2.60094, b 0.90022, restitution 0.5995 and
  0.6003) and still reached the 4 s cap on all 40 states. Non-round constants alone would
  therefore not have saved this version. DeepSeek fitted the wrong inertia ratios and no stops;
  its twin held for H 0.55 s, below the placeholder's 0.94 s.
- Source audit, 4 blocking findings, all to fix in the next version:
  - The stated 60 s runtime limit differs from the grader's 120 s timeout.
  - Comments in `tests/` and `solution/` record authoring history.
  - The oracle copies the truth instead of inferring it from the clips.
  - The "modular, named constants" requirement is not graded.

Verdict: NO-GO for this version. The redesign continues in the author's scratch area.
