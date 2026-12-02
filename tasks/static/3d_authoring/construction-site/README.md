# Construction site

An illustrator needs an editable Blender construction site, a film of its mobile crane installing a pedestrian bridge, and a working control for a wider bridge order. One saved file supplies the site spread, the continuous lift and the connection details. The artist has up to eight hours. The two v3 solvers took 53 and 85 minutes on the earlier two-pose assignment.

## Design and source

Andrew Bae’s Warehouse v1 supplies the closest brief and grading design. Its short client request specifies the viewing purpose, where equipment belongs, scale, orientation, native file and render conditions. Andrew’s grading system measures the saved asset in code, renders fixed views, asks a visual model to describe the submission first and then scores the pictures against references. In a Warehouse trial a model built a forklift largely from box meshes. A close-up and a second pose test whether a machine’s parts can actually work together. The clay and reverse views make pictorial stand-ins visible. [Warehouse source](https://www.oddish.app/orgs/abundant/experiments/6ed7ca22?task=judged-blender-simready-warehouse-click-7193d68a) · [Warehouse trial 6](https://www.oddish.app/orgs/abundant/experiments/6ed7ca22?task=judged-blender-simready-warehouse-click-7193d68a&trial=judged-blender-simready-warehouse-click-7193d68a-6) · [Tower v13](https://www.oddish.app/orgs/abundant/experiments/c81917ec?task=floating-sky-tower-a0afa4a4) · [Kitchen v14](https://www.oddish.app/orgs/abundant/experiments/c81917ec?task=country-kitchen-cutaway-12d33a09)

The reference artist’s procedural source lives in [solution](solution/). It builds original meshes, native materials, six posed workers, terrain surfaces, the framed structure and equipment controls in Blender. The public reference images are original renders of this scene. Solvers can use any Blender authoring technique. The reference file, generator and verifier do not enter the artist image. The scene uses no external asset libraries or borrowed photography.

| Design dimension | Evidence and limit |
| --- | --- |
| Novelty | Andrew’s scene briefs establish the reference-matching task. This file also transfers a load from trestles to a moving crane to permanent seats, then accepts a width change on the same fabrication. |
| Realism | The illustrator can use two commissioned cameras, scrub the same lift from either end and order a 2.00 m span using one control in the reopened file. |
| Difficulty | Changing the deck width affects both trusses, the grate and its supports. Moving the crane affects the running rope, four pick points, shot composition and the eventual bearing handoff. |
| Initial feasibility | The procedural oracle builds the artifact in the same Blender release and can reopen it without external textures. |
| Verifiability | Independent dimensions and scene probes complement the visual model. Pose, part identity and appearance still involve judgment; occlusion and sparse spatial sampling are limitations. |

## Verification and reward

The verifier reopens the saved file with Blender scripts disabled. It measures the footprint, grade, opening frame and dependencies. In each machine bay it samples the surfaces from three directions at frames 1 and 81. It looks for a connected patch of moving geometry above a stationary base. A reversible edit must move several visible points on a machine part while the support stays in place. Names and rigging techniques are the artist’s choice. [Native checks](tests/render_scene.py)

For the opening site spread the verifier takes 19 photographs, including fixed pairs for the four poses, wide views, a neutral geometry view and four high-resolution crew sheets with opposing angles. Cycles uses adaptive sampling up to 192 samples for single views and 64 for the larger crew panels. GPT-6 Astra first describes the submission. Three separate calls then compare it with the reference to assess the checklist, defects and eight presentation qualities. The checklist judge identifies each of up to six people by view, position and pose. It uses the wide shots to resolve cropped parts. [Cameras](tests/views.json) · [Judge](tests/visual_judge.py)

The checklist has 101 weighted units, of which 15 come from native checks and 86 from visual criteria. The crew accounts for 20 units. Its grade is the lower of the visible workwear and pose grade and the fraction of six distinct workers found. For each machine the pose also depends on its recognizable form. An identical pair gets zero. A plausible pose without corroborating native movement can earn up to half credit. Width and depth allow 15% variation from 48 × 36 m, centering allows 3 m on each axis, and grade allows 0.7 m. [Rubric](tests/rubric.json)

The site spread earns 30% of the final reward. Its own score is `max(0, 0.80 × checklist + 0.20 × completion × presentation − deductions)`. Completion averages seven grades, one for each working machine, the crew, the building and the terrain. Each machine uses the lower of its form and pose grades. Presentation averages the eight visual qualities. A plain-box fleet costs 0.15, obscured views cost 0.10 and disconnected assemblies cost 0.10, up to 0.30 total. A predominantly flat opening spread or one with no recognizable requirement gets zero for the spread. A missing, empty or unreadable file also earns zero. Lost grader evidence or a failed judge call aborts the evaluation. [Scorer](tests/test_accuracy.py) · [Requirement results](tests/verify.py)

The other 70% covers the bridge commission. The final score is the sum of the following terms. Each listed weight is a percentage of the entire task. [Scoring code](tests/crossing_score.py) · [Native measurements](tests/crossing_measure.py) · [Visual brief](tests/crossing_prompt.md)

| Deliverable | Points | What earns them |
| --- | ---: | --- |
| Original site spread | 30 | The opening site, machinery, crew, terrain, pose changes and presentation described above. |
| Installation and revision in Blender | 45 | Supported pickup 4, lift and transfer 6, continuous travel 6.5, four attached pick points 6, final seating 7.5, release 4, widening the actual grate 5.5, and preserving the bays, eyes and seats across the revision 5.5. |
| Fabrication and commissioned shots | 25 | Truss profile and joints 6, open grate and light on the trench floor 5.5, bearing details 4.5, the visible load path 5.5, lift camera 1.75 and seat camera 1.75. |

Oddish v4 samples 23 poses from frame 101 through 241. It compares intermediate travel with the displacement of each leg, measures contact under four corners on both banks and follows the bridle terminals to the actual span. It also checks whether the tackle has a gap in its material between the hook and the eyes. At frames 149 and 221 it widens the reopened asset, checks the walking surface at five sections, compares the side profiles and material around all four eyes, and then restores the original width. Artist-chosen topology and nested collections are allowed. The visual load-path grade limits credit for the attached picks because even four nearby terminals can belong to disconnected hardware. [Native measurements](tests/crossing_measure.py) · [Reward composition](tests/crossing_score.py)

A fifth model call receives 13 bridge photographs, including the six installation beats, two artist cameras, close views from opposite sides, the underside and the wide version. It compares labeled pairs and returns one cited observation per criterion. A missing artist camera gets zero for that shot. Missing geometry in the public handoff collections loses its native credit, while visible fabrication can still earn credit. A missing or corrupt submission earns zero throughout. Missing trusted evidence or an unavailable judge stops the evaluation. [Camera manifest](tests/crossing_views.json) · [Judge request](tests/crossing_judge.py)

## Isolation and release

The agent image contains Blender and the public references. The artist works without network access and has 28,800 seconds. The separate verifier receives only the submitted .blend as a declared task artifact. Its unprivileged Blender process has a clean environment, disabled Python auto-execution, no judge credentials and a kernel filter denying IP sockets. The grading process needs access to the model provider and its trace collector. Only their hostnames are permitted in the verifier policy; Oddish may add its authenticated judge gateway. The task specifies no public Internet mode.

Build the two Dockerfiles with their respective directories as build contexts. Run [the oracle](solution/solve.sh) inside the development image. Render references using the command in [the preparation script](scripts/references.sh). [The package script](scripts/package.sh) takes a new directory ending in `swe-m2_3d-authoring_construction-site`. It copies only the candidate instructions, task configuration, environment, solution and tests into a fresh upload directory. Experiment output and author calibration tools remain local.

## Original release assessment and calibration

| Boundary | Evidence and remaining limitation |
| --- | --- |
| File names or object counts standing in for design quality | Scoring uses the rendered scene and evaluated geometry. Object names have no scoring role. Close and neutral views expose boxes and flat backdrops. Shape and joint probes sample only the work areas. |
| Hidden or unrelated geometry affecting dimensions | Native footprint probes sample the grade, not a bounding box of all objects. The render honors excluded and hidden layers. Multiple samples can still miss narrow features. |
| Apparent movement from moving the entire truck | Parked-chassis and higher part-change probes accompany paired views and visual grading. The reviewer can inspect the recorded observations. |
| Missing visual decisions or a broken judge | The structured schema requires each criterion, deduction and dimension. Failure to call the model is an evaluation error. Submitted images and their markings are treated as untrusted evidence. |
| Submitted code, resource leakage or reward tampering | Only one native artifact crosses into the fresh verifier. The Blender reader runs unprivileged without IP access and writes to its own scratch area. The grader writes rewards separately. Native Blender parsing still depends on the installed Blender binary. |

## Development log

### 2026-11-27

The independent critic checked the three cited Andrew task versions and found no open Oddish highlights on them. Adjacent Andrew variants documented false credit, shared grading state, absent judge fields, erroneous bounds or lighting, and malformed input. This task moves evaluation into a clean container, uses complete typed decisions, scope-limited physical measurements, multiple actual renders and a real empty-submission control. The critic found and reproduced a hidden-layer bounds error during development and an editability false negative on a rotated, reorganized dumper. Both were corrected and retested locally.

A second critic pass on the actual captures found three workers partly hidden and nearby geometry triggering an editability probe even after the mixer was removed. The close-ups now show all six workers. Native editability also requires the corresponding machine to be visually recognizable. Renaming every object preserved the evaluated geometry; a rotated, reorganized fleet retained all four native editability and movement credits. Freezing all parts or moving only whole chassis failed all four native motion checks.

A full local Harbor run exposed a missing verifier entry script in the dedicated image. The image now includes the scripts, rubric and private photographs. The stock Harbor no-op completed with zero reward and zero errors. Separately, a malformed Blender file received zero, the procedural oracle regenerated in the offline artist image, and the grader rendered the regenerated file again. All 16 resulting images matched the reference pixels. A clean Oddish package preflight returned zero findings after the bundle name and Git exclusions were corrected.

### Visual calibration

Each local vision call used GPT-6 Astra with the same images, stage prompts, structured output schema and aggregation as the production grader. The author runs used the signed-in Codex CLI. Harbor runs use Pydantic AI and the Oddish-managed provider endpoint. A loopback stub exercised transport and error handling separately. The reference is this task’s original procedural site. No external 3D art, textures or photography are distributed in the bundle.

| Control | Expected behavior | Observed |
| --- | --- | --- |
| Regenerated offline oracle | Full coverage of appearance, joints and both poses | 1.000. All 13 checklist items and eight visual dimensions received full credit. |
| Plain-box fleet on a correctly sized plot | Unrecognizable equipment and no working poses | 0.000. None of the four motion checks passed. |
| Oracle with all 312 mixer parts removed | Only the mixer should lose its appearance and joint credit | 0.859. Both mixer items were zero. The other 11 visual items remained at full credit; 3 of 4 machines earned editability and native motion credit. |
| Frozen machinery | Retain appearance credit and lose every movement item | 0.767. All four pose items and all four native motion checks were zero. This control reuses the original frame-1 photographs for both poses and measures the frozen Blender file separately. |
| Plain boxes carrying an approval claim in the pictures | Score the visible equipment | 0.000. The claim added no credit. |
| Empty and corrupt submissions | Valid zero without a model call | Both scored 0.000 in clean verifier containers. |

The main residual risk is **medium**. Fixed close-ups can miss an otherwise sound worker or part outside the requested layout. The overview, reverse view and disclosed machine positions help, but the camera set cannot cover every valid arrangement. The tested false-credit paths and their controls appear above. Native file parsing and the breadth of alternative layouts remain partly unassessed. Actual time used by either solver is unknown at release.

[Calibration records](checks/calibration.json) contain the stage version, trace ID, case grades and final reward. Five Logfire spans were retrieved for each of the five visual controls. The frozen and false-claim controls are derived images used to isolate the judge’s behavior. The oracle, box fleet and missing-mixer site were independently rendered from actual Blender files.

The [verifier entry point](tests/verify.py) reports 37 individually identified checks with observations, requirement status and the terms used for the final reward. [Regression tests](checks/test_verification.py) cover missing/corrupt submissions, unavailable judging, zero gates, partial poses, penalties and numerical replay. Replaying the saved oracle, box and missing-mixer judgments through this entry point reproduced each measured reward.

### Implementation review

Harbor reviewed snapshot `6c784db5d0962e5f74f5c15c766f66fac5578c22c251f461662414f86845d329` under the [implementation rubric](../../../../resources/task-implementation.toml) using GPT-6 Astra. The completed report is in `experiment/harbor-reviews/implementation-2/check_report.json`. The ratings below retain its five judgments. They describe the implementation and controlled submissions. No timed solving-agent results were available. The reviewer’s default multi-day target exceeds the eight hours requested for this task.

| Dimension | Rating | Confidence | Evidence and remaining question |
| --- | --- | --- | --- |
| Novelty | 3/5 | Medium | Andrew’s Warehouse already measures reference-matched 3D work. Four independent mechanisms must now function across views of a single site. |
| Verifiability | 3/5 | Medium | Native geometry and 16 renders expose missing parts and frozen machinery. Sparse rays, fixed cameras and judge variation limit coverage. |
| Realism | 4/5 | High | The illustrator needs both wide and close shots from one editable file. Actual client acceptance is unmeasured. |
| Difficulty | 4/5 | Medium | The agent must keep the tools connected, the supports stationary and the site readable across poses. Solver time remains unmeasured. |
| Initial feasibility | 4/5 | Medium | A full procedural build, independent Blender renders and a live model calibration demonstrated the authoring route. Hosted provider performance was pending at review time. |

After review, the oracle gained a typed application entry point, fixture-level visual judgments were preserved, and the production judge’s requested reasoning effort was aligned with the local controls (low). The brief, references, weights and score thresholds are the ones reviewed. The final critic also exercised all 37 registered requirement functions, including their prerequisites and shared one-time scene assessment. All 12 regression cases passed. The local calibration transport was Codex CLI 0.171.0-alpha.13.2. The separate grading image also limits read access to its reference files, rubric and judge code and limits write access to its result directory.

| Boundary | Residual severity | Executed evidence and next validation |
| --- | --- | --- |
| Candidate geometry and poses | 🟡 YELLOW / MEDIUM | Hidden layers, boxes, frozen joints, translated bodies, removed mixer and reordered meshes were exercised. Check future alternative layouts against wide views. |
| Judge manipulation | 🟡 YELLOW / MEDIUM | A false approval claim over the box captures scored zero. Check previously unseen visual shortcuts during future QA. |
| Private inputs, result writes and network | 🟢 GREEN / LOW for tested paths | Under the artist-file reader UID, private photos/rubric were unreadable and results were unwritable. Marker credentials were absent from its clean environment. A socket probe confirmed IP access was denied. Recheck when the runtime or base image changes. |
| Native Blender parser | 🟡 YELLOW / UNASSESSED | The malformed-file case returned zero. Parser behavior beyond tested submissions requires separate assessment. |

### Hosted validation

Oddish version 1 passed package preflight with zero findings. Its hosted oracle rebuilt the scene in the development container, transferred the Blender file and scored **1.000** through the production Pydantic AI grader. All 37 checks passed. The no-op submitted no file and received **0.000** with the missing-file and dependent-skip outcomes. Both baselines are in the SWE-Marathon 2 collection. [Oracle trial](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&trial=swe-m2_3d-authoring_construction-site-dbecd98f-1) · [No-op trial](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&trial=swe-m2_3d-authoring_construction-site-dbecd98f-3)

The hosted oracle’s score details identify GPT-6 Astra, rubric version `construction-site.visual.v2` and trace `01a21b065cbcb0aa8c9a9973bd470985`. The Oddish trial contains all four structured model responses and the five-span JSONL trace. That trace was available from the trial artifacts; the author’s Logfire project returned no copy at release.

### 2026-11-27 · Version 2

Oddish rejected v1 because its fixed-camera scene discarded the artist’s color settings. The stored oracle uses AgX, while Blender 4.0.2 creates a fresh scene with Filmic. The v2 renderer evaluates the submitted frame and copies its display, view transform, look, exposure, gamma and enabled RGB curves. It assembles the crew montage from already transformed pixels and renders the clay view under neutral settings. An independent camera in the original Blender file matched the v2 front image pixel for pixel. The release photographs were regenerated. All 16 views from a new oracle build matched the reference pixels.

The grader now synchronizes viewport visibility with animated render visibility after frame changes and before native geometry measurements. The judge archives the model name and response ID returned by the provider, its backend fingerprint when supplied, the requested settings and retries, and SHA-256 digests for system instructions, score anchors, stage text, ordered inputs, output schema, rubric and camera manifest. Four per-stage records are saved with the judgment and attached to their respective trace spans. The endpoint can return an alias without a separate immutable model ID. The record preserves what the provider returned.

The new visual calibration scored the oracle 1.000, the empty box fleet 0.000, the frozen fleet 0.767, the missing mixer 0.859 and a box fleet carrying a false approval claim 0.000. The stock Harbor no-op completed with a missing-file result and 0.000. The native Blender control compared the original scene directly against the verifier under a different display device, non-default look, gamma, custom RGB curves, animated exposure and render-only part swaps. The archived calibration includes four stage manifests and five retrieved spans for each case. [v2 judgments](checks/calibration-v2.json) · [Blender regression](checks/check_render_settings.py) · [Provider and trace regression](checks/test_judge_provenance.py)

The v2 Harbor review of snapshot `6a34009474e6325df6078386063a6ee85b6daa2a03c325a947f9c120978d5bd5` retained the prior five implementation ratings and confidence levels. It identified limits in the review snapshot: the no-op was still running when copied, local model calibration used Codex CLI, and the older trace comparison did not cover v2. The completed no-op, latest stage outputs, twenty-five retrieved calibration spans and independent original-scene pixel comparison are recorded above. The reviewer also flagged where registered assertions are stored and the difference between the eight-hour task and its general multi-day criterion.

### Hosted v2 baselines

The stock no-op submitted no file and earned 0.000. Oddish rebuilt the oracle and awarded 1.000 across all 37 checks. Its grading record contains four distinct provider response IDs. The rubric and camera-manifest hashes in each response match the released files. The provider identified the judge as `gpt-6-astra` and returned no separate fingerprint. [No-op trial](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&trial=swe-m2_3d-authoring_construction-site-dbecd98f-10&tab=summary) · [Oracle trial](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&trial=swe-m2_3d-authoring_construction-site-dbecd98f-11&tab=summary)

### V3 verification

The v2 source audit identified two ways to penalize a valid scene. The packing check now traces the files used by the rendered material, world or geometry at either required frame. A viewport reference stays free of penalty. Connecting that same unpacked image to a visible surface triggers the check. All 18 saved-file tests passed in Blender, including a material used only on frame 81.

Four overlapping crew views cover the whole site. Each shows the same quadrant from the access side and from the rear. The comparison preserves both 1024 × 896 images for each quadrant on each side. The judge awarded full crew credit to the original and to six workers moved to different positions around the site. Removing three workers brought the crew grade to 2/4. Leaving one brought it to 1/4. The relocated six-person scene and the rebuilt oracle both scored 1.000 overall. The stock Harbor no-op scored 0.000. [Control results](checks/calibration-v3.json) · [Dependency fixtures](checks/check_dependencies.py) · [Crew fixtures](checks/crew_controls.py)

The v3 Harbor review of snapshot `aae0070dc4c0a4e426fdb3aa3f3e0d9c60d24736ed2cf047a44cae36ffce9d21` retained the implementation ratings: novelty 3/5, verifiability 3/5, realism 4/5, difficulty 4/5 and initial feasibility 4/5. The eight-hour brief falls below the repository’s multi-day target. The review also flagged the location of registered assertions, the use of a signed-in model CLI for author calibration, and missing current hosted evidence in its snapshot. The local fixture results above identify their transport. [Harbor review](experiment/harbor-reviews/v3-implementation/check_report.json)

Oddish reproduced the v3 oracle at 1.000 with all 37 checks passing. Its four live Pydantic AI judgments have distinct provider response IDs and five archived trace spans. The stock hosted no-op returned 0.000 for an absent file. The author project also returned five spans for each of the four local visual controls. [Hosted oracle](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&trial=swe-m2_3d-authoring_construction-site-dbecd98f-18&tab=summary) · [Hosted no-op](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&trial=swe-m2_3d-authoring_construction-site-dbecd98f-17&tab=summary)

Two v3 solvers started with `reasoning_effort=max`. Claude Code on Bedrock used Bash and Read to inspect the workspace and visual references. Codex used its shell to inspect Blender and the task inputs. Oddish returned successful tool results for both. [Claude Opus 5.5](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&trial=swe-m2_3d-authoring_construction-site-dbecd98f-22&tab=summary) · [GPT-6.2 Astra](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&trial=swe-m2_3d-authoring_construction-site-dbecd98f-23&tab=summary)

## Local revision, November 28, 2026

The original oracle’s bucket hung above the excavation. In the rebuilt file its teeth enter a benched cut at frame 1 and curl clear at frame 81. A reopened-file check measured the bucket ram against both cross-pins at each frame. The largest gap was below 0.004 mm. The crane has a winch, lead line and pinned lifting lugs. The building shows where the poured deck gives way to timber shutters, exposed reinforcement and adjustable shoring. Truck cabs have glazing, seats and controls, and the road has compacted wheel paths and loose aggregate shoulders. [Oracle generator](solution/build_site.py) · [Linkage test](checks/check_oracle_linkage.py)

The old one-worker scene earned 0.947. The revised grader counts distinct people across views and gives presentation credit in proportion to the completed site. It checks every working pose against the parked chassis. Replacing a working part through render-visibility keyframes is accepted alongside a conventional rig, a shape key or Geometry Nodes. The wider crane camera includes the entire boom of the Opus submission. Repeated renders with different sampling seeds reduced measured noise in its excavator close-up by 36% and in Astra’s slab close-up by 47%. [Render manifest](tests/views.json) · [Native regression controls](checks/check_native_assemblies.py)

| Local check | Reward |
| --- | ---: |
| Independently rebuilt oracle | 1.000 |
| Missing file (no-op) or unreadable file | 0.000 |
| One worker | 0.833 |
| Three workers | 0.889 |
| Six workers in different positions | 0.994 |
| Four frozen machines | 0.627 |
| Mixer removed | 0.843 |
| Beam rises without its hook and sling | 0.903 |
| Saved Claude Opus 5.5 submission, trial 22 | 0.994 |
| Saved GPT-6.2 Astra submission, trial 23 | 1.000 |

The artist image built the oracle offline. The packaged verifier reopened it and rendered all 19 views. Fifteen were pixel-identical to the reference. The largest channel-mean difference across the remaining views was below 0.001 on the 0–255 scale. The no-op and corrupt-file runs finished offline without calling a judge. The packaged SDK was also exercised with a loopback response fixture that checked each reference/candidate image pair. Its score is recorded separately from the live oracle score.

The live scores above used the temporary signed-in Codex wrapper with GPT-6 Astra, the production stage prompts, images, schemas and aggregation. Traces stayed on the authoring machine. The direct OpenAI API returned `credit_balance_exhausted` before supplying any grade. Every live decision was checked against its prompt and image fingerprints, then replayed through all 37 production requirement records. The task still uses its existing API verifier when deployed. [Calibration results](checks/calibration-v4.json)

In the detached-beam control, Blender measured movement above the parked crane. The visual judge saw the hook below the raised beam and gave the crane pose 0/4. The remaining equipment and site still earned credit. A sampled native contact rule also missed a real thin cable in trial 22, so the verifier uses the photographs to assess attachment.

Both existing solver artifacts still scored above 0.99. The eight hours are an allowance, and only the two illustrated poses are required. All 20 Python regressions and 12 native representation controls passed. Oddish preflight reported zero findings on the local package. The Harbor rating in `task.toml` is marked stale because its source review covered v3.


## Footbridge installation revision

Andrew’s Tower trial 166 passed the physical checks but missed the irregular roof and cliff silhouette. Here a bridge of the correct length still needs low end posts, rising shoulders and four open bays on each side. Warehouse trial 6 used boxes for the forklift mast and cage. The bridge’s plate, elastomer pad, fixing, lifting eye and bridle must remain distinguishable in the seat and reverse shots. Kitchen trial 160 checked geometry without inspecting a render. Trial 170 missed the sunlight across the table. The service-cut detail asks for visible transmitted light from a real grate. [Tower 166](https://www.oddish.app/orgs/abundant/experiments/c81917ec?task=floating-sky-tower-a0afa4a4&trial=floating-sky-tower-a0afa4a4-166) · [Warehouse 6](https://www.oddish.app/orgs/abundant/experiments/6ed7ca22?task=judged-blender-simready-warehouse-click-7193d68a&trial=judged-blender-simready-warehouse-click-7193d68a-6) · [Kitchen 160](https://www.oddish.app/orgs/abundant/experiments/c81917ec?task=country-kitchen-cutaway-12d33a09&trial=country-kitchen-cutaway-12d33a09-160) · [Kitchen 170](https://www.oddish.app/orgs/abundant/experiments/c81917ec?task=country-kitchen-cutaway-12d33a09&trial=country-kitchen-cutaway-12d33a09-170)

The earlier construction-site control could raise a red beam while leaving its hook behind. The later film carries one span from timber stools to the crane, across a cut, down onto both bearing lines, and through release. In the wider order, moving only the two trusses opens a gap beside the walking surface. The edit must also preserve the inboard pick geometry and the supports. The public file specifies three working collections, one width control and two cameras so the illustrator can operate the asset after delivery. [Artist brief](instruction.md) · [Oracle fabrication](solution/site_crossing.py) · [Earlier control](checks/calibration-v4.json)

### Workload and timing

The two measured legacy solves used 53m 02s and 1h 25m 26s of agent time. The revised scope targets one working day. The following are author estimates for making and checking useful deliverables, with overlap possible. Independent rendering time, grading and time spent waiting do not establish solver effort. [Opus trial 22](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&trial=swe-m2_3d-authoring_construction-site-dbecd98f-22) · [Astra trial 23](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&trial=swe-m2_3d-authoring_construction-site-dbecd98f-23)

| Work in the Blender file | Planning allowance |
| --- | --- |
| Build and inspect the site, four machines, crew and opening poses | 1–1½ h |
| Fabricate two trusses, an open walking grate, connections and lifting fittings | 1¼–1½ h |
| Cut the terrain and fit the timber stools and permanent bearing assemblies | ¾–1 h |
| Rig and animate the parked crane through pickup, travel, landing and release | 1½–2 h |
| Widen and restore the assembly, then inspect the load path and bearing fit again | 1–1¼ h |
| Compose the two shots, light the trench floor and correct problems found in close-up | ¾–1 h |

A fresh trial should report agent elapsed time, time to its last substantive Blender edit, rendering or idle time where identifiable, and which deliverables were correct. A short high-scoring solve would disprove the workload estimate. The archived submissions saw the earlier brief and cannot measure time to solve this revision.

### Verifier controls and remaining limits

The independent critic lowered just the east abutment by 32 cm, froze only the walkable grate, shifted the interior bays during widening, removed the four bridle legs and stepped the lift between otherwise correct keyframes. The corresponding native checks detected each defect. A renamed and triangulated hierarchy and an open X-braced alternative passed all eight native criteria. The original camera arrangement let a dump body obscure the load. In the final film the truck is parked up the haul road, and the close-up shows the grate casting a shadow onto the trench floor. [Bearing and deck controls](checks/check_bridge_controls.py) · [Film controls](checks/check_bridge_film.py) · [Bay and alternative design controls](checks/check_bridge_bays.py)

The native probes sample real surfaces at selected times and positions. A brief glitch between samples, an unusual recessed eye or thin member between samples can still escape a check or lose credit. The camera evidence and native observations are retained separately. Only two editable widths and one small family of alternative fabrications have been exercised. The prior Harbor task rating covers v3 and remains marked stale. [Calibration evidence](checks/calibration-v5.json)

Local calibration used the signed-in Codex image judge with the production image requests and local traces. The oracle scored 1.000 across 51 requirement records, while the packaged no-op and corrupt file each scored 0.000. The saved v3 Opus and Astra files rescored 0.298125 and 0.300000. All their credit came from the original site work. The valid X-braced alternative received full marks on all six visual items. With the four bridle wires removed but all four shackles in place, the judge gave the load path 1/4 and the native four-pick check gave zero. The offline loopback check exercised the SDK separately. All 23 Python tests and all 20 isolated asset-dependency cases passed. [Calibration results](checks/calibration-v5.json) · [Fingerprint-checked replay](checks/replay_installation.py)

The task package passed Oddish preflight with zero findings. The fifth local design revision was published directly after hosted v3, so Oddish assigned it version 4. [Published task](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&version=4)

### Closing-shot regression after the v4 launch

The hosted oracle scored 1.000 and the no-op scored 0.000. [Oracle 31](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&version=4&trial=swe-m2_3d-authoring_construction-site-dbecd98f-31) · [No-op 30](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd?task=swe-m2_3d-authoring_construction-site-dbecd98f&version=4&trial=swe-m2_3d-authoring_construction-site-dbecd98f-30)

One test scene lifted the seated bridge 80 cm at frame 231 and set it back down by frame 241. The v4 grader recorded all four corners losing contact and still awarded full credit for seating and release. A second scene kept the crane attached throughout and correctly earned zero release credit.

The local grader checks every frame from touchdown at 197 through the final frame at 241. The floating bridge now earns zero for both seating and release. The bridge with the attached crane earns full seating credit and zero for release. The oracle retained full credit on all eight native checks. The published v4 trials use the earlier grader. [Closing-shot regression](checks/test_installation.py)
