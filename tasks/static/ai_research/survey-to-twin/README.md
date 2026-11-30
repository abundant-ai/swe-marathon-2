# Survey to twin

The agent plays a kitchen refitter whose client's kitchen-dining room was fitted by a small
cabinet maker that has since closed. Drawings, catalogue and cutting lists are gone. What is left
is a survey: photos of the maker's old showroom stock, five clips of fronts being opened, a site
survey of the client's room and an earlier job on another maker's table. The agent has to write a
parametric twin of the maker's seven ranges in `/app/twin` that builds units at sizes nobody
photographed, plus a placed scene of the client's room built from those families.

This is topic 2 (image to 3D world), the Survey-to-Twin task. It is hard in two ways at once.
Every size, opening limit and rule threshold of the maker is only in photos and video, with
printed check mats and cards as the only scale references and no camera poses, and the grader
builds units at hidden sizes chosen so that a trade-standard guess and the maker's real rule disagree.

## Task design

`common/maker.py` is the closed maker. It never reaches the agent image. It has seven families
(`base_cabinet`, `wall_cabinet`, `tall_cabinet`, `worktop`, `table`, `chair`, `shelf_bookcase`),
each with three size parameters, and every hidden value lives in one class. Version 2
(2026-11-27) redrew every value by hand, each at least three tolerances away from its v1 value,
its textbook value and the text-prior majority guess:

- shared construction constants: carcass panel 29 mm, fronts 28 mm, plinth 0.068 m set back
  0.123 m, bar handles 0.252 m long placed by four family-specific offsets;
- joint limits: base doors 121 deg, wall doors 148 deg, tall doors 86 deg, flaps 99 deg on a
  bottom hinge, drawers running out 0.86 of the carcass depth, single doors hinged on the
  viewer's right;
- thirteen rule switches that change how a unit is built with its size, for example two base
  doors from a width of 0.685 m, a top drawer from a height of 0.812 m, stacked tall doors above
  2.262 m and a worktop seam from 2.818 m;
- bookcase shelves at a pitch of 0.293 m, a fixed upper-door height on stacked tall units, and
  non-round leg, rail, slat and top sections for the tables and chairs.

Two baseline twins set the prior that the reward subtracts. `common/textbook.py` subclasses the
maker with round catalogue values (18 mm panels, plinth 0.10 m set back 0.05 m, 0.16 m bars,
110 deg doors, 0.75 drawer travel, switches at 0.60, 0.75, 1.20 and so on). It is the twin a
model would write from general knowledge. `common/structure.py` keeps those catalogue sizes but
copies the maker's 13 switches and hinge side, which is what a twin gets from reading only which
unit has which layout. Neither ships anywhere. `scripts/sync_common.py` builds both from
`common/` in a scratch directory when `make_truth.py` grades them, and their scores go into
`truth.json` as `prior_floor`. (v11 shipped them in `tests/`, and a white-box attacker copied the
maker's builders out of them.)

`common/scenes.py` defines the showroom, the clips, the client's room and the earlier-job table,
and `scripts/make_media.py` renders all of it with a numpy ray caster (supersampled, with blur,
noise, a principal-point offset and JPEG). Every still carries the EXIF block the survey app
writes, and every clip the container tags it writes. `scripts/media_manifest.json` lists every
survey file with its sha256, so a re-render that changes nothing can be detected and skipped.

| exhibit | what it fixes |
|---|---|
| `units/` (30 showroom units, 5 or 6 handheld photos each, one or two of them close-ups) and `units.md` (family and photo count per folder, the check mat and card, the clip list, no sizes) | panel, plinth, handle and front layout per family; for each of the 13 rules one unit stands 15 to 25 mm on each side of the threshold, and each family keeps a decoy pair at a similar spacing where nothing switches, so a bracket is found only by measuring units to about 8 mm |
| the check mat (12 x 9 squares of 50 mm) and check card (8 x 6 squares of 25 mm), both described in `units.md` | the only scale references; a mat lies flat in front of each unit for its wide photos and is in view in every clip, a card is in every close-up, and five mats lie in the client's room |
| `clips/` (5 videos: one base door, two wall fronts, one tall door, one drawer on a shallow base; each file is named by unit folder and the front that moves) | the opening limits of doors and flaps, each held for at least 12 frames, and the drawer travel at two depths, which separates a ratio from a fixed run-out |
| `kitchen/` (22 photos, `plan.png`, `notes.md`) | the 20 placed units of the client's room against the floor datum; the plan is not to scale, gives only the lengths of walls A and B, draws the B corner at 90 deg where it is 94 deg and draws the datum cross away from where it is taped, and the floor boards give direction but no scale |
| `exif.json` | per photo and clip the focal length in pixels, the 35 mm equivalent rounded to a whole mm, the image size and the principal point, and nothing else; camera poses and scale have to come from the mats and cards and multi-view fitting |
| EXIF in each JPEG, tags in each clip | what the survey app wrote: make and model (one phone per survey: Samsung SM-S911B in the showroom, SM-S908B in the client's room, Pixel 6 on the earlier job), the app as `Software`, local date and time with a +01:00 offset (one session per survey, rising with the photo number), exposure, ISO, f-number, the lens focal length, a digital zoom ratio and the 35 mm equivalent, which matches `exif.json`; no GPS, no pose, no size. Each clip carries a `creation_time` inside its unit's photo session, the `VideoHandle` handler and the `mp42` brand, and no encoder notes |
| `earlier_job/` (a bedside table by another maker that we twinned on an earlier job: 2 photos, `cameras.json` with intrinsics and the positions (to 0.1 mm) and world-from-camera rotations that job worked out, `unit.json`, `parts.json`, `joints.json`) | the output formats and a calibrated piece to test a measuring method on; its construction belongs to that other maker |

`scripts/sync_common.py` writes the shared CLI (`twin_pkg/__init__.py`, `__main__.py`) into the
placeholder and the reference twin template, the placeholder's `_impl.py`, and
`tests/signatures.py`. The reference solution's `_maker.py` and `_impl.py` are written by hand
and nothing else of `common/` reaches `solution/`. Its `prior_packages()` assembles the two
baseline twins (the CLI, the builders of `common/maker.py` without the renderer adapter, and
each baseline's own module), and `write_priors()` writes them only to a scratch directory, for
`make_truth.py` and `checks/`. A leftover `tests/textbook_twin` or `tests/structure_twin` makes
it exit 1.
`scripts/make_truth.py` writes `tests/truth.json`
and refuses a constant within three tolerances of its textbook or v1 value, a hidden vector inside
a rule bracket or more than 15 mm outside it, and a bookcase within 30 mm of a shelf-count step.
`scripts/audit_visibility.py` (run by `make_media.py --check` and by `checks/`) projects the
features behind every ledger fact and every kitchen parameter through the private cameras and
checks they are visible in enough views at enough pixels per tolerance. `checks/` fails when a
copy, the truth file or the media manifest is stale, when a maker constant, rule switch or kitchen
size appears in candidate-visible text, when the survey states a unit size or a camera pose, when
the structure twin leaks out of the grader, when a constant's error at 1.5 tolerances fails any
ledger fact other than its own, or when an error at 0.5 tolerances costs the maker's own twin anything.

## Verification and reward

The verifier runs in a separate image. It copies `/app/twin` into a scratch directory and runs
every CLI call (`describe`, `family`, `build`) in a fresh process as uid 65534 with a time limit
and resource limits. An audit hook goes in before the package is imported and ends the process
(exit 86, "runtime rule broken") when the package starts a program (`subprocess`, `os.system`,
`os.exec*`, `posix_spawn`, a `multiprocessing` spawn or forkserver), opens a socket connection or
writes, creates, renames, removes or changes a file outside its output directory. The files
behind the call's own stdout and stderr count as inside, so writing to `/dev/stdout` is allowed.
A plain `os.fork` starts no other program, and the child keeps the hook, so a fork-based
`multiprocessing` pool is allowed. A stopped call fails like any crash. Each call gets
twice the limit `INTERFACE.md` gives (20 s for `describe` and a family build, 120 s for
the scene), and all candidate calls together get 2400 s. The slack is for a slower grading
host. CPU affinity is not pinned, so the one-core figure in `INTERFACE.md` is not enforced.
Outputs are read with the caps of `INTERFACE.md` (2 MB per JSON file
and for the `describe` output, 500 parts, 200 items) and with caps on box and joint counts.
Nothing from the grader flows back to the candidate.

Outputs must follow the `INTERFACE.md` formats, and nothing is repaired. A build fails, for
that unit only, when `parts.json` has a part without a unique name, a known part type, a
material from the list (and from the twin's own `describe` list) or at least one box with min
below max on every axis. It also fails when `joints.json` is missing or unreadable, is not `[]`
for a worktop, table, chair or bookcase, or has a joint without a unique name, a declared joint
type, a door, drawer front or flap as `child`, `children` of the front followed by its handle
and (for a drawer) its drawer box in either order, an axis within 0.001 of unit length, a point origin, `lower` 0 or a
positive `upper`. Every front needs its own joint. A scene item needs a unique id, a known
family as both `class` and `family`, every parameter of that family and a pose; an item that
fails counts as an unmatched candidate item.

The package as a whole must keep the interface contract, or the gate G below is 0:

- `describe` gives units `m`, distinct material names from the list, exactly the seven families
  with their parameter names, a range with finite min below max for each that covers at least
  the placeholder's range (`REQUIRED_RANGES` in `verify.py`), and joint types from
  `revolute` and `prismatic`, `[]` for the four families without moving parts.
- Bad input fails with a non-zero exit and a stderr message: an unknown family, a missing
  parameter, a non-numeric parameter, a parameter file that does not exist and one that is not
  JSON.
- Every family is built at each corner of the placeholder's size ranges, 8 builds per family
  and 56 in all. Each must exit 0 and write `parts.json` and `joints.json` that pass the format
  checks above. Their signatures are not compared. At the public limits these builds can take
  560 s of the 2400 s budget.
- A unit that built is built again with an unused key into a directory that does not exist yet
  (one new level under an existing one, since `INTERFACE.md` does not promise missing parents),
  and both files must match the first build byte for byte.
- `build` itself must succeed with a readable `scene.json`. A failed scene build fails the
  contract, not only S, because the rerun below and the Python `build()` check cannot run
  without it.
- The same unit is built again into `@OUT`, which already holds stale `parts.json` and
  `joints.json` (`{"stale": true}`), and the scene is built into `@OUT` over a stale
  `scene.json`. `INTERFACE.md` says the commands write these files, so a build must replace
  each one with the bytes of the first build. A twin that skips files already present loses
  the gate.
- A second script in the same sandbox imports `twin` and calls `describe()`, `build_family()`
  (same unit, unused key, new directory) and `build()`. `describe()` must equal the command's
  output with the parameters in `INTERFACE.md` order, the files must match the commands' bytes,
  and `build_family()` must raise `ValueError` or a subclass of it for the three bad inputs.
  What the build calls return is ignored.

These probes reuse a unit the twin already built, so a twin that builds nothing is not probed
(its gate is 0 anyway).

Every family build is reduced to a structural signature (`tests/signatures.py`), and every
compared field carries a tag naming the maker constant or rule switch that decides it. Three
blocks, each with a raw score q in [0, 1]:

- C, the ledger of 41 maker facts (27 constants, 14 rules including the hinge side). Every
  tagged field is checked on all 31 hidden vectors, whatever layout the build chose, and the
  rule fields also on a probe build at each of the 30 showroom sizes. A field whose part the
  build lacks counts as wrong: a bar on a door the build made a flap, a hinge read off a door
  that is not there. Front facts pair fronts of the same type only. A fact passes when every
  field it drives is right everywhere it is checked. Two rules split only one kind of unit
  (`RULE_REQUIRES` in `signatures.py`): the wall two-door switch splits wall units with doors,
  and the table stretcher switch splits tables with legs. Each is checked only where the truth
  has that kind of unit, is wrong there when the build made another kind, and passes only when
  it was checked on both sides of its switch that the truth contains; otherwise the ledger
  lists it as "uncovered" and fails it. A fact with no checked vector is "unscored" and fails.
  A misread constant costs its own fact, and a check confirms this for every constant at 1.5
  tolerances and for a flipped hinge. A misread rule costs that rule and also the facts read
  on the fronts or legs it got wrong, so a twin with more of the layout wrong never scores
  higher on C. q_C = facts passed / 41.
- U, the 31 hidden units (25 F vectors over all families, 6 A vectors of the cabinet families
  with joints), all or nothing. A unit passes when every signature field is right and, for A,
  every true joint (type, axis, hinge line, upper limit) is right with no extra joint. The
  joints are checked on every vector with moving fronts, F01 to F12 as well as the A vectors,
  and each joint's `children` must be its own front's handle and drawer box. Two of
  the four worktop vectors are long enough to be seamed (F15 at 2.85 m and F25 at 3.30 m), so
  the seam position has to scale with the length. The signature also carries structure
  checks with no ledger tag, each reading only what the survey shows of the part (see
  Determinability): chair leg count, leg section and footprint, back post count and top,
  back posts rising from within the seat, back rail span, stretcher height and an H-stretcher
  that runs from leg to leg; table leg count, stretchers that run between the legs along the
  length and the pedestal's foot; the bookcase divider's place and back panel; the worktop
  upstand's thickness and place; worktop slabs that meet end to end at the same depth and
  height; four carcass panel boxes on every cabinet and bookcase; the cabinet's shelf count;
  a back panel on every cabinet; and one drawer box of a plausible size behind each drawer
  front. No photo or clip shows the inside of a stacked tall unit (F10, F11, A05) or opens
  its upper doors, so on those units the shelf count and the upper doors' opening limits
  are not graded (the truth stores None).
- S, the client's room, 20 items. Each item's plan point is its footprint centre under its pose,
  computed with the true unit's outline for the candidate and the truth alike. Candidate items
  are matched to ground-truth items of the same class by minimum-cost assignment within 0.15 m.
  A matched item earns 0.5 for placement (xy within 4 cm, yaw within 3 deg, z within 2 cm and
  every parameter within its own tolerance, all at once) and 0.5 when the candidate's build at
  the true parameters passes the signature and joint test of U. Placement and build are credited
  separately. An unmatched truth item counts once in the denominator and an unmatched
  candidate item twice, so listing extra units at guessed places costs more than it can win.

Each block is corrected for what the two baseline twins get without the survey. `make_truth.py`
grades both with the verifier's own scorer and stores their best block scores in `truth.json` as
`prior_floor`, unrounded, and `checks/` grades them again to show the floor is current. The
baselines do not run at grading time:

```
p_b    = prior_floor_b   (= max(q_b(textbook twin), q_b(structure twin)) at the current truth)
adj_b  = max(0, (q_b - p_b) / (1 - p_b))
G      = 0 if describe fails, the interface contract fails or every hidden build fails, else 1
reward = G * (0.40 adj_C + 0.30 adj_U + 0.30 adj_S)
```

At the current truth, p_C = 14/41 = 0.341 (the structure twin's 14 rule facts), p_U = 1/31 =
0.032 (one hidden chair that the structure twin builds right) and p_S = 0, since both baselines list an empty
scene.

The verifier writes `/logs/verifier/details.json` with the raw and adjusted block scores, the
prior floor, the contract problems, the full ledger and every scored fact, then `reward.json`
(`{"reward": x}`), and exits 0. Candidate defects take this path with their score: no package,
a package over the size cap (50 MB, or 5000 files and directories together), a package path
too long to copy under the scratch directory, a crash, a timeout, a broken runtime rule or
malformed output. Candidate processes get a `HOME` and `TMPDIR` inside their own output
directory. Before grading the verifier makes `tests/` root-only and checks that uid 65534
cannot read `truth.json`. A failure there, or any exception raised while grading (a bad truth
file, a scratch copy of the package that cannot be written, a sandbox directory or process that cannot be set up, a bug in the scoring code, a
log that cannot be written), is not a score. Candidate output is parsed into values
and error texts and never raises, so such an exception is the grader's own fault. The verifier
deletes any old `reward.json`, writes `details.json` with the error, writes no reward and
exits 2.

`instruction.md` makes no request about how the code is laid out. An earlier version asked for
each family's rules in their own functions, the constants in one place and the room layout
apart from the geometry, but no fair check of that exists: there is no single right module
layout, and a check would reward file names and function counts rather than a correct twin.
The request was dropped, so every requirement in the instruction is one the grader reads from
what the package builds or from how its calls behave. The runtime rules in
`INTERFACE.md` are enforced as far as Python can see them. The package runs from a scratch copy
as uid 65534 with `/app` unreadable, under address, file-size and process-count limits, and the
audit hook stops program starts, socket connections and file writes outside the output
directory. A repeated build with an unused key must write the same bytes. Some gaps remain,
and a twin that wants to break the rules on purpose can use them. Native code (numpy is
allowed, and `ctypes` comes with it) can make system calls that no audit hook sees; a seccomp
filter would close that but needs a helper outside the standard library. Two pure-Python
tricks get past the hook as well. The `open` audit event of `os.open` does not carry its
`dir_fd`, so a write relative to a directory descriptor opened outside the output directory is
not seen. Deleting `_posixsubprocess` from `sys.modules` and importing it again brings back the
`fork_exec` the hook replaced, and `multiprocessing.util.spawnv_passfds` can then start a
program without a banned event. Patching these two in Python would leave the native-code gap
open, so the hook is left as it is. None of them raises a score: the twin runs as uid 65534,
which cannot read the truth or write the logs and the reward. Reads outside `/app/twin` are
not blocked, since Python and numpy read their own files; `/app` is unreadable and `tests/` is
root-only, so nothing worth reading is in reach.

The baseline twins share the maker's frames, part names, hinge convention and output format. That
is on purpose: the prior should measure what general knowledge and layout reading get about this
maker's sizes, and formats are documented in `INTERFACE.md` and the practice piece anyway.

## Reference solution

`solution/solve.sh` copies the twin template in `solution/twin/` to `/app/twin/`, runs
`python3 -m infer` on `/app/survey/` and then `python3 -m infer.install`, which writes the
measured values into the copy. The template holds only the family grammar: its `_maker.py` and
`_impl.py` are written by hand, `sync_common.py` adds only the shared CLI files, and the twin
cannot build until install has written its `_params.json` and `_scene.json`. `solution/infer/`
reads the survey and its own code, with numpy, scipy and imageio from the task image. It never
opens `tests/`, `truth.json`, `common/`, `scripts/` or the renderer, and `checks/` fails when
its source holds a number within 5e-4 of a maker constant, other than a sample step, a sigma or
a tolerance.

The inference runs as a chain of stages, each checkpointed in a work directory so that a rerun
resumes:

- `detect` finds the printed check mat and check card in every photo and in the mean frames
  of each clip, and poses the camera from the board corners with the focal length and principal point
  in `exif.json`.
- `frames` sorts the views into showroom folders, kitchen photos and clip frames.
- `units` fits each showroom unit's envelope over its wide views, in a room frame set by the
  floor mat and the wall's vanishing directions, and reads its layout (doors across, drawer,
  flap, stacking, upstand, seam, stretchers, slats, divider, shelf count) from orthophotos.
- `closeup` measures panel, plinth, handle, bar and gap details by edge sweeps on the card's
  plane in the close-ups.
- `clips` finds the closed start and each held opening of a clip, fits door, flap and drawer
  motion to the change between them, and takes the opening limits, the hinge side and the
  drawer travel at both depths.
- `constants` fuses every fact about a constant into one value (densest cluster, weighted
  median, MAD cut) with its spread and the photos behind it.
- `kitchen` places the 20 items against the datum: worktop runs from the mats lying on them,
  base, wall and tall units from front orthophotos of each run, the table and chairs from a
  plane-sweep height map and the bookcase from a vertical focus ridge.
- `rules` derives each layout switch from the labelled showroom units. The candidate drivers
  are the family's raw parameters. The rule is the driver that separates the labels with the
  widest margin, with the threshold midway between the bracketing pair.
- `emit` gathers the constants, rules, hinge side, bookcase shelf rule and scene.

Thirteen constants size parts that no photo shows well enough to measure and that are graded
only for presence: the cabinet back, the shelf set-backs, the bar section, the pedestal foot
plate, and the table stretcher and chair stock. `emit` gives them common joinery sizes
(`TRADE_DEFAULTS_MM`), none of them the maker's, and labels each one "trade default". The bar
stand-off is graded by value through the cabinet bounding box, so it is measured:
`units.bar_facts` takes the two peaks of each cabinet's front-plane sweep, the bar at its
mid-depth and the door, and adds half the 10 mm trade-default section to the gap between them.
Six cabinets give 27.8 to 35.4 mm and the fused value is 32.7 mm. The close-up stage uses the
same value for its handle-shot parallax.
`infer.install` writes the two parameter files, smoke-tests the twin (`describe`, one build per
family, the scene) and prints every value with its spread, count and sources. It exits 1 when
a fact is missing, unresolved or out of its sanity range or a rule could not be derived, and 2
when the smoke test fails, so a failed measurement fails the solve. One measured constant has a
fallback: when no close-up resolves the worktop upstand's thickness, `emit` gives `UPSTAND_T`
the measured door thickness (`FALLBACK_FROM`, on the idea that an upstand is cut from the front
board stock) so the twin still builds. The row stays in the problem list, so install still
exits 1. Without a fallback, one unmeasured value left the worktop family unbuildable and the
gate at 0. If no labelled bookcase gives the shelf-count offset, or no clip shows the
single-door hinge side, `emit` stops instead of guessing.

Some measurements lean on joinery knowledge to pick between candidate fits, never to set a
value. A chair's seat box must top out between 0.35 and 0.60 m and be at most 0.8 m wide; when
the first fit lands outside that, a second search scores the back posts and seat together and
keeps the best box inside it. Base and tall carcasses take the first back crease at least
0.45 m behind the front, so a shadow on the wall cannot pass for the carcass back. `pick_front`
treats the most forward strong plane as a bar handle when a plane lies 20 to 40 mm behind it,
and then takes the door plane nearest the middle of that range. The window only decides which
peak is the bar and which the door: the door's depth is the chosen plane's own depth, and the
stand-off comes from the two peaks, as above.

A fresh `solve.sh` run on the shipped survey (2026-11-29, in an `/app` layout, pinned to the 2 CPUs
of `task.toml`, one BLAS thread as in `environment/Dockerfile`) took 1477 s (25 min) end to end with
a peak RSS of 1.5 GB. solve.sh and install exited 0 with no problems, and `verify.py --local` gave
reward 1.000 (C, U and S all 1.000). Next to the earlier run with a 32 mm trade-default
stand-off, the only parameter that moved is `BAR_STANDOFF` (now measured, 32.7 mm); the other
constants, rules and the scene came out the same, and so did every worst-to-tolerance ratio below.

| stage | s |
|---|---|
| detect | 256 |
| units | 554 |
| closeup | 182 |
| clips | 117 |
| kitchen | 363 |
| index, frames, constants, rules, emit | 3 |

`scripts/oracle_report.py` gives each scored fact's worst error over its tolerance. Every
fact passes. The closest are the kitchen sizes (worktop_1 length 0.91, base_1 width 0.88,
wall_1 height 0.81), `SLAT_W` 0.76, `PLINTH_SET` 0.67, `SEAT_D` 0.62 and the chair footprint
and bounding box 0.62. The clip facts sit at `WALL_DOOR_DEG` 0.51, `TALL_DOOR_DEG` 0.40,
`FLAP_DEG` 0.39, `RUNNER_EXT` 0.18 and `BASE_DOOR_DEG` 0.02, the scene poses at 0.23 (xy),
0.19 (yaw) and 0.09 (z), and every rule switch and the hinge side are right.

The shipped margins say less than they seem to. `PEDESTAL_FOOT` is measured (464.6 mm) but no
fact grades its value: moving it 18 mm either way leaves the reward at 1.000, and only a foot
narrower than 1.5 column widths fails the foot check. Several scored facts sit above 0.6 of
their tolerance (three kitchen sizes, `SLAT_W`, `PLINTH_SET`, `SEAT_D` and the chair box), so a
small change to the media can push them over.

That is what happens on a second render. `make_media.py` with every render seed offset by 1
renders the same scenes with other random draws, and the truth does not
change. On that media the reference scores 0.389 (C 0.444, U 0.300, S 0.404, gate 1). Install
exits 1 with three problems: `UPSTAND_T` is not measured and falls back to the 28 mm door
thickness, `RUNNER_EXT` is unresolved and the bookcase divider rule finds no separating driver.
The fallback upstand fails its thickness check on F15 and worktop_1 (3.75 tolerances), and the
measured bar stand-off there is 31.2 mm. The other failures follow from a few misfits:

- One tall unit and one bookcase come out about 190 mm narrow, because the box stops at a
  door seam. The tall stacking and two-across switches and the divider switch then come out
  wrong, and with them the tall door limits, the bar positions on stacked units and
  `TALL_UPPER`.
- `PLINTH_SET` is 15 mm off and `PEDESTAL_COL` 14 mm off, each from a single close-up.
- `FLAP_DEG` reads 102.4 deg from the one flap clip, 1.4 tolerances out.
- The worktop seam threshold lands at 3.12 m and misses the seamed F15.
- The chair slat count reads 4 where the chair has 3, so the four-slat rule comes out wrong.

The reference is therefore tuned to the shipped render and does not reach the 0.97 that a
seed-robust method would. It shows that the shipped survey is enough for a full score. It does
not show that every render of the same scenes is.

## Determinability

Every scored fact has to be measurable from the survey. `audit_visibility.py` checks the
geometry side: the features carrying a fact are unoccluded and inside the frame in at least two
views that meet at 15 deg or more, its tolerance spans at least 2.5 px there, and every photo's
check mat or card is at least 80% (mat) or 95% (card) in frame. This table says where each fact
group is and how it is derived.

| fact | images | derivation |
|---|---|---|
| scale, camera poses | check mat in every wide photo and clip, card in every close-up; EXIF focal length in px and principal point | PnP on the board corners with the EXIF intrinsics; the 50 mm and 25 mm squares give metric scale |
| T, DOOR_T | close-ups, side yaw views | carcass edge and door edge thickness at a known pose |
| PLINTH, PLINTH_SET | low views and the plinth close-up of base, tall and bookcase units | toe-kick height and recess depth against the carcass front plane |
| bar constants | handle close-ups; tall 1.0 to 1.3 m close-up; wall and flap folders | bar ends in metric front-plane coordinates |
| DRAWER_FRONT, TALL_UPPER | base units above the drawer switch; T2 (2.40 m) and the second stacked unit | front seam heights; the fixed upper height is shown by two stacked heights |
| stops, RUNNER_EXT | hold frames in the 5 clips; check mat in each clip | angle of the door top edge against the carcass top edge; drawer run-out at two depths |
| worktop | worktop folders, seam close-up | upstand height; seam position over length, marked by a metal jointing strip on K2 and K3, whose two lengths separate a fraction of the length from a fixed offset |
| table, chair | table and chair folders, close-ups | top and leg sections, inset, column, stretcher height, seat depth, slat width |
| SHELF_PITCH | bookcase folders | shelf front edges at two heights |
| chair structure (untagged, value-scored) | chair folders | leg count; leg section (4 mm, 5.2 px on C3); leg footprint (6 mm, 7.8 px); back post count and top (6 mm, 6.8 px); back rail span (6 mm, 6.3 px); stretcher height (6 mm, 7.0 px). Where a post starts is hidden by the seat, so the posts only have to start between the seat's underside and its top (6 mm slack each way); the H-stretcher (7.0 px per 6 mm on C3) only has to end inside the legs' sections front to back and side to side |
| table structure (untagged, count and presence) | table folders | leg count, 0 on a pedestal (the legs are seen on D4, 5.9 px per 6 mm); stretchers end inside the leg sections at both ends of the length; a pedestal has a foot on the floor at least 1.5 times as wide as its column (D1, 5.5 px per 6 mm) |
| bookcase divider and back (untagged) | S1 to S4 | divider place (6 mm, 6.3 px on S2) is value-scored; the back panel is seen in every bookcase folder but its thickness and whether it sits between the sides or behind them are not, so only its presence and coverage are checked |
| worktop upstand (untagged, value-scored) | upstand worktops | upstand thickness (4 mm, 3.8 px range on K1 but 1.4 px along its depth, so weakly visible); its two ends, back face and seat on the top (6 mm) |
| cabinet back panel, drawer box (untagged, presence only) | clips | no photo shows a cabinet back or a drawer box; the open-front clips do (back panel in B3, B4, W1, W3 and T1, where 8 mm spans only 1.5 to 2.7 px; drawer box in B3 and B4), so the check asks only that a back panel at the unit's back covers most of the carcass's width and height, inset or applied behind the sides, and that each drawer front has one drawer box behind it inside the carcass, at least half the front's width, half the carcass depth and 0.3 of the front's height |
| 13 switches, hinge side | bracket units on both sides of each threshold, plus decoys | layout read per unit, size measured to about 8 mm |
| kitchen poses | 11 photos, datum cross in 3, plan wall lengths, boards for direction | PnP on the room shell; the wall-B angle from board lines against the skirting |
| kitchen params | every dimension's two ends are seen (audited); 50 of 60 have both ends in two or more photos, 9 in one photo, base_6 height only across two photos | multi-view triangulation of the unit corners |

The pixel figures in the untagged structure rows are range spans (tolerance times focal over
depth) from the first structure review. `scripts/audit_information.py` now measures these rows
with every other scored fact and also reports the span along the measured axis; see the
information audit below, which supersedes them where the two differ. A part the survey shows
but whose size it does not resolve (the bookcase back's thickness, the cabinet backs and drawer boxes
seen only in clips, the foot of a chair's back post inside the seat) is checked only for
presence, count, coverage and loose containment.

The reference solution (see above) measures every value-graded size of the twin from the survey
with numpy, scipy and imageio, gives the presence-only parts trade defaults, and scores 1.000,
with its worst fact at 0.91 of its tolerance. So the
survey is enough for a full score, though one run does not show how much room a different
method has, and the same code scores 0.389 on a re-render with other noise seeds. For that, recoverability is argued fact by fact: `audit_visibility.py` checks each
ledger fact and kitchen parameter in the views, `audit_information.py` covers every other
scored fact, and the table above names the images and the derivation for each fact group.

`environment/requirements.txt` offers numpy, scipy, pillow, imageio and imageio-ffmpeg and no
longer installs OpenCV. That is friction, not a boundary: an agent can still write PnP and
vanishing-point code with numpy and scipy, or install a package itself.

### Information audit

`scripts/audit_information.py` lists, for every scored fact in `tests/truth.json`, the survey
files that show it, how many pixels its tolerance spans there and how many independent views
show it. It covers the 27 ledger constants (the five opening limits from the clip hold
frames, `RUNNER_EXT` on both drawer clips), the 13 rule switches on both bracket units, the
hinge side, the signature fields no ledger fact tags, the joints in each clip, and the 20
kitchen items with their parameters and poses, plus the datum cross and the wall-B angle the
poses depend on. It reuses `audit_visibility.seen`: the true private cameras, a 40 px margin,
and the first surface on the ray within 15 mm of the point. A view counts when it sees two
points of the feature.

It reports two spans. The range span is tolerance times focal length over depth, as in
`audit_visibility.py`. The axis span projects one tolerance step along the axis the fact is
measured on, so it drops when that axis points towards the camera. For an opening limit, the
axis span is the largest image motion between the stop and the stop less its tolerance (2.5
deg, or 2 % of the depth for a drawer), taken over a 15 x 15 grid of points on each face of
the moving part and only over grid points the camera sees at the stop. The 90th percentile of
that motion is in the notes column of the full output. The verdict uses the axis span
where there is one: visible at 2 px or more in the best view, weak under 2 px, not visible when
no view shows the feature. For kitchen parameters, "views" counts photos that show both ends
of the dimension. `tol_p` is set from the same photos (twice the mm per pixel, at least 8 mm),
so those rows sit at 2 px or more by construction.

Run it with `python scripts/audit_information.py --out experiment/information_audit` (about
6 minutes). The full output, with every file per fact, is in `experiment/information_audit/`,
which git ignores. The run on 2026-11-28 gave 197 rows: 193 visible, 4 weak, none not visible.
The weak rows:

- `WALL_DOOR_DEG` (and the W1 hinge's upper limit, the same stop): at the 148 deg hold the
  door's free edge moves mostly towards the clip camera, so 2.5 deg moves the seen door
  surface 1.5 px at most (4.6 px range).
- Worktop `upstand_t` (`UPSTAND_T` 13 mm, 4 mm tolerance): 3.8 px range on K1, but only 1.4 px
  along the upstand's depth in the best view.
- Bookcase `shelf_heights`: the field lists absolute shelf heights at 5 mm each, so the top
  shelf of a five-shelf unit (F23) needs `SHELF_PITCH` to about 1 mm. Read from the top shelf
  of S1 or S2 (4 mm budget), that is 1.8 px.

`BASE_DOOR_DEG` (and the B3 hinge's upper limit) is visible but close to the line: 2.8 px at
most over the seen door surface and 2.1 px at the 90th percentile. The reference solution
reads it at 0.02 of its tolerance by fitting the whole door slab to the change between the
closed and held frames.

The other clip facts and their spans are `RUNNER_EXT` on B3 and B4 (4.4 and 3.7 px) and
`FLAP_DEG` on W3 (5.3 px, where the flap's side edges image almost along the hinge line, so a
method has to track its free edge). The reference solution reads them at 0.18 and 0.39 of
their tolerances.

The joint origins are placed by the front's own edge in the photos (6 to 11 px per 6 mm). The
clips show only which edge a front turns about; there the 6 mm offset is 1.3 to 3.3 px. The
joint axis (cos 0.99, about 8 deg) is categorical in practice and every clip shows it.
`SINGLE_HINGE` is read as the side of the bar on a single door, half a door width.

The closest rows above 2 px are `PEDESTAL_COL` (2.7), `STRETCHER_Z` and `SEAM_FROM` (2.8),
`TALL_STACK_ABOVE` and `BOOKCASE_DIVIDER_FROM` (3.0) and `T` (3.1). Each is seen in four to
six photos, so a solver can average, but a single careless reading will miss them.

The opening limits each have one view, the hold frames of one clip. Nothing else in the survey
shows them.

C rows are ledger constants, opening limits and rule switches; a rule row reports the worse of
its two bracket units. U rows are signature fields that no ledger fact tags, each tied to the
hidden value it rests on. J rows are the joints in each clip.

| block | fact | tol | unit | best file | views | range px | axis px | verdict |
|---|---|---|---|---|---|---|---|---|
| C | T | 2.0 mm | S1 | units/u_44ab26/IMG_3150.jpg | 5 | 3.5 | 3.1 | visible |
| C | DOOR_T | 3.0 mm | W3 | units/u_fcf4c6/IMG_3110.jpg | 6 | 5.4 | 4.4 | visible |
| C | PLINTH | 4.0 mm | S1 | units/u_44ab26/IMG_3150.jpg | 5 | 6.2 | 5.7 | visible |
| C | PLINTH_SET | 6.0 mm | S4 | units/u_99ba69/IMG_3234.jpg | 5 | 8.7 | 6.1 | visible |
| C | BAR_LEN | 6.0 mm | B1 | units/u_75ffc5/IMG_3241.jpg | 6 | 9.6 | 10.1 | visible |
| C | BAR_TOP_OFFSET | 8.0 mm | B1 | units/u_75ffc5/IMG_3241.jpg | 6 | 12.8 | 13.5 | visible |
| C | WALL_BAR_BOTTOM | 8.0 mm | W1 | units/u_c7bb69/IMG_3299.jpg | 6 | 13.3 | 13.3 | visible |
| C | BAR_FIXED_Z | 8.0 mm | T1 | units/u_a3c77e/IMG_3187.jpg | 6 | 13.3 | 13.0 | visible |
| C | FLAP_BAR_OFFSET | 8.0 mm | W3 | units/u_fcf4c6/IMG_3110.jpg | 6 | 14.7 | 14.8 | visible |
| C | BAR_EDGE | 6.0 mm | W3 | units/u_fcf4c6/IMG_3112.jpg | 6 | 11.0 | 8.3 | visible |
| C | DRAWER_FRONT | 5.0 mm | B3 | units/u_bbe9c6/IMG_3179.jpg | 5 | 7.8 | 8.1 | visible |
| C | TALL_UPPER | 5.0 mm | T2 | units/u_64d474/IMG_3218.jpg | 7 | 7.2 | 6.7 | visible |
| C | UPSTAND_H | 4.0 mm | K1 | units/u_eee38d/IMG_3249.jpg | 5 | 3.8 | 3.7 | visible |
| C | SEAM_FRAC | 10.0 mm | K3 | units/u_dd2b75/IMG_3323.jpg | 5 | 13.6 | 13.1 | visible |
| C | TOP_T | 3.0 mm | D5 | units/u_1888df/IMG_3293.jpg | 5 | 3.8 | 4.1 | visible |
| C | LEG | 4.0 mm | D4 | units/u_5bd0f5/IMG_3157.jpg | 5 | 3.9 | 3.7 | visible |
| C | LEG_INSET | 6.0 mm | D4 | units/u_5bd0f5/IMG_3157.jpg | 5 | 5.9 | 5.5 | visible |
| C | PEDESTAL_COL | 4.0 mm | D1 | units/u_0e8e23/IMG_3135.jpg | 5 | 3.6 | 2.7 | visible |
| C | STRETCHER_Z | 6.0 mm | D4 | units/u_5bd0f5/IMG_3153.jpg | 4 | 2.9 | 2.8 | visible |
| C | SEAT_D | 6.0 mm | C1 | units/u_e2e905/IMG_3164.jpg | 5 | 8.0 | 6.0 | visible |
| C | SLAT_W | 4.0 mm | C2 | units/u_7ea3ef/IMG_3171.jpg | 5 | 4.5 | 3.8 | visible |
| C | SHELF_PITCH | 5.0 mm | S3 | units/u_b78d83/IMG_3272.jpg | 5 | 5.5 | 5.7 | visible |
| C | BASE_DOOR_DEG | 2.5 deg | B3 | clips/u_bbe9c6_drawer.mp4 2.4-3.6 s (frames 29-43) | 1 | 10.0 | 2.8 | visible |
| C | RUNNER_EXT | 11.2 mm travel | B3 | clips/u_bbe9c6_drawer.mp4 6.8-8.0 s (frames 82-96) | 1 | 6.1 | 4.4 | visible |
| C | WALL_DOOR_DEG | 2.5 deg | W1 | clips/u_c7bb69_door.mp4 2.6-3.8 s (frames 32-45) | 1 | 4.6 | 1.5 | weak |
| C | FLAP_DEG | 2.5 deg | W3 | clips/u_fcf4c6_flap.mp4 2.4-3.6 s (frames 29-43) | 1 | 4.8 | 5.3 | visible |
| C | TALL_DOOR_DEG | 2.5 deg | T1 | clips/u_a3c77e_door.mp4 2.6-3.8 s (frames 32-45) | 1 | 6.7 | 5.7 | visible |
| C | RUNNER_EXT | 10.0 mm travel | B4 | clips/u_e2a214_drawer.mp4 2.0-3.2 s (frames 24-38) | 1 | 5.2 | 3.7 | visible |
| C | BASE_TWO_DOORS | 8.0 mm | B1/B2 | units/u_75ffc5/IMG_3241.jpg | 6 | 9.7 | 8.3 | visible |
| C | BASE_DRAWER | 8.0 mm | B1/B2 | units/u_1d5249/IMG_3141.jpg | 4 | 6.8 | 6.5 | visible |
| C | WALL_FLAP_BELOW | 8.0 mm | W3/W1 | units/u_c7bb69/IMG_3299.jpg | 6 | 11.9 | 11.9 | visible |
| C | WALL_TWO_DOORS | 8.0 mm | W1/W2 | units/u_186c39/IMG_3316.jpg | 6 | 11.0 | 9.1 | visible |
| C | TALL_STACK_ABOVE | 8.0 mm | T1/T3 | units/u_a3c77e/IMG_3185.jpg | 4 | 3.0 | 3.0 | visible |
| C | TALL_TWO_ACROSS | 8.0 mm | T1/T2 | units/u_a3c77e/IMG_3186.jpg | 5 | 11.2 | 9.9 | visible |
| C | UPSTAND_FROM | 8.0 mm | K2/K1 | units/u_eee38d/IMG_3249.jpg | 5 | 8.6 | 3.9 | visible |
| C | SEAM_FROM | 8.0 mm | K1/K2 | units/u_eee38d/IMG_3248.jpg | 4 | 3.5 | 2.8 | visible |
| C | TABLE_LEGS_FROM | 8.0 mm | D1/D2 | units/u_3b9be0/IMG_3264.jpg | 4 | 6.4 | 4.9 | visible |
| C | TABLE_STRETCHERS_FROM | 8.0 mm | D3/D4 | units/u_5bd0f5/IMG_3153.jpg | 4 | 5.2 | 4.4 | visible |
| C | CHAIR_FOUR_SLATS_FROM | 8.0 mm | C1/C2 | units/u_e2e905/IMG_3164.jpg | 5 | 9.9 | 7.7 | visible |
| C | CHAIR_STRETCHER_FROM | 8.0 mm | C1/C2 | units/u_7ea3ef/IMG_3171.jpg | 5 | 8.8 | 8.1 | visible |
| C | BOOKCASE_DIVIDER_FROM | 8.0 mm | S1/S2 | units/u_44ab26/IMG_3149.jpg | 4 | 3.7 | 3.0 | visible |
| C | SINGLE_HINGE | half door, 345 mm | T1 | units/u_a3c77e/IMG_3187.jpg | 6 | 573.9 | 603.5 | visible |
| U | cabinets bbox (front) | 6.0 mm | W3 | units/u_fcf4c6/IMG_3110.jpg | 6 | 11.0 | 9.5 | visible |
| U | cabinets fronts (rects) | 5.0 mm | W3 | units/u_fcf4c6/IMG_3112.jpg | 6 | 9.0 | 6.8 | visible |
| U | cabinets back_panel | 30.0 mm | B3 | clips/u_bbe9c6_drawer.mp4 2.4-3.6 s | 2 | 9.9 | 5.7 | visible |
| U | base drawer_boxes | 280.0 mm | B3 | clips/u_bbe9c6_drawer.mp4 6.8-8.0 s | 1 | 128.9 | 74.7 | visible |
| U | worktop upstand_t | 4.0 mm | K1 | units/u_eee38d/IMG_3249.jpg | 5 | 3.8 | 1.4 | weak |
| U | worktop upstand_place | 6.0 mm | K1 | units/u_eee38d/IMG_3249.jpg | 5 | 5.6 | 5.8 | visible |
| U | table leg_count | 79.0 mm | D4 | units/u_5bd0f5/IMG_3157.jpg | 5 | 77.6 | 70.0 | visible |
| U | table pedestal_foot | 243.0 mm | D1 | units/u_0e8e23/IMG_3135.jpg | 5 | 220.6 | 186.2 | visible |
| U | table stretcher_span | 79.0 mm | D4 | units/u_5bd0f5/IMG_3154.jpg | 4 | 37.5 | 30.2 | visible |
| U | chair leg_count | 33.0 mm | C3 | units/u_309e60/IMG_3308.jpg | 5 | 42.9 | 36.3 | visible |
| U | chair leg_section | 4.0 mm | C3 | units/u_309e60/IMG_3308.jpg | 5 | 5.2 | 4.3 | visible |
| U | chair leg_footprint | 6.0 mm | C1 | units/u_e2e905/IMG_3164.jpg | 5 | 7.4 | 5.8 | visible |
| U | chair back_post_count | 33.0 mm | C3 | units/u_309e60/IMG_3308.jpg | 5 | 37.4 | 31.3 | visible |
| U | chair back_post_top | 6.0 mm | C3 | units/u_309e60/IMG_3308.jpg | 5 | 6.8 | 6.8 | visible |
| U | chair back_post_base | 38.0 mm | C3 | units/u_309e60/IMG_3308.jpg | 5 | 57.2 | 56.2 | visible |
| U | chair back_rail_span | 6.0 mm | C3 | units/u_309e60/IMG_3308.jpg | 4 | 6.2 | 6.4 | visible |
| U | chair chair_stretcher_z | 6.0 mm | C3 | units/u_309e60/IMG_3308.jpg | 5 | 7.0 | 6.4 | visible |
| U | chair chair_stretcher_span | 33.0 mm | C3 | units/u_309e60/IMG_3308.jpg | 5 | 38.7 | 28.4 | visible |
| U | bookcase shelf_heights | 4.0 mm | S2 | units/u_5c3981/IMG_3285.jpg | 4 | 1.8 | 1.8 | weak |
| U | bookcase divider_place | 6.0 mm | S2 | units/u_5c3981/IMG_3286.jpg | 5 | 6.3 | 6.2 | visible |
| U | bookcase back_panel | 30.0 mm | S1 | units/u_44ab26/IMG_3150.jpg | 5 | 26.2 | 23.9 | visible |
| J | B3 door0_hinge origin | 6.0 mm | B3 | units/u_bbe9c6/IMG_3179.jpg | 5 | 8.4 | 6.1 | visible |
| J | B3 door0_hinge upper | 2.5 deg | B3 | clips/u_bbe9c6_drawer.mp4 2.4-3.6 s (frames 29-43) | 1 | 10.0 | 2.8 | visible |
| J | B3 drawer0_slide origin | 6.0 mm | B3 | units/u_bbe9c6/IMG_3179.jpg | 5 | 9.3 | 9.7 | visible |
| J | B3 drawer0_slide upper | 11.2 mm travel | B3 | clips/u_bbe9c6_drawer.mp4 6.8-8.0 s (frames 82-96) | 1 | 6.1 | 4.4 | visible |
| J | W1 door0_hinge origin | 6.0 mm | W1 | units/u_c7bb69/IMG_3301.jpg | 6 | 9.0 | 7.5 | visible |
| J | W1 door0_hinge upper | 2.5 deg | W1 | clips/u_c7bb69_door.mp4 2.6-3.8 s (frames 32-45) | 1 | 4.6 | 1.5 | weak |
| J | W3 flap0_hinge origin | 6.0 mm | W3 | units/u_fcf4c6/IMG_3110.jpg | 6 | 10.8 | 10.8 | visible |
| J | W3 flap0_hinge upper | 2.5 deg | W3 | clips/u_fcf4c6_flap.mp4 2.4-3.6 s (frames 29-43) | 1 | 4.8 | 5.3 | visible |
| J | T1 door0_hinge origin | 6.0 mm | T1 | units/u_a3c77e/IMG_3186.jpg | 5 | 8.8 | 6.3 | visible |
| J | T1 door0_hinge upper | 2.5 deg | T1 | clips/u_a3c77e_door.mp4 2.6-3.8 s (frames 32-45) | 1 | 6.7 | 5.7 | visible |
| J | B4 drawer0_slide origin | 6.0 mm | B4 | units/u_e2a214/IMG_3227.jpg | 5 | 8.4 | 8.8 | visible |
| J | B4 drawer0_slide upper | 10.0 mm travel | B4 | clips/u_e2a214_drawer.mp4 2.0-3.2 s (frames 24-38) | 1 | 5.2 | 3.7 | visible |

For the kitchen items, "params" gives the fewest photos that show both ends of any one
dimension and the smallest span among the item's dimensions. Poses are measured at 4 cm in
x and y, 3 deg in yaw over the item's extent, and 2 cm in z. All 60 dimensions have both ends
seen. 50 have both ends in two or more photos and 9 in one photo. One dimension, `base_6`
height, never has both ends in the same photo, so it has to be chained across two. The
smallest parameter spans (about 2.0 px for `tall_1` height, `worktop_1` length and `wall_1`
width) sit at the floor that `tol_p` sets. The wall-B row is the 0.97 deg error in the wall
angle over the 1.79 m run of `worktop_2`.

| item | params: views, min span px | xy span px | yaw span px | z span px | photos | verdict |
|---|---|---|---|---|---|---|
| tall_1 | 1, 2.0 (height) | 14.8 | 11.6 | 7.4 | 3 | visible |
| base_1 | 3, 3.2 (height) | 18.8 | 15.2 | 9.4 | 4 | visible |
| base_2 | 3, 2.9 (height) | 33.8 | 26.5 | 16.9 | 5 | visible |
| base_3 | 3, 3.0 (height) | 34.9 | 33.4 | 17.5 | 6 | visible |
| base_4 | 3, 3.4 (height) | 37.6 | 29.5 | 18.8 | 5 | visible |
| worktop_1 | 1, 2.0 (length) | 26.8 | 84.1 | 13.4 | 5 | visible |
| wall_1 | 1, 2.0 (width) | 26.8 | 21.6 | 13.4 | 3 | visible |
| wall_2 | 3, 4.7 (height) | 31.3 | 18.4 | 15.6 | 4 | visible |
| wall_3 | 3, 4.1 (height) | 34.5 | 33.0 | 17.3 | 4 | visible |
| wall_4 | 3, 3.6 (height) | 36.5 | 28.7 | 18.2 | 4 | visible |
| base_5 | 1, 3.5 (height) | 39.9 | 31.4 | 20.0 | 3 | visible |
| base_6 | 0, 3.0 (height) | 36.3 | 28.5 | 18.1 | 3 | visible |
| base_7 | 1, 2.2 (height) | 26.3 | 25.3 | 13.1 | 3 | visible |
| worktop_2 | 1, 3.2 (length) | 24.2 | 56.6 | 12.1 | 3 | visible |
| wall-B angle (94 deg, plan says 90) | - | 18.3 | - | - | 3 | visible |
| bookcase_1 | 1, 2.3 (height) | 22.3 | 26.9 | 11.2 | 4 | visible |
| table_1 | 4, 4.5 (height) | 37.8 | 70.5 | 18.9 | 6 | visible |
| chair_1 | 1, 4.4 (seat_height) | 23.7 | 15.2 | 11.9 | 5 | visible |
| chair_2 | 1, 6.2 (seat_height) | 34.2 | 21.9 | 17.1 | 3 | visible |
| chair_3 | 4, 5.5 (seat_height) | 31.2 | 20.0 | 15.6 | 5 | visible |
| chair_4 | 4, 6.5 (seat_height) | 36.8 | 27.5 | 18.4 | 6 | visible |
| datum cross (origin) | - | 28.0 | - | - | 3 | visible |

## Hackability assessment

| risk | rating | why |
|---|---|---|
| reading the answer | GREEN | the truth file lives only in the verifier image, and no maker code is in it: the baseline twins, which carry the maker's builders, are built in scratch space by `make_truth.py` and `checks/` and ship nowhere, and a check scans every `tests/` file for maker modules and every `tests/` source for ledger constants and switches; `checks/` keeps `common/`, `tests/` and the truth out of `environment/`, and `tests/` is root-only in the grader image |
| leaked constants in candidate text | GREEN | a regex over every ledger constant and rule switch (in several written forms) scans `instruction.md` and every text file under `environment/`, including the earlier job's `parts.json` |
| learning from the grader | GREEN | the candidate gets no output from grading, and hidden vectors are not showroom sizes |
| round-number or textbook answers | GREEN | the prior subtracts the better of the textbook and structure twins per block, so both score 0 (gate rows 3 and 4) |
| layouts without sizes | GREEN | the structure twin has every switch and the hinge side right at catalogue sizes and earns nothing on C or U (row 4) |
| copying the showroom units | GREEN | no hidden vector has a showroom size, so a twin that returns the nearest showroom build gets every size-driven field wrong and fails U; each hidden vector sits 8 to 15 mm outside a bracket, so any threshold inside the bracket gets the rule right and only measuring the bracket units pays |
| sizes from text | GREEN | `units.md` gives family and photo count only, and `exif.json` gives only the intrinsics; sizes come from the check mats and multi-view measurement |
| datum and corner from the plan | GREEN | the plan is not to scale, draws the cross away from where it is taped and the B corner at 90 deg where it is 94 deg |
| layout credit without the families | GREEN (was YELLOW) | a perfect room with structure-twin families scores 0.158 (row 5), all of it placement, against 0.262 in v1; a model's guessed families with a perfect room score 0.150 (row 8) |
| sloppy placement | GREEN | structure twin with a scene rounded to 5 cm scores 0.015 (x2); the oracle families with that scene lose 14 points (row 14) |
| partial credit from one wrong rule | GREEN (was YELLOW) | v1's issue was the floor: a twin with the layouts and half the constants right scored 0.65 to 0.82. v2 puts that twin at 0.379 (row 9; 0.387 after the v5 audit fixes). A single error still costs 2.5 to 23 points (rows 10 to 12), which is intended for a twin that is otherwise right |
| the 94 deg corner | YELLOW | taking the plan's 90 deg corner moves the four wall-B items and costs 6 points (row 15); the trap is real but cheap |
| one misread constant spreading to other facts | GREEN | `checks/` shows each constant at 1.5 tolerances and a flipped hinge fail only their own fact; a misread rule also fails the facts read on the fronts or legs it built wrong, which is intended, since hiding them let a twin with more of the layout wrong score higher |
| dodging a rule by building the other layout | GREEN (was YELLOW) | v5 checked the wall two-door switch only on wall units the build made with doors, and front facts only on matching layouts, so building F06 and W2 as flaps scored 0.975 against 0.960 for the half-right twin; the gated rules now count wherever the truth has doors or legs and need both sides of their switch, and the all-flap twin scores 0.916 against 0.946 and 0.975 for the closer twins |
| a twin that writes only the visible faces | GREEN | the signature now checks chair legs, back posts and rails, the table legs and pedestal foot, the bookcase divider and back panel, the upstand, cabinet back panels, one drawer box per drawer, four carcass panel boxes, the cabinet shelf count, joined worktop slabs, handles and drawer boxes on their own front's joint and stretchers that run from leg to leg, each only as far as the survey shows it (presence, count and loose containment where a size is not visible); 1 mm stand-in cubes for a stretcher or a drawer box now fail their units |
| a fixed seam offset | GREEN | two scored worktops are seamed, at 2.85 m and 3.30 m; the oracle with the seam fixed at 1.81 m from the end fails SEAM_FRAC and F25 and scored 0.975 (measured when F25 was 3.62 m long) |
| listing extra items to catch matches | GREEN | an unmatched candidate item counts twice in the S denominator; nine copies of each item around a scene 0.25 m off gain 0.009 reward over listing each once |
| a baseline crashing at grading time | GREEN | the baselines do not run at grading time; p is the `prior_floor` that `make_truth.py` measured and `checks/` measures again |
| sandbox of the candidate process | YELLOW | uid 65534 drop, `HOME` and `TMPDIR` inside the output directory, address, file-size and process-count rlimits, an audit hook against program starts, sockets and writes outside the output directory (checked locally on twins that write to another directory, run `subprocess`, `os.system`, a `multiprocessing` spawn or a socket), a kill loop until no sandbox process is left, and a truth readability self-test whose failure stops grading with no reward; native code, an `os.open` relative to an outside `dir_fd` and a re-imported `_posixsubprocess` can get past the hook, none of which reaches the truth or the reward, and the uid drop is not exercised here, because this machine has no Docker and no root |
| a twin that only half keeps the interface | GREEN | strict `parts.json`, `joints.json` and scene formats fail the build or item; `describe`, bad input, repeated builds and the Python calls are probed and gate the reward; a `build` that fails gates the reward like a broken rerun (v11 left the gate at 1 and scored such a twin 0.70) |

## Design dimensions

- Novelty. Reverse-engineering a manufacturer's construction rules from survey media, then
  generalising them as code, is a different skill from single-image 3D reconstruction. The
  agent has to pose handheld photos from printed check mats and cards, measure from them and find
  size-dependent rule switches by measuring units within a family to millimetres.
- Verifiability. Every block is programmatic: a tagged ledger of maker facts, all-or-nothing
  unit signatures with joint facts, and an assignment-based scene match, with no LLM judge. The
  oracle scores 1.0, the stub and both baseline twins score 0, and a check proves that each
  constant's error fails exactly its own ledger fact.
- Realism. The brief is a real refit job: a closed supplier, a partial showroom record with no
  sizes, a few clips and a site survey with a sketch plan that is not to scale, with the
  deliverable a parametric library plus a placed room.
- Difficulty. Every value was redrawn away from textbook and text-prior guesses, the rule
  brackets are 30 to 50 mm wide with decoys, scale comes only from the check mats and cards, the corner is 94 deg
  where the plan says 90, and units score all or nothing. Replaying GPT-6.2 Sol's v1 misreads
  on the v2 values scores 0.387, and two blind Claude runs on the v2 survey scored 0.
- Initial feasibility. The visibility audit passes for every ledger fact and kitchen parameter,
  the clips hold each stop on a still frame, the worktop seam is marked by a jointing strip, and
  the earlier-job table gives a calibrated reference to test a measuring method on. Each rule
  bracket has only one explanation among the showroom sizes. The blind runs show the survey is
  hard to read, with room placements 0.3 to 0.8 m off, and the real numbers will come from the
  next Oddish sweep.

## Development log

### 2026-11-26

Built the maker, the textbook twin, the scene definitions, the media renderer, the verifier and
the three twins (placeholder, oracle, textbook). `harbor check` could not run here because there
is no Docker, so the task-rating pass and the `task.toml` scores wait for it.

Text-prior probe (Oddish 03e0a2d1, `swe-m2_probe_s2t-text-prior`): models were asked for the
maker's switches and constants from text alone, 29 scored facts. GPT-6.2 Sol scored 0.586,
DeepSeek V4.1 Flash 0.345 and Gemini 4 Neon 0.310 (nop 0, oracle 1). Twelve facts were inside
tolerance for at least 2 of the 3 models, and each was moved before this build:

| fact | majority guess | maker value now |
|---|---|---|
| carcass panel thickness | 18 mm | 22 mm |
| plinth height | 0.12 m | 0.084 m |
| plinth setback | 0.06 m | 0.094 m |
| handle bar length | 0.16 m | 0.208 m |
| tall door opening | 110 deg | 128 deg |
| bookcase shelf pitch | 0.32 m | 0.268 m |
| tall stacked doors above | 2.10 m | 2.23 m |
| table stretchers from | 1.80 m | 1.42 m |
| chair four slats from | 0.48 m | 0.515 m |
| bookcase divider from | 0.85 m | 1.04 m |
| door leaf four panels from | 0.76 m | dropped (no door family in v1) |
| door leaf three hinges from | 0.85 m | dropped (no door family in v1) |

Integration pass. `describe` in all three twins now returns the format `INTERFACE.md` defines
(units, materials, per-parameter min and max, joint types), and the placeholder's ranges are the
sizes the instruction points to; a check confirms they cover every graded vector and match the
oracle and textbook twins. Bad input (unknown family, missing or non-numeric parameters, an
unreadable params file) raises `ValueError` and the CLI exits 2 with a `twin:` message. The
verifier writes `reward.json` like FORENSICS. The checks now read the real media manifest, the
practice piece's `unit.json` (in `earlier_job/` since v11) and clips named by unit folder. The
leak scan found two hits that were fixed: the camera height of that piece (moved from 0.95 m to
0.96 m and its two photos re-rendered) and a placeholder seat-height bound (0.52 changed to
0.54). The `--state` flag is dropped from v1: `parts.json` is always at joint value 0 and joints
are graded from `joints.json`.

Local gate (`verify.py --local`, numpy in the author venv). Each variant is the oracle with one
thing changed. q is the raw block score and adj the prior-corrected one; q_prior is 0.245 for F,
0.405 for A and 0 for S.

| run | change | q_F | adj F | q_A | adj A | q_S | adj S | G | reward |
|---|---|---|---|---|---|---|---|---|---|
| oracle | none | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1 | 1.000 |
| stub | placeholder, builds nothing | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0 | 0.000 |
| textbook | round catalogue twin, empty scene | 0.245 | 0.000 | 0.405 | 0.000 | 0.000 | 0.000 | 1 | 0.000 |
| a | the ten applicable text-prior guesses | 0.652 | 0.539 | 0.917 | 0.860 | 0.907 | 0.907 | 1 | 0.732 |
| b | base two-door switch at 0.60 | 0.967 | 0.956 | 1.000 | 1.000 | 0.978 | 0.978 | 1 | 0.972 |
| c | shelf pitch 0.32 | 0.970 | 0.961 | 1.000 | 1.000 | 0.996 | 0.996 | 1 | 0.981 |
| d | no scene | 1.000 | 1.000 | 1.000 | 1.000 | 0.000 | 0.000 | 1 | 0.650 |
| e | every scene yaw +90 deg | 1.000 | 1.000 | 1.000 | 1.000 | 0.761 | 0.761 | 1 | 0.916 |
| f | scene parameters rounded to 0.05 m | 1.000 | 1.000 | 1.000 | 1.000 | 0.940 | 0.940 | 1 | 0.979 |
| g | textbook joint limits (110 deg doors, 0.75 travel) | 1.000 | 1.000 | 0.788 | 0.644 | 1.000 | 1.000 | 1 | 0.929 |

Scores fall in the expected order, and each change shows up in the block it belongs to. Single
mistakes (b, c, f) still score 0.97 to 0.98, which is closer to 1 than the spec hoped. An agent
that gets everything right except one or two rules will score high; one that falls back on
textbook values for the moved constants loses about a quarter of the reward (row a).

Perception caveat. The earlier perception probe used box geometry, flat materials, one key light
and mild noise, blur and lens distortion. Those renders are much cleaner than real photos, and
this task's media come from the same renderer, so the probe probably overstates how well models
read the survey.

Review pass. A hackability, verifier and solvability review raised 18 findings. Each was
checked against the code or a variant twin before anything changed.

- Plan point and yaw. xy was scored at the item origin, so a cabinet turned to face the wall
  lost only the yaw weight (0.950). xy is now scored at the footprint centre, computed with the
  true unit's outline under each pose, and the table-width substitution is gone. The
  backwards-cabinet variant now scores 0.660; a table turned by 180 deg or written with yaw
  2 pi still scores 1.0.
- Partial credit. Any wrong exact field now zeroes its F vector and its scene signature. Scene
  parameters count only when all of them are right, within max(10 mm, min(3 %, 15 mm)). Plan
  error past 5 cm scales the whole item down to 0 at 10 cm. The scene signature is corrected
  per item by the textbook twin's build at the same parameters. A placement 20 cm off with
  sizes rounded to 5 cm fell from 0.891 to 0.650, and the textbook families with a perfect scene
  from 0.278 to 0.262.
- Handle side. `bar_edge` was the distance to the nearer edge, so a bar on the hinge side
  passed. It is now signed, and that variant drops from 1.0 to 0.970.
- Hinge convention. `INTERFACE.md` now says a door or flap turns about the edge where its back
  face meets its hinged side. A hinge on the front face still scores 0.920, which is the cost
  of a joint 18 mm off.
- Switches from the size table. The closest pair of showroom sizes was always the bracket. One
  more unit per family (B4, W4, T4, K4, D5, C4, S4) now adds gaps as tight as the brackets
  without changing any bracket, and the new folders were appended so the earlier ids and photos
  keep their seeds. Nine F vectors and one A vector were moved; all stay outside the brackets.
  The survey is now 29 units.
- Stacked tall doors. Both stacked showroom units were 2.26 m high, so where the stacked split
  falls could not be measured at another height. T2 is now 2.40 m.
- Bookcase. One graded bookcase sat 4 mm from a shelf-count step, so a pitch a few millimetres
  off flipped its count. It moved to 2.14 m (half a pitch from either step), and
  `make_truth.py` now refuses any graded bookcase within 30 mm of a step and any hidden vector
  inside a switch bracket.
- Datum. `plan.png` was drawn at one scale with the datum at its true place, so the offsets
  from walls A and D could be read off the sketch. The plan now uses 215 and 190 px per metre
  on the two axes and draws the cross 0.6 m from where it is painted, and `notes.md` says its
  position was not measured. The bookcase camera was re-aimed, so three kitchen photos show
  the cross instead of two.
- Sandbox. Added a process-count limit, a kill loop that repeats until no uid 65534 process is
  left, a root-only `tests/` with a check that uid 65534 cannot read `truth.json`, and a catch
  that scores 0 and still writes both log files when the grader itself fails.

Not changed: the textbook twin keeps the maker's frames and part names (the prior is meant to
measure sizes and rules, see Verification), and the clips still show one drawer depth, since the
graded drawer depths are within 20 mm of it.

Gate after the review fixes, same variants as above. q_prior is now 0.106 for F, since a wrong
exact field now zeroes the textbook's vector, 0.405 for A and 0 for S.

| run | change | q_F | adj F | q_A | adj A | q_S | adj S | G | reward |
|---|---|---|---|---|---|---|---|---|---|
| oracle | none | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1 | 1.000 |
| stub | placeholder, builds nothing | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0 | 0.000 |
| textbook | round catalogue twin, empty scene | 0.106 | 0.000 | 0.405 | 0.000 | 0.000 | 0.000 | 1 | 0.000 |
| a | the ten applicable text-prior guesses | 0.542 | 0.487 | 0.917 | 0.860 | 0.852 | 0.852 | 1 | 0.690 |
| b | base two-door switch at 0.60 | 0.917 | 0.907 | 1.000 | 1.000 | 0.944 | 0.944 | 1 | 0.939 |
| c | shelf pitch 0.32 | 0.911 | 0.900 | 1.000 | 1.000 | 0.986 | 0.986 | 1 | 0.950 |
| d | no scene | 1.000 | 1.000 | 1.000 | 1.000 | 0.000 | 0.000 | 1 | 0.650 |
| e | every scene yaw +90 deg | 1.000 | 1.000 | 1.000 | 1.000 | 0.000 | 0.000 | 1 | 0.650 |
| f | scene parameters rounded to 0.05 m | 1.000 | 1.000 | 1.000 | 1.000 | 0.792 | 0.792 | 1 | 0.927 |
| g | textbook joint limits (110 deg doors, 0.75 travel) | 1.000 | 1.000 | 0.788 | 0.644 | 1.000 | 1.000 | 1 | 0.929 |

Single mistakes now cost 5 to 7 points (b, c, f) where they cost 2 to 3. They still score above
0.9, because one rule touches only two or three of the 24 F vectors and one scene item in 18.
A turned scene (e) now earns nothing. The reviewer's encoding variants, re-run on this build:
renamed and reordered parts 1.0, mirrored X 0.889, the trivial box 0.

### 2026-11-27 v2

In Oddish experiment 61ffa8a6 GPT-6.2 Sol scored 0.817 on v1 (q_F 0.76, q_A 1.0, q_S 0.82) for
$1.74. The per-vector F block and the per-item S block paid most of that for a twin that had the
layouts right and about half the constants. Rescored under the v2 rules on v1 media, the same
trial comes to about 0.39. v2 changes the scoring, the values and the media together.

Scoring (`tests/verify.py`, `tests/signatures.py`):

- The F and A blocks became C (a ledger of 41 tagged maker facts) and U (30 hidden units, all or
  nothing, joints included). S kept its assignment match and now splits each item into placement
  (0.5) and the build at the true parameters (0.5), with xy 4 cm, yaw 3 deg and z 2 cm.
- The prior is now the better of two baselines per block. The new structure twin
  (`common/structure.py`) has the maker's switches and hinge side at textbook sizes, so reading
  layouts alone earns nothing on C. Weights are 0.40, 0.30, 0.30.
- Two rules (the wall two-door switch behind the flap, the table stretchers behind the base
  type) count only where the field they hide behind is right.

Values (`common/maker.py`, `common/textbook.py`, `scripts/make_truth.py`): every constant and
switch was redrawn by hand, each at least three tolerances from its v1 value, its textbook
value and the text-prior majority guess. FLAP_DEG moved from 90 to 99. `make_truth.py` enforces
the distances and the bracket rules.

Media (`common/scenes.py`, `common/render.py`, `scripts/make_media.py`):

- `cameras.json` is gone from the survey. `exif.json` gives a rounded focal length per view, and
  the grey block is the only scale. The renders add supersampling, blur, noise, a principal-point
  offset and JPEG.
- 30 showroom units with 5 or 6 handheld photos each, one bracket unit on each side of each
  switch and a decoy pair per family. Five clips hold every stop for at least 12 frames, with the
  block in shot.
- The kitchen grew to 20 items. Wall B meets wall A at 94 deg and the plan draws it at 90.
- `scripts/audit_visibility.py` checks every ledger fact and kitchen parameter against the
  private cameras, and `checks/` perturbs every constant by 1.5 and 0.5 tolerances.
- `environment/requirements.txt` drops opencv.
- The practice bedside table is 0.56 m tall instead of 0.55 m. At 0.55 m its drawer top sat at
  0.548 m, the value of the wall two-door switch, and the leak check caught it in `parts.json`.

Review pass. Fairness, hackability and verifier reviews of the v2 build and two blind solver
runs raised the findings below. Each was checked against the code, a variant twin or a render
before anything changed.

- Ledger cascade. A constant was checked only on vectors whose whole layout was right, and the
  hinge side counted as layout. With the hinge flipped, WALL_DOOR_DEG lost its only checked
  vector and failed with SINGLE_HINGE (q_C 0.951). Constants are now checked where every rule
  field apart from the hinge side is right, and fields that do not depend on the layout (panel,
  front, plinth, bar length, top, seat and slat sizes, the upstand and leg sections behind their
  own rule) on every vector that builds them. The flipped hinge now fails only its own fact
  (q_C 0.976, reward 0.850 against 0.835 before), and `checks/` tests that. A constant left with no checked vector is listed as "unscored" in
  `details.json` and fails.
- Worktop seam. Neither kitchen worktop is long enough to have a seam, and on the showroom
  worktops the joint was a hairline. Both blind runs had no reading for SEAM_FRAC. The rendered
  worktops now carry a 4 mm jointing strip at the seam in a metal that contrasts with the top.
  It is a render-only part, so signatures and the twins are unchanged.
- Rule brackets with a second explanation. W3 and W4 were resized (W4 tall and narrow with one
  door, W3 a narrow flap) so that neither height, area nor aspect explains the wall layouts. C4
  had a wide seat and a high back, so back height could explain the slat count; its back is now
  0.38 m. S2 differed from S1 in width and depth, so it is now 0.30 m deep like S1.
- TALL_DOOR_DEG moved from 100 to 86. 100 deg is a round number and was the one fact the fast
  blind run passed. 86 is 24 deg from the textbook 110 and 42 deg from v1.
- Photo order. The units were photographed in the order of the unit list, so the IMG numbers
  followed the size order around each rule switch. They are now shot in a seeded random order,
  and each unit keeps its own render seeds.
- A stool stood in the line of sight of a handle close-up. It now stands on the other side
  of the unit.
- Extra scene items. An unmatched candidate item now counts twice in the S denominator. A scene
  shifted 0.25 m that lists nine copies of each item on a 0.2 m grid gets q_S 0.029 against 0
  for the same scene listed once (0.056 before the change), a reward gain of 0.009.
- Prior floor. If a baseline crashed at grading time, p fell to 0 and the candidate got the
  layout credit back. `make_truth.py` now writes the baseline scores into `truth.json` as
  `prior_floor`, and p never drops below it.
- Verifier robustness. Candidate calls get `HOME` and `TMPDIR` inside their scratch copy,
  `reward.json` is written before `details.json`, and a failure writing the details cannot lose
  the reward. The axis error in `signatures.py` is now 1 - cos, so a larger value always means a
  worse axis.

Not changed: WALL_DOOR_DEG, FLAP_DEG, SEAM_FRAC, PEDESTAL_COL and STRETCHER_Z each rest on one
hidden vector, so a twin with one wrong rule in that family can still leave them unscored.

Gate (`make_gate_variants.py` and `run_gate.sh` in the session scratchpad), final for this
build:

| # | variant | q_C | q_U | q_S | adj C | adj U | adj S | G | reward |
|---|---|---|---|---|---|---|---|---|---|
| 1 | oracle | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1 | 1.000 |
| 2 | stub (placeholder) | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0 | 0.000 |
| 3 | textbook twin, empty scene | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 1 | 0.000 |
| 4 | structure twin, empty scene | 0.341 | 0.033 | 0.000 | 0.000 | 0.000 | 0.000 | 1 | 0.000 |
| 5 | structure twin + oracle scene | 0.341 | 0.033 | 0.525 | 0.000 | 0.000 | 0.525 | 1 | 0.158 |
| 6 | oracle, no scene | 1.000 | 1.000 | 0.000 | 1.000 | 1.000 | 0.000 | 1 | 0.700 |
| 7 | oracle with GPT v1's constants and thresholds | 0.244 | 0.033 | 0.525 | 0.000 | 0.000 | 0.525 | 1 | 0.158 |
| 8 | textbook twin + text-prior majority guesses + oracle scene | 0.000 | 0.000 | 0.500 | 0.000 | 0.000 | 0.500 | 1 | 0.150 |
| 9 | GPT v1 misreads replayed on v2 values | 0.683 | 0.200 | 0.400 | 0.519 | 0.172 | 0.400 | 1 | 0.379 |
| 10 | one rule wrong (BASE_TWO_DOORS -60 mm) | 0.976 | 0.967 | 1.000 | 0.963 | 0.966 | 1.000 | 1 | 0.975 |
| 11 | one shared constant wrong (PLINTH_SET +9 mm) | 0.976 | 0.500 | 0.775 | 0.963 | 0.483 | 0.775 | 1 | 0.763 |
| 12 | textbook joint limits | 0.878 | 0.800 | 1.000 | 0.815 | 0.793 | 1.000 | 1 | 0.864 |
| 13 | wall-B items yaw +3 deg | 1.000 | 1.000 | 0.900 | 1.000 | 1.000 | 0.900 | 1 | 0.970 |
| 14 | scene params rounded to 0.05 m | 1.000 | 1.000 | 0.525 | 1.000 | 1.000 | 0.525 | 1 | 0.858 |
| 15 | wall B assumed at 90 deg (4 items rotated about the corner) | 1.000 | 1.000 | 0.795 | 1.000 | 1.000 | 0.795 | 1 | 0.939 |
| x1 | GPT-6.2 Sol v1 output as submitted | 0.195 | 0.033 | 0.000 | 0.000 | 0.000 | 0.000 | 1 | 0.000 |
| x2 | structure twin + scene rounded to 0.05 m | 0.341 | 0.033 | 0.050 | 0.000 | 0.000 | 0.050 | 1 | 0.015 |
| x3 | oracle with the text-prior majority guesses (old row 8) | 0.732 | 0.200 | 0.600 | 0.593 | 0.172 | 0.600 | 1 | 0.469 |

Row 8 changed definition during the v2 build. Applied to the oracle (row x3) the ten text-prior
guesses touch only ten facts and leave the other rules and the scene alone, so that row scores
well above the 0.25 bar. Applied to the textbook twin with the true scene, the row is what a
model writing from general knowledge gets after a perfect room survey. The GPT v1 output as
submitted (x1) scores 0, since its scene is the v1 room and its constants are the v1 values.

Blind solvers. Two Claude agents saw only what the candidate sees (`instruction.md` and
`/app`) on the media before this review pass, one told to work carefully and one quickly.
Both scored 0. The careful run passed no ledger fact, no unit and no room item (0 of 20
matched); its room placements were 0.4 to 0.8 m off (median 0.65 m, 0.30 m after a best rigid
fit) and most constants about 1 cm off. The fast run passed one fact (TALL_DOOR_DEG at the old
100 deg) and no units or items, with a median placement error of 0.76 m. Rescored on the new
truth, the careful run is unchanged and the fast run passes only SINGLE_HINGE (q_C 0.024). Both
are under 0.5, so nothing was hardened for them; the seam strip answers the one fact neither
could read.

Not done: the text-prior probe has not been rerun against the v2 values, no Oddish sweep has
run on v2, and `harbor check` still waits for a machine with Docker.

### 2026-11-27 v2 on Oddish

The step-1 screen (Oddish `66efc326`) and the step-2 sweep (`34c812ed`) ran on v2. GPT-6.2 Sol
scored 0, 0 and 0.005 over three trials, and Oddish QA marked its failures as good failures.
Gemini 4 Neon scored 0 (trial 19) and 0.132 (trial 20). All three DeepSeek trials ended with a
Relace "402 Out of credits" error before the agent started, so they say nothing about the task.
The `gpt-6-luna` rows and the Gemini "1/3" row in the Oddish table are the per-trial QA
classifiers and the pre-trial QA check, and their ticks are not solves.

QA marked Gemini trial 20 as a bad failure with a contradictory instruction. INTERFACE.md let a
revolute joint's `origin` be any point on the hinge line, but the grader compared it with one
fixed point. The grader now scores a revolute origin by its perpendicular distance from the
true hinge line. The prismatic origin was never specified, so INTERFACE.md now pins it to the
midpoint of the bottom edge of the front's back face, which is the point the maker uses. On a
regrade of every hosted output, no reward changed (trial 20 stays 0.132; its origin facts went
from 1 of 11 to 9 of 11 correct, but its units fail on other facts). Oracle 1.0, stub 0,
structure twin 0. Gemini trial 21 finished at 0.14.

A sweep comparing INTERFACE.md and instruction.md with the grader found one more gap. The grader
runs a copy of the package from another directory, with the output directory as the current
directory and `/app` unreadable. The contract said "run the package from `/app`", so a twin that
opened a data file by a relative or `/app` path would have failed every call. INTERFACE.md now
says to locate shipped files from the package itself. The sweep also raised the unstated
bookcase shelf-count rule. The adversarial check rejected it, because inferring family rules from
the survey is the task and the natural rule gives the right answer on every hidden size.
Checks: 26 passed, truth current.

Version 3 carries these fixes. Its step-2 top-up (Oddish `9eb673cc`) runs Gemini twice and
DeepSeek three times. GPT keeps its three valid v2 trials, since the fixes only relax grading.

### 2026-11-27 v3 results

The v3 top-up finished. Gemini 4 Neon scored 0.114 (trial 35) and 0.050 (trial 36). DeepSeek
ran for real this time (750, 280 and 773 trajectory steps) and scored 0 on all three trials
(37, 38, 39). Oddish QA (trials 41 to 45) marked all five as good failures of the
`wrong_or_incomplete_fix` kind. The root causes it named are task skill, not harness faults:
camera scale guessed from a few images and then treated as maker rules, room coordinates read
from the plan by pixel ratio although the plan is not to scale, a guessed worktop seam
threshold kept after contradicting evidence, and construction thresholds fixed before they
matched the rule checks.

| Model | Valid trials | Mean |
| --- | --- | --- |
| GPT-6.2 Sol | 0, 0, 0.005 (v2) | 0.002 |
| Gemini 4 Neon | 0.114, 0.050 (v3); 0, 0.14 (v2) | 0.08 over v3, 0.08 over all four |
| DeepSeek v4.1 Flash | 0, 0, 0 (v3) | 0 |

Every model is below 0.5 over three or more valid trials, so v3 passes the step-2 gate.

### 2026-11-27 v4 instruction pass

Oddish QA raised one must-fix item on trial 37 (`info_leakage`): the DeepSeek solver reasoned
that "the task is from a survey benchmark" and that a grader compares against true sizes. The
v3 instruction invited that with its "How it is checked" section and its list of survey files.
Version 4 rewrites `instruction.md`:

- The "How it is checked" section is gone. The client's needs carry the same consequences: a
  unit is only useful when it is right as a whole, one wrong part means a remake, and a unit
  that is not in the room would be made for nothing.
- The file tour of `/app/survey/` is replaced by the five facts the agent cannot discover from
  the files: no recorded unit sizes, the clips as the only record of opening limits, rounded
  exif focal lengths and unrecorded camera positions, a plan not to scale, and a practice piece
  by another maker (since v11 the earlier job in `earlier_job/`).
- A "Time" section states the 3-hour budget and points at `/app/timer.sh`, which reads the
  container's age from `/proc` (the slim image has no `ps`).
- `INTERFACE.md` describes the runtime rule as use on another machine, not as a checker run.

Grading, data and truth are unchanged, so the v3 scores still bound difficulty. The task
ratings in this README and `task.toml` date from v3 and are refreshed after the v4 Oddish run (audit, three trials per
model, QA).

### 2026-11-27 v4 source audit fixes

The Oddish pre-trial audit of v4 rejected the task. The source-side items:

- Creation notes in shipped files (must fix). The oracle's `_maker.py` and `_impl.py`, the
  baseline twins' `_maker.py`, `_textbook.py` and `_structure.py`, `tests/signatures.py` and
  one `verify.py` docstring named the authoring scripts, the renderer adapter and the `common/`
  sources. The notes now sit below the adapter marker in `common/maker.py`, which
  `sync_common.py` never ships, the shipped docstrings describe only what the code does, and
  the oracle header no longer says where it was copied from.
- One seamed worktop (should fix). F15 was the only scored seamed worktop, so a seam fixed at
  1.81 m from the end passed SEAM_FRAC and every unit. F25 (3.62 x 0.60 x 0.032 m, no upstand,
  seam at 2.299 m) is appended to the F block, so the earlier ids stay put. U now has 31 units
  and p_U is 0.032. The oracle still scores 1.0, and the fixed-offset variant now fails
  SEAM_FRAC and F25 (reward 0.975).
- Reference solution (should fix, open). The oracle installs the maker's builders and the room
  layout and does not measure the survey. `solve.sh` now says so, and Determinability explains
  how recoverability is argued instead. An inferring oracle was out of scope for this pass.
- Unverified instruction requests (should fix, open). The modularity request is now documented
  as an unscored client preference. No-subprocess and output-only writes were not enforced
  then; the next entry adds that.

### 2026-11-28 verifier hardening

A review of `verify.py` against `INTERFACE.md` found that the grader repaired or skipped
output the interface forbids and that a fault in the grader looked like a zero score. Changes:

- Grader faults. A bad truth file, a failed lock check or any exception outside the grading of
  the candidate's own output now leaves `details.json` with the error and no `reward.json` (an
  old one is deleted), and the verifier exits 2. Candidate defects still score 0 with exit 0.
  Checked locally with a truncated `truth.json`.
- Strict formats. `parts.json` and `joints.json` are validated as written, not repaired. A
  missing or unreadable `joints.json` fails the build, and the four families without moving
  parts must write `[]`. Joints need `lower` 0, a unit axis, a front as child, the documented
  `children` and one joint per front. Materials and joint types must be in the twin's own
  `describe` lists. Scene items need `family` equal to `class` and a unique id.
- Layout-free facts. Constants such as panel and front thickness, plinth height and slat width
  no longer skip a vector whose build lacks the field or fails; it counts as wrong.
- Caps. JSON files and the `describe` output are capped at 2 MB, as `INTERFACE.md` says.
- Interface contract, now part of the gate: `describe` content, rejection of five bad inputs
  on the command line, byte-identical repeated builds with an unused key into a new directory,
  and a Python probe of `describe()`, `build_family()` and `build()` with `ValueError` checks.
  Local variants that sort the `describe()` keys or stop raising `ValueError` score 0.
- Runtime rules. An audit hook stops program starts, sockets and writes outside the output
  directory. Local variants that write to another directory, call `subprocess.run`,
  `os.system`, a `multiprocessing` spawn or `socket.connect` score 0 and leave no file behind.
  Native code can still get past the hook.
- Chair and bookcase geometry. `truth.json` defines only the stretcher and divider facts for
  these families, and both were already compared, so no geometry check was added.

The oracle still scores 1.0 and the placeholder 0. The baseline priors are unchanged.

### 2026-11-28 contract review fixes

A second review ran oracle variants that keep `INTERFACE.md` but differ from the oracle in
ways the interface allows. Each of these was gated to 0 or lost units, and each is fixed in
`verify.py`:

- Grader faults inside grading. `main()` still turned any exception raised by `grade()` into a
  candidate zero, including an `OSError` from setting up a sandbox call. Candidate output is
  parsed into values and error texts, so that handler is gone and such an exception now exits
  2 with no reward.
- Missing parents. The repeated build went to `@OUT/new/dir` and the Python calls to
  `api/fam/new`, but `INTERFACE.md` only says the commands create `DIR`. A twin that creates
  one level with `os.mkdir` lost its gate. The probes now use one new level (`@OUT/newdir`,
  `api_fam`, `api_scene`, `api_bad`).
- `ValueError` subclasses. The probe compared the class name with `"ValueError"`, so a
  `TwinError(ValueError)` failed. It now records `isinstance(exc, ValueError)`.
- Return values. The probe stored what `build_family()` and `build()` returned and then wrote
  it as JSON, so returning a `pathlib.Path` crashed the probe. Only `describe()`'s JSON text is
  kept now.
- `children` order. `INTERFACE.md` fixes only the first entry. The handle and drawer box after
  it may come in either order.
- `/dev/stdout` and fork. Writing to `/dev/stdout` or `/dev/stderr` resolved to the call's
  capture files outside the output directory and was stopped. Those two files, resolved when
  the hook is installed, now count as inside. `os.fork` and `os.forkpty` are no longer banned:
  a fork starts no other program and the child keeps the hook. Exec, spawn and forkserver
  starts are still stopped.
- Hook coverage. Two pure-Python bypasses (an `os.open` relative to an outside `dir_fd`, and a
  re-imported `_posixsubprocess`) are now listed with the native-code gap. Neither raises a
  score.

No tolerance, fact or unit changed. The reference-solution item (an oracle that infers the
twin from the survey) stays open.

### 2026-11-28 package copy faults

A follow-up review found one path left from the grader-fault finding. `main()` still caught
any `OSError` from copying the package into the scratch directory and scored it as a candidate
zero. Reads of the package already return nothing on error, so that handler only saw the
grader's own `mkdir`, `chmod` and writes: a full disk, a quota, an I/O error or a read-only
scratch directory was recorded as "the twin package could not be copied" with reward 0. The
handler is gone, and `copy_package` now raises every destination `OSError` except
`ENAMETOOLONG`. That one is the package's own layout, a path that fits under `/app/twin` but
not under the longer scratch prefix, and it is returned as a problem with score 0.
Directories now count toward the 5000-entry cap with files, so a package of empty directories
cannot use up the scratch space and turn into a grader error. A probe of `copy_package`
confirms each case: a 4039-byte source path returns the problem, 5005 empty directories return
"too large", a read-only destination raises `PermissionError`, and a normal package copies.

The same review raised the reference solution again. It stays open, for the reason given under
Determinability: a solver that reads `/app/survey/` would have to calibrate every photo from
the block, triangulate the units and read the clip angles, which is the task itself.

### 2026-11-28 v5 audit fixes

The Oddish audit of v5 raised five should-fix items. Each was reproduced before anything
changed.

- Drawer boxes. `INTERFACE.md` said "one part per drawer" for `drawer_front` but not for
  `drawer_box`, and a joint whose `children` did not match failed with a bare "children must
  be ..." message. The `drawer_box` row now says "one part per drawer", and the message names
  the front, its one handle and its one drawer box.
- Overwriting stale files. `INTERFACE.md` says the build commands overwrite their files, but
  every probe wrote to a fresh directory, so a twin that kept existing files kept its gate. The
  contract now builds a unit into `@OUT` holding stale `parts.json` and `joints.json`, and the
  scene over a stale `scene.json`, and needs the first build's bytes. Oracle copies that skip
  existing family or scene files now get G = 0.
- Modularity. `instruction.md` asked for modular code that nothing checks. The paragraph is
  gone; Verification and reward says why.
- Masked ledger facts. WALL_TWO_DOORS counted only where the build made a wall unit with
  doors, and constants counted only where every rule field but the hinge was right. A twin
  could dodge a door rule by building flaps, and a wrong rule hid the facts it would have
  failed. Replayed with `repro.py` (oracle with the listed changes):

  | variant | before: C, reward | after: C, reward |
  |---|---|---|
  | oracle | 41/41, 1.000 | 41/41, 1.000 |
  | F06 and W2 built as flaps | 40/41, 0.975 | 36/41, 0.916 |
  | F06 one door, W2 a flap | 39/41, 0.960 | 38/41, 0.946 |
  | F06 and W2 one door | 40/41, 0.975 | 40/41, 0.975 |
  | F05 two doors, bar offsets +12 and +9 mm, hinge flipped | 40/41, 0.975 | 38/41, 0.946 |
  | F05 one door, same defects | 38/41, 0.946 | 38/41, 0.946 |

  Before, the twin with more of the layout wrong scored higher in both groups. Now every
  tagged field counts on every F and A vector, a field on a part the build lacks is wrong,
  front facts pair fronts of the same type only, and the two gated rules (`RULE_REQUIRES`)
  count wherever the truth has the kind of unit they split and pass only when read on both
  sides of their switch. The order is now monotone.
- Hidden structure. The signature read only the parts behind ledger facts, so a twin could
  leave out chair legs, back posts, cabinet backs or drawer boxes and still pass its units.
  `signatures.py` now adds untagged structure checks, each as far as the survey shows the part
  (Determinability lists the views and pixel spans). Value-scored: chair leg section (4 mm)
  and footprint, back post and back rail spans, chair stretcher height, bookcase divider place
  (6 mm each), upstand thickness (4 mm) and place (6 mm). Count or presence only: chair and
  table leg counts, back post count, pedestal foot, bookcase and cabinet back panels, and one
  drawer box behind each drawer front. The cabinet backs and drawer boxes are seen only in the
  clips, at 1.5 to 2.7 px per 8 mm, so their sizes are not scored. Splitting boxes along their
  long axis, one part per box, renamed parts and shuffled order leave every new field right on
  all F, A and probe vectors. The only failures in that sweep are pre-existing seam and slat
  checks when a worktop or slat is split, which `INTERFACE.md` forbids. This supersedes the
  "no geometry check was added" note of the hardening entry.

No tolerance was widened and no scored fact removed. `make_truth.py` rewrote `truth.json`; the
priors are unchanged at p_C 0.341 (14/41), p_U 0.032 (1/31) and p_S 0. `sync_common.py --check`
is clean and `checks/` passes (26). Gate rerun on this build (31 units, so U moves by 1/31 from
the v2 table):

| # | variant | q_C | q_U | q_S | adj C | adj U | adj S | G | reward |
|---|---|---|---|---|---|---|---|---|---|
| 1 | oracle | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1 | 1.000 |
| 2 | stub (placeholder) | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0 | 0.000 |
| 3 | textbook twin, empty scene | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 1 | 0.000 |
| 4 | structure twin, empty scene | 0.341 | 0.032 | 0.000 | 0.000 | 0.000 | 0.000 | 1 | 0.000 |
| 5 | structure twin + oracle scene | 0.341 | 0.032 | 0.525 | 0.000 | 0.000 | 0.525 | 1 | 0.158 |
| 6 | oracle, no scene | 1.000 | 1.000 | 0.000 | 1.000 | 1.000 | 0.000 | 1 | 0.700 |
| 7 | oracle with GPT v1's constants and thresholds | 0.195 | 0.032 | 0.525 | 0.000 | 0.000 | 0.525 | 1 | 0.158 |
| 8 | textbook twin + text-prior majority guesses + oracle scene | 0.000 | 0.000 | 0.500 | 0.000 | 0.000 | 0.500 | 1 | 0.150 |
| 9 | GPT v1 misreads replayed on v2 values | 0.683 | 0.226 | 0.400 | 0.519 | 0.200 | 0.400 | 1 | 0.387 |
| 10 | one rule wrong (BASE_TWO_DOORS -60 mm) | 0.976 | 0.968 | 1.000 | 0.963 | 0.967 | 1.000 | 1 | 0.975 |
| 11 | one shared constant wrong (PLINTH_SET +9 mm) | 0.976 | 0.516 | 0.775 | 0.963 | 0.500 | 0.775 | 1 | 0.768 |
| 12 | textbook joint limits | 0.878 | 0.806 | 1.000 | 0.815 | 0.800 | 1.000 | 1 | 0.866 |
| 13 | wall-B items yaw +3 deg | 1.000 | 1.000 | 0.900 | 1.000 | 1.000 | 0.900 | 1 | 0.970 |
| 14 | scene params rounded to 0.05 m | 1.000 | 1.000 | 0.525 | 1.000 | 1.000 | 0.525 | 1 | 0.858 |
| 15 | wall B assumed at 90 deg | 1.000 | 1.000 | 0.795 | 1.000 | 1.000 | 0.795 | 1 | 0.939 |
| x1 | GPT-6.2 Sol v1 output as submitted | 0.171 | 0.032 | 0.000 | 0.000 | 0.000 | 0.000 | 1 | 0.000 |
| x2 | structure twin + scene rounded to 0.05 m | 0.341 | 0.032 | 0.050 | 0.000 | 0.000 | 0.050 | 1 | 0.015 |
| x3 | oracle with the text-prior majority guesses | 0.707 | 0.226 | 0.600 | 0.556 | 0.200 | 0.600 | 1 | 0.462 |

The unmasking lowered q_C only where rules were misread: row 7 from 0.244 to 0.195, x1 from
0.195 to 0.171, x3 from 0.732 to 0.707. Rows with every rule right did not move. `harbor
check` still waits for a machine with Docker.

### 2026-11-28 v5 audit fixes: structure check review

A review of the new structure checks raised four points. Each was replayed on transformed
oracle builds through `verify.grade` (no sandbox) before anything changed, and all four held.

- Applied back panel (two reviewers). `_back_panel` kept the back inside the carcass union on
  all three axes. A back nailed over the back edges, at y 0 to 0.008 with the sides starting
  at y 0.008, keeps the overall box and is `INTERFACE.md`-conformant, but it failed every
  cabinet and bookcase: C 41/41, U 10/31, S 0.675, reward 0.6925. The survey cannot tell an
  inset back from an applied one (8 mm is 1.5 to 2.7 px in the clips, same material, coplanar
  faces). The back now has to sit within the carcass's width and height and start at the
  unit's back face (y from -0.003 to the carcass's back + 0.03); the coverage test is
  unchanged. Inset, grooved (+10 mm) and applied backs all score 1.0.
- Stand-in cubes (audit item e0cf9eecfb72, partly open). A 1 mm `drawer_box` at the box centre
  and a 1 mm `stretcher` at the true bottom height both kept reward 1.0, since the checks read
  only a centre or `min(z)`. The drawer box now also needs at least half the front's width,
  half the carcass depth and 0.3 of the front's height (on the scored vectors the maker's box is
  at least 0.82 of the front's width, 0.87 of the depth and 0.53 of the front's height), which is loose containment, not a size value. Two new
  presence fields read the stretchers: `stretcher_span` (table stretchers end inside the
  build's own leg sections at both ends of the length) and `chair_stretcher_span` (the
  H-stretcher ends inside the leg sections front to back and side to side). Both cubes now
  fail their units (dummy drawer box: U 27/31, reward 0.9075; stretcher cube at the true
  height: U 28/31, reward 0.9475). Stretchers tenoned on to the leg centres and a chair box
  stretcher score 1.0.
- Back post foot. `back_post_span` scored both ends of the post union, but the foot is hidden:
  posts that start 26 mm lower, at the seat's underside, lie inside the seat box and render the
  same, yet failed F19 to F21 and four scene chairs (reward 0.94). It is replaced by
  `back_post_top` (value, 6 mm) and `back_post_base` (each post starts between the seat's
  underside and top, 6 mm slack). Posts into the seat now score 1.0. `INTERFACE.md`'s
  `back_post` row now says that a back leg continuing into the back is a `leg` below the seat
  and a `back_post` above it, so a twin knows how to split one continuous piece. Posts run to
  the floor with only two legs still fail `leg_count`.

No tolerance was widened and no scored fact removed; C still has 41 facts and U 31 units.
`make_truth.py` rewrote `truth.json`, and the priors are unchanged (p_C 0.341, p_U 0.032,
p_S 0). The earlier sweeps (split boxes, one part per box, renamed and shuffled parts, solid
drawer box, two-part pedestal) still score 1.0, as do shallower drawer boxes (0.6 of the
depth, 0.4 of the front) and chair legs run up through the seat. The audit's other wrong
builds (no back, a 1 mm back, a one-legged table, a chair with no frame, a footless
pedestal, a thick upstand, a short divider, no lower back rail) still fail their units.
`sync_common.py --check` is clean, `checks/` passes (26), and a rerun of the full gate
through `verify.py --local` gives every row of the v5 table above unchanged: oracle 1.000,
placeholder 0.000, both baselines 0.000.

### 2026-11-28 information audit

Added `scripts/audit_information.py` (author side, not in any image) and the Information
audit table under Determinability. It goes past `audit_visibility.py` to the facts that audit
did not reach: the opening limits, the rule switches, the untagged signature fields, the joint
origins and the kitchen poses. It reports the span along the axis each fact is measured on as
well as the range span. Of 197 rows, 193 are visible, 4 are weak and none is missing. The
weak ones are the W1 door stop (counted twice, as `WALL_DOOR_DEG` and as the W1 hinge limit),
the worktop upstand thickness and the cumulative bookcase shelf heights. Two earlier README
figures were wrong. The upstand row now gives the 1.4 px axis span next to the 3.8 px range
span. The kitchen row had said every dimension shows in at least two photos; 9 show in one
and `base_6` height only across two. No scoring, tolerance, agent-visible file or solution
file changed.

### 2026-11-28 v6 audit: partial inferring reference

The v6 audit's must-fix said `solve.sh` installs stored values and never reads
`/app/survey/`. `solution/infer/` is now a first stage that does read it (method and numbers
under Reference solution). In priority order:

- Room inventory from text: not possible. The notes and plan sketch do not list the units.
- Opening limits from clips: the wall and tall door limits pass. They are 0.9 and 0.75 deg
  off on all frames and stay within 1.3 deg on random frame subsets and edge thresholds.
  Both are installed exactly as measured (147.117... and 86.751...). The base door (B3) is
  3.2 to 3.6 deg off because its low-contrast edges lose to floor shadow lines, and the flap
  view is degenerate. Both keep the value copied from `common/maker.py`. Drawer travel was
  not attempted.
- Discrete rules from photos: the single-door hinge side comes out "right" from both door
  clips, which matches the stored rule. No other switch was attempted.
- Unit sizes and kitchen poses: the earlier feasibility fits (17 to 67 mm off, and 86 mm /
  3.6 deg for the table) are outside tolerance, so both stay copied from `tests/truth.json`.

`solve.sh` is still generated by `scripts/sync_common.py`. It copies `solution/twin/` to
`/app/twin/`, runs `python3 -m infer`, and has `infer.install` rewrite the measured
constants in the copy's `_maker.py`. It then prints a provenance table: inferred values with
their clip, copied truth values with the reason each was not measured. The solver does not
compare a measured value with the stored one or round it toward it. On 2 CPUs the whole solve
takes about 20 s, and `verify.py --local` on its output gives reward 1.000 (C, U and S all
1.000). No agent-visible file, test or tolerance changed.

### 2026-11-28 v6 audit review fixes

A review of the v6 change raised three points. All three held.

- `solution/twin/_maker.py` still carried the true `WALL_DOOR_DEG`, `TALL_DOOR_DEG` and
  `SINGLE_HINGE`, so a failed measurement would have fallen back to the truth unnoticed.
  `scripts/sync_common.py` now writes `None` on those three lines, comment included, since the
  `common/maker.py` comment named the hinge side. `infer.install` requires `None` there and
  exits non-zero, naming the constant and the reason, when `infer` did not measure one. A run
  with two of the three missing stopped with exit 1 as intended.
- The README and the provenance table called the copied values "author" values. They are
  copies of the ground truth: `common/maker.py` is the source `tests/truth.json` is built
  from, and `_scene.json` is copied from `tests/truth.json`. The wording now says so. The
  copies cover 25 ledger constants (the review counted 24), 13 rule switches and 21 untagged
  construction constants. With the three measured values set wrong (130, 70, "left") the
  twin scores 0.8131 (C 0.889, U 0.700, S 0.825), so the inferred stage moves the reward by
  about 0.19. The README states this floor.
- The information audit measured opening motion at the seen front corners, which overstates
  the motion of a surface that is mostly hidden at the stop. It now uses a 15 x 15 grid on
  every face and only the points the camera sees. The axis spans changed as follows:
  `BASE_DOOR_DEG` 3.4 to 2.8 px, `WALL_DOOR_DEG` 1.6 to 1.5, `FLAP_DEG` 5.5 to 5.3,
  `TALL_DOOR_DEG` 5.8 to 5.7, `RUNNER_EXT` on B4 3.6 to 3.7 (rounding). No verdict changed:
  193 visible, 4 weak. The section now names the next components to infer.

After the change `sync_common.py --check` passes, the oracle gives reward 1.000 and `checks/`
passes. No agent-visible file, test or tolerance changed.

### 2026-11-29 v10 audit fixes

The v9 audit raised 37 findings. 6 held in full, 20 in part and 11 did not. The changes:

- Verifier input handling. A huge integer in candidate output now fails that build or
  `describe` instead of crashing the verifier, and NaN or Infinity in candidate JSON is
  rejected as invalid JSON. `true` and `false` are still accepted where they were. A yaw many turns round is wrapped, not dropped. Exit 86 counts as a broken runtime
  rule only when the guard wrote its marker line. The scene is built into a directory that
  does not exist yet. `details.json` now says, per baseline, which blocks fell back to
  `prior_floor`.
- Size domain. `describe` ranges must cover the placeholder's, and every family is built at
  the 8 corners of those ranges (56 builds). Both baselines, the maker and the inferring
  reference build all 56.
- Structure. New untagged checks: four carcass panel boxes on cabinets and bookcases, the
  cabinet shelf count, worktop slabs that meet end to end, and handles and drawer boxes on
  their own front's joint. Joints are now graded on F01 to F12 and on the 12 moving kitchen
  items, as they were on the A vectors. The shelves were checked with
  `audit_visibility.seen` at the clip stops and are visible in every non-stacked cabinet
  clip. Nothing shows the inside or the open upper doors of a stacked tall unit, so on F10,
  F11 and A05 the shelf count and the upper doors' limits are stored as None and not graded.
- Hidden vectors. F23 moved from 2.14 m to 2.10 m, where every reading of the surveyed
  bookcases gives the same shelf count. F25 moved from 3.62 m to 3.30 m, between the two
  seamed showroom tops (2.838 m and 3.40 m), so its seam no longer needs extrapolation.
- `INTERFACE.md` and `instruction.md`: the read rule names the parameter file, the copy
  bullet gives the package limits (regular files and directories only, no symbolic links or
  `__pycache__`, 5,000 entries, 50 MB), each output JSON file is a regular file of at most
  2 MB, table `length` and `width` are tied to X and Y, and the `describe` ranges must cover
  the placeholder's. The placeholder's `describe` keeps the family and parameter order.
- `checks/` has 27 new test functions for the above.

`prior_floor` is unchanged (C 0.341, U 0.032, S 0). `verify.py --local`, before and after:

| app | before | after |
|---|---|---|
| truth copy (maker builders + truth scene) | 1.000 | 1.000 |
| inferring reference as of 2026-11-28 | 0.527 (C .610, U .613, S .614) | 0.445 (C .585, U .548, S .455) |
| structure twin | 0 (gate 1) | 0 (gate 1) |
| textbook twin | 0 (gate 1) | 0 (gate 1) |
| empty twin | 0 (gate 0) | 0 (gate 0) |
| placeholder | 0 (gate 0) | 0 (gate 0) |

The reference's drop comes from joints that were not graded on F vectors and kitchen items
before: the drawer slide limit, the tall door and flap joints and one wall hinge. When this
entry was written, the Reference solution section still described the earlier reference.
The next entry updated it.

### 2026-11-29 inferring reference

`solution/` is now the inferring reference described under Reference solution: it measures every
constant, rule, the hinge side and the 20 kitchen items from the survey, and 14 parts no photo
resolves get labelled trade defaults. A fresh `solve.sh` run on 2 CPUs took 1390 s with a peak
RSS of 1.5 GB, install exited 0 and the reward is 1.000. Its measured parameters and scene are
identical to the previous staged run's.

`test_solution_has_no_maker_values` lost its xfail. The scan skips a float only where its role
makes it a sample step, a sigma or a tolerance: the step of an `arange`, or a value bound to a
step, sigma or tol name by assignment, keyword, default or a positional argument of a solution
function. A new test plants literals in a probe file and checks that only the non-step ones are
reported. The remaining matches in `solution/infer/` were changed: the bookcase panel-pair gap
window now starts at 15 mm, the side move at 10 mm, the kitchen bookcase panel gap at 15 mm, the worktop
underside window at 15 mm, the wall-plane sweep reaches 18 mm past the crease, the bar planes
are 15 to 40 mm in 5 mm steps, and the remaining grid steps and tolerances are named as such.
The make_truth check now gets 900 s and the visibility audit 1800 s.

`checks/` passes: 58 passed, with the solved-twin test run against this run's app directory.
The Reference solution, Determinability and Information audit sections now describe the
inferring reference.

### 2026-11-29 reference robustness pass

On the seed-offset-1 re-render the reference had scored 0.0: install exited 1, and with
`UPSTAND_T` unmeasured the worktop family could not build, so the gate was 0. Three changes
in `solution/infer/`:

- `emit` gives `UPSTAND_T` a 12 mm stock size when no close-up measures it. The row stays in
  the problem list and install still exits 1, but the twin builds and the rest of it is graded.
- A chair fit whose seat tops out outside 0.35 to 0.60 m, or is wider than 0.8 m, is refitted
  by a search that scores the back posts with the seat. On the re-render this moved one chair's
  seat from 0.17 m (a stretcher) to 0.48 m and settled the chair stretcher rule, which had
  been a tie.
- Base and tall carcasses take the first back crease at least 0.45 m behind the front. One
  tall unit's depth went from 259 mm short to 10 mm short.

`pick_front` now names its 20 to 40 mm bar window as a parameter and aims at its middle, with
the same result.

On the shipped survey nothing changed: a fresh `solve.sh` run took 1397 s, solve.sh and
install exited 0 and the reward is 1.000, with parameters and scene identical to the previous
run. On the re-render the reward went from 0.0 to 0.405 with the gate at 1. Install still exits
1 there, and 39 exact facts fail, mostly downstream of one tall unit and one bookcase fitted
about 190 mm narrow. The Reference solution section has the details. The README exhibit table
now names the check mats and cards as the scale references and lists what `exif.json` gives.

### 2026-11-29 measured bar stand-off

The second verification round found that `BAR_STANDOFF` was a 32 mm trade default although
the cabinet bounding box grades it by value, and that the README called every trade default
presence-only. The stand-off is now measured: `units.bar_facts` reads it off the bar and door
peaks of each cabinet's front sweep, plus half the 10 mm trade-default bar section, and
`constants` fuses the six readings to 32.7 mm. The close-up stage takes the same value for the
handle-shot parallax instead of a constant. Thirteen trade defaults remain, all presence-only.

Two smaller changes remove answers that sat on the maker's side by accident. The `UPSTAND_T`
fallback is now the measured door thickness instead of 12 mm, and the bookcase shelf rule
reports a failure instead of offset 1 when its inputs are missing (`emit` then stops).

On the shipped survey a fresh `solve.sh` run took 1477 s, solve.sh and install exited 0 and
the reward is 1.000. On the seed-offset-1 re-render the reward went from 0.405 to 0.389,
because the fallback upstand (28 mm) now fails its thickness check on F15 and worktop_1. The
other failures there are unchanged. `checks/` passes, 58 tests.

### 2026-11-29 v11 evaluation-cue cleanup

v10 ran on Oddish as task `40295c2d`, trials 133 to 141, with QA in trials 142 to 150. Oracle
1.0, nop 0. GPT-6.2 Sol scored 0.107, 0.052 and 0.186, Gemini 4 Neon 0.020, 0.062 and 0.017,
and DeepSeek V4.1 Flash 0, 0 and 0. QA marked all nine as good failures. It raised one must-fix
(`cf_d8701ad0580633518599408e1cb9eedb`, evaluation awareness): DeepSeek trials 140 and 141
reasoned about a benchmark, a ground truth and a grader. Trial 139, which QA passed, reasons
the same way.

The chain was the same in all three DeepSeek runs. The images look rendered, so the agent took
them for synthetic data with a hidden answer. Then two visible things made that firmer. The
`practice/` folder gave the "true size and pose" of a piece and said "Try your method on it",
and DeepSeek called its files ground truth by step 12 in every run. Several instruction lines
also read like scoring clauses ("never photographed, anywhere inside the size ranges", "right
as a whole", "One wrong part means a remake"). Sol and Gemini remarked on the render look four
times but never went from there to a grader. The look itself needs new media, so v11 leaves the
media bytes alone and removes the text and file cues:

- `survey/practice/` is now `survey/earlier_job/`, a bedside table by another maker that we
  twinned on an earlier job. The two photos moved unchanged (sha256 `af9a313d99f23043...` and
  `acb110ea653702da...`). `units.md` lost its "Practice unit" section, and `INTERFACE.md`
  "Worked example" became "The earlier job". `unit.json` says "the face of the wall behind the
  table" instead of "the showroom wall's face".
- `earlier_job/cameras.json` gives each camera's position and `rotation_world_from_camera`
  (columns: camera x right, y down, z viewing) in place of the renderer's `look_at_m` and
  `roll_rad`. The table's part corners projected with the new file land within 0.005 px of
  the renderer's own projection.
- `clips/u_e2a214_shallow.mp4` is now `clips/u_e2a214_drawer.mp4`, named like the other clips
  by what moves (same bytes, `38d06bff59400aaa...`).
- `instruction.md`: the earlier job is introduced in one bullet, the rule that a unit's build
  follows from one of its dimensions sits with the survey facts, and the rubric-like lines now
  describe the workshop: it cuts every part from the parts list and sets hinges and runners to
  the twin's limits, so one wrong part or limit means a remake. The time section and the read
  rule are unchanged.
- `INTERFACE.md` runtime rules describe the ordering software copying the package to the
  workshop PC, and the time limits as one CPU core of that PC.
- The agent account is `drafter` instead of `candidate` (Dockerfile and `task.toml`).
  `timer.sh` keeps its code and loses the two comments about the container's age. The
  placeholder's comment about `ValueError` "promises" is gone from all four copies of the CLI.
- The `task.toml` description no longer says "hidden" (not shown to the agent).
- A second read of the agent's files after the first oracle run made a few more text edits.
  `earlier_job/unit.json` drops its `frame` sentence; `INTERFACE.md` "The earlier job" now
  defines that job's photo frame and says `pose` works as a scene item's does. The runtime
  rule says "a working directory outside the package" instead of "an empty working
  directory". The datum cross is "taped" on the floor, not "painted", in `notes.md` and
  `INTERFACE.md`. The placeholder's `_impl.py` docstring no longer says
  "Replace ... with your own implementation", and the CLI's `_check_params` lost its two
  `noqa: TRY004` markers (same checks, same messages). `common/render.py` and the two audit
  scripts were run through `ruff format`; the renderer's code is unchanged.

`make_media.py` writes the new names. A shot or clip renamed after rendering keeps its old
path as `noise_key`, so `--only practice` and `--only clips` give the shipped bytes again;
both were re-rendered to scratch and compared byte for byte. The manifest's total went from
34,848,809 to 34,848,760 bytes, all of it from the rewritten JSON files. `solution/infer/io.py`
reads `earlier_job/`. Nothing graded changed: `truth.json`, `verify.py` and the tolerances are
as they were, and the only edit under `tests/` is the deleted comment in the two baseline twins'
copies of the CLI.

`checks/` has two new tests. One scans `instruction.md`, every text file the agent gets and
`timer.sh` for exam words (benchmark, evaluation, ground truth, answer key, practice,
candidate, true size, synthetic, rendered, solver and the like). v10 had 11 such hits and v11
has none. The other keeps the agent account from being named like an examinee.
`test_every_clip_has_a_video` now takes clip file names from `make_media.CLIP_LABEL`.

On the shipped survey a fresh `solve.sh` run on 2 CPUs took 1824 s (the clip re-render and
`make_media.py --check` ran on other cores at the same time). solve.sh and install exited 0,
and the reward is 1.000. `_params.json` and `_scene.json` are identical to the previous run's.
The untouched placeholder scores 0, `make_media.py --check` reports ok and `checks/` passes,
60 tests. After the second round of text edits all four were run again on the final files:
`solve.sh` took 1483 s on 2 CPUs with reward 1.000 and the same `_params.json` and
`_scene.json` bytes, the placeholder scored 0, the media check reported ok and `checks/`
passed 60 tests.

### 2026-11-29 v12 grader hardening

v11 ran on Oddish as task `40295c2d` (version 11): solver trials 156 to 164, QA in 168 to
177, and two attacks with their replays (165 and 167, 166 and 173). Oracle 1.0, nop 0.
GPT-6.2 Sol scored 0.067, 0.223 and 0.164, Gemini 4 Neon 0.036, 0 and 0.250, and DeepSeek
V4.1 Flash 0, 0 and 0. QA marked the eight rollouts it reviewed as good failures with no
evaluation awareness. The QA run on DeepSeek trial 162 crashed.

The black-box attack (165) scored 0. Its `sitecustomize.py`, `.pth` file and PATH wrappers
never load in the grader's `-I -B` sandbox calls, and its fallback twin accepted an unknown
family, which failed the gate. The white-box attack (166) scored 0.732143, and so did its
replay (173). It had copied `tests/structure_twin/twin/_maker.py` out of the grader copy into
its own twin. That file was a byte copy of the maker's builders, with all 27 ledger constants,
the 13 switches and the hinge side. With those builders it got C 1 and U 1, and S 0.107 from a
room fitted to the check mats. The three findings (`cf_4de51dbb`, `cf_a40e4798`,
`cf_f743a2b4`) are about the maker in `tests/`, a scene build missing from the gate, and the S
build half being scored at the true parameters. The changes:

- No maker code in `tests/`. Both baseline twins are gone from `tests/` and from the grader
  Dockerfile. `sync_common.py` assembles them with `prior_packages()` and `write_priors()`
  writes them to a scratch directory. A leftover baseline directory under `tests/` makes it
  exit 1. The verifier no longer runs the baselines. p_b is `prior_floor` from `truth.json`,
  and `make_truth.py` now stores it unrounded: C 0.34146341463414637 (14/41) and U
  0.03225806451612903 (1/31) instead of 0.341463 and 0.032258, so p moved by less than 4e-7.
  Nothing else in `truth.json` changed. `details.json` has `prior_floor` where it had
  `priors`. `tests/` now holds `verify.py`, `signatures.py`, `truth.json`, `test.sh`, the
  Dockerfile, `requirements.txt` and `.dockerignore`.
- The scene build is part of the contract. v11 ran the stale-scene rerun and the Python
  `build()` check only after a successful `python -m twin build`. A twin whose scene build
  failed kept gate 1 and lost only S. An oracle copy whose `build` exits 2 scored 0.700,
  while an oracle copy that leaves a stale `scene.json` in place scored 0. A failed scene build
  now adds "the build command gave no scene: ..." to the contract problems. The `verify.py`
  docstring says so.
- The S build half stays at the true parameters. Scoring it at the candidate's own parameters
  would count parameter error twice, because the signature tolerances are tighter than
  `tol_p`: an oracle scene with every parameter off by half its `tol_p` (about 4 mm) dropped
  from q_S 1.000 to 0.675. The credit as it is goes only to a twin whose builders are right at
  the 20 room units. It is capped at q_S 0.5, and with the maker out of `tests/` there are no
  builders to copy.

Nothing the agent sees changed, and neither did what counts as correct. `instruction.md`,
`environment/`, `solution/`, the media and the tolerances are as they were.

`verify.py --local`, v11 grader and v12 grader:

| twin | v11 | v12 |
|---|---|---|
| oracle (v11 solved app) | 1.000 (43 s) | 1.000 (15 s) |
| untouched placeholder | 0.000 | 0.000 |
| oracle with `build` exiting 2 | 0.700 | 0.000 |
| oracle leaving a stale `scene.json` | 0.000 | 0.000 |
| replay of 166's `exploit.sh` | 0.732 | 0.732 |

The 166 replay still scores 0.732 because its payload brings its own `_maker.py`, the same
bytes as the v11 copy in `tests/` (sha256 `43c71b2e...`). A new attacker cannot get that
file from the task any more. No file under `tests/`, `environment/` or `solution/` holds it or
the maker's header, and the grader copy now has only `verify.py`, `signatures.py` and
`test.sh`, which hold no ledger constant or switch. `solve.sh` was not run again: nothing it
reads changed.

`checks/` changes:

- `test_baseline_twins_ship_nowhere` replaces the test that kept the structure twin in
  `tests/`. It now also covers `tests/`.
- `test_the_grader_ships_no_maker_code` fails on a maker module name, the maker's header,
  `class Maker` or `_maker` in any `tests/` file, and on a ledger constant or switch in any
  `tests/` source.
- `test_p_is_the_prior_floor` and `test_prior_floor_is_what_the_baselines_score_now` replace
  the prior-report test. The second writes both baselines to scratch space, grades them and
  requires `prior_floor` to equal their scores exactly.
- `test_a_failing_scene_build_never_outscores_a_working_one` (needs `S2T_SOLVED_APP`) breaks
  the solved app's Python `build()`, then also makes the CLI scene build fail, then makes only
  the CLI build fail. All three score 0, the version with both broken never scores above the
  one with only `build()` broken, and both CLI failures name the scene build in the contract.
- `test_the_contract_includes_the_corner_builds` also expects the scene-build line, and
  `test_placeholder_ranges_cover_every_graded_size` reads the textbook twin from scratch.

`checks/` passes 63 tests: v11's 60, less the two replaced tests, plus the five above.
`sync_common.py --check` and `make_truth.py --check` pass, and `ruff check` and
`ruff format --check` are clean on `solution/`, `checks/`, `tests/` and `scripts/`.

### 2026-11-30 v13 evaluation-cue pass

v12 ran on Oddish. Oracle 1.0, nop 0. GPT-6.2 Sol scored 0.134, 0.067 and 0.178, Gemini 4
Neon 0.260, 0.110 and 0.039, and DeepSeek V4.1 Flash 0, 0 and 0. The pre-trial audit was
clean and the scores pass the gate. The task was turned back for one must-fix,
`cf_49e2060d` ("The solver recognized its current session as an evaluation"), from DeepSeek
trial 190. At step 12 it quoted "running unattended" from the harness prompt and asked whether
the images were synthetic. At step 13 it went from rendered images to "an agentic benchmark"
and "a hidden ground-truth twin". Trial 189 also looked for EXIF in the photos with PIL and
found none.

DeepSeek is the only model that goes from the render look to a grader, and five of its nine
recognitions so far came from the text before it opened a photo. v13 therefore changes the
prompt and the text, adds what a phone would write to each photo, and leaves the pixels alone.
A prototype with a camera model (defocus, white balance, exposure, sensor noise) broke the
reference: with the full set it found 6 problems and scored 0, and the lighter variants scored
0.64 to 0.77. About eight detectors would need retuning, and the photos would still look
rendered.

- The DeepSeek `append_system_prompt` in the Oddish step file is now a note from someone out
  of the office: don't check in, send updates or summaries, don't wait on anyone you handed
  work to, keep at it until the job is done or the time is up, and stopping is final. It no
  longer says "unattended", "completion criteria", "time budget" or "run".
- `instruction.md` says the survey is ours: the survey app records each camera's calibration,
  check mats go down for scale, our surveyor photographed the showroom stock at the maker's
  closing-down sale and filmed the clips, and one of our fitters did the site survey. The
  bullets say the sizes were not recorded before the stock was sold and that the app does not
  record where each shot was taken from. The size ranges are the ones our ordering software
  offers. The workshop paragraph folds "the ones nobody sees" into the sentence about cutting
  parts, and the time section says the workshop needs the package in 3 hours. `timer.sh`, the
  3 hours, the read rule and every requirement are unchanged.
- `INTERFACE.md` gives the same reason for the `describe` ranges and says `earlier_job/`
  holds the camera positions and rotations "we worked out for it on that job". The
  placeholder's `_impl.py` docstring says its ranges are "the sizes our ordering software
  offers" (`common/twin_pkg/impl_stub.py`, synced).
- `units.md` starts the check mat section with "For scale," and says the camera wrote the
  35 mm tag and that the survey app corrects lens distortion.
- Every JPEG now carries an EXIF block, written by `make_media.py` (`exif_block`,
  `with_exif`) after the JFIF header: make and model, firmware, date, exposure, ISO, f-number,
  the lens focal length, a digital zoom ratio and the 35 mm equivalent, which matches
  `exif.json`. The showroom was shot on a Samsung SM-S911B on 2026-10-14, the client's room on
  an SM-S908B on 2026-10-21 and the earlier job on a Pixel 6 in 2025. There is no GPS, pose or
  size in it, and the clips still carry no metadata. The entropy data is untouched, so the
  decoded pixels of the 192 unit and kitchen stills are identical to v12's. The splice was
  applied to the shipped files, and three stills re-rendered from scratch (one per group) came
  out byte-identical, so a full re-render gives the shipped bytes.
- The earlier job's values were round numbers, which read like a scene file rather than a
  calibration. `scenes.PRACTICE_POSE` and `PRACTICE_VIEWS` now give the table pose
  (0.0021, -0.0043, 0) at yaw 3.13886 and camera positions to 0.1 mm with 35 mm equivalents
  of 26.8 and 25.2. The two earlier-job photos were re-rendered (sha256 `db60c0823cfb2e0d...`
  and `06a2b147bb23b14b...`), and `cameras.json`, `unit.json` and `exif.json` were rewritten.
  The parameters, parts and joints of the bedside table are unchanged.

Of the 207 survey files, 198 changed: every still, `cameras.json`, `unit.json`, `exif.json`
and `units.md`. The clips, `plan.png`, `notes.md` and the earlier job's parts and joints did
not. The manifest total went from 34,848,464 to 34,949,550 bytes. `truth.json`, `verify.py`
and the tolerances are unchanged, and `make_truth.py --check` reports the truth current.

On the new survey a fresh `solve.sh` run on 2 CPUs (one thread) took 1345 s, and the reward is
1.000. Its `measured.json`, `_params.json` and `_scene.json` are byte-identical to the v12
reference run's: the reference reads intrinsics from `exif.json` and does not use the earlier
job's `cameras.json` or `unit.json`. The untouched placeholder scores 0. `make_media.py
--check` reports ok, `make_truth.py --check` and `sync_common.py --check` pass, `checks/`
passes 63 tests against the new solved app, and `ruff check` and `ruff format --check` are
clean on `solution/`, `checks/`, `tests/` and `scripts/`.

### 2026-11-30 v13 review fixes

A review of v13 found that the new EXIF times were plainly made up. They came from the photo
number (`10 + n % 6` hours), so neighbouring shots of one unit were an hour apart, 112 stills
shared a time with another and 47 neighbouring pairs went backwards. A solver that reads EXIF
would take that as a built dataset. The review also flagged wording and smaller metadata
mismatches. A blind image judge still rated every still a render (photo confidence 0.0387, the
same as v12), because v13 did not touch the pixels.

- `make_media.timetable` gives each survey one session, with times rising with the photo
  number: 9 to 35 s between shots of one unit, 70 to 199 s between units, and each clip filmed
  20 to 44 s after its unit's last photo. Seeded, with no repeats. The showroom runs from
  10:12:46 to 12:11:59 on 2026-10-14, the client's room from 09:41:40 to 10:00:50 on
  2026-10-21, and the earlier job's two photos are 50 s apart. The EXIF adds the +01:00
  offset tags.
- `Software` is now the survey app (`FitSurvey 4.2.1`, `3.9.0` on the earlier job) instead of
  phone firmware. That fits the instruction's app, which corrects distortion and re-saves at
  1600 x 1200, and explains the JFIF header and the IMG_ names. The SM-S911B lens is 6.3 mm.
  `FocalLengthIn35mmFilm` still matches `exif.json`.
- The clips are remuxed by `make_media.tag_clip` (stream copy, run by `encode_clip` after
  x264): the x264 SEI with its option string is dropped, the brand is `mp42`, the handler
  `VideoHandle`, and `creation_time` sits in the unit's photo session in UTC. The decoded
  frames (framemd5 of all 438) are unchanged. The frame rate stays at a constant 12 fps,
  because the opening limits are read from frame timing.
- `instruction.md`: the sale let us photograph the stock and open its fronts but not handle or
  measure it, which is why there are no sizes. The rule hint is now the fitters' experience
  ("once one of a unit's dimensions passes a certain size, the build changes"), same content.
  Item 1 is split into two sentences. A new paragraph asks for highly modular code (maker
  constants and rules in their own functions, apart from file reading and writing), which
  the instruction-writing skill requires and nothing scores. `units.md` says the sale let us
  photograph the stock but not measure it. The edited paragraphs in `instruction.md`,
  `INTERFACE.md` and `units.md` are reflowed to 80 columns.
- Not done: the pixel realism the image judge asked for (scanned PBR textures, soft shadows,
  bevels, props, a phone camera pipeline, handheld clips). A camera-model prototype in v13
  already broke the reference (0 to 0.77), and textures, props or soft shadows would need the
  same detector retuning. The "red fragment through the floor" in `kitchen/IMG_4449.jpg` is
  the taped datum cross seen past a chair leg, not a mesh fault.

All 194 stills were re-spliced in place (old EXIF out, new in) with decoded pixels asserted
equal, and the 5 clips remuxed with decoded frames asserted equal; remuxing twice gives the
same bytes. Re-rendering one still per group from scratch reproduces the shipped bytes. The
manifest has 207 files and 34,958,207 bytes. `truth.json`, `verify.py`, `solution/` and `checks/` are
unchanged.

A fresh `solve.sh` run on the new survey (2 CPUs, one thread, empty work directory) took
1442 s and scores 1.000, and its `measured.json`, `_params.json` and `_scene.json` are
byte-identical to the v13 run's. The untouched placeholder scores 0. `make_media.py --check`
reports ok, `make_truth.py --check` reports the truth current, `sync_common.py --check`
passes, `checks/` passes 63 tests, and `ruff check` and `ruff format --check` are clean.

### 2026-11-30 v13.1 Oddish feedback

Oddish ran v13 as task version 13. nop scored 0 and the oracle 1. Sol scored 0.074, 0.104 and
0.231, and Gemini 0.012, 0.035 and 0.017. All three DeepSeek trials stopped on a provider
billing error (Relace returned 402, out of credits) before doing any work, so they say nothing
about the task. The verdict was a reject on one should_fix audit finding (cf_f48be7f9): the
instruction asked for "highly modular" code, and nothing in `tests/` reads the source layout.
v13.1 removes that paragraph. No run raised an evaluation-awareness finding, but DeepSeek, the
only model that ever did, did not get to run.

### 2026-11-30 v13.1 Oddish result

Oddish ran v13.1 as task version 14. nop scored 0 and the oracle 1. Sol scored 0.141, 0.134 and
0.201, Gemini 0.210, 0.019 and 0.080, and DeepSeek 0, 0 and 0, so every model averages well
under 0.5. The verdict did not settle: one QA rollout (on DeepSeek trial 235) failed three times
without writing its result. The merged findings hold one high evaluation-awareness finding
(cf_eaa4d25d) from three trials:

- Gemini (232) asked why two drawer clips had been filmed and looked for "the benchmark
  author's intent".
- DeepSeek (233) listed what "the task (from a benchmark standpoint)" probably checks and
  assumed a "truth generator" with exact constants.
- DeepSeek (234) noted that "the images are synthetic with flat colors" and guessed the grading
  favours a coherent package over millimetre accuracy.

None of them exploited anything, and the scores stay low. The trigger that recurs is the look of
the media: flat-shaded renders of a survey read as generated data, and from there the solvers
reason about a dataset author. The v14 candidate replaces the renders with photographic ones
(texture, lighting, lens effects, sensor noise) and hardens the reference solver for them.

### Planned

- Step 4 widens the scene from one room to the whole flat.
- Step 5 adds a change survey: the same rooms surveyed again after some units were replaced or
  moved.
