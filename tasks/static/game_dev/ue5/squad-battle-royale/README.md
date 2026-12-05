# Squad battle royale

A PUBG-style squad battle royale built from scratch in Unreal Engine 5.8. One agent starts from an empty project and a small raw asset kit and delivers a networked game for rooms of up to 40 players in squads of four.

Status: proposal. This folder holds the design and the seed reference files only. There is no instruction, environment image, verifier or oracle yet, and nothing here has been run.

This task replaces the earlier local `pubg-squads` draft, which was deleted on 2026-12-04. It follows the shape of Erik Quintanilla's UE5 tasks, [Incident X](../incident-x/README.md) and [Mayor Life Simulator](../mayor-life-simulator/README.md), fitted to the [repository requirements](../../../../../resources/requirement.md).

## For review

On 2026-12-04 the owner gave a standing go-ahead for the download list, seed rollouts, writing the instruction, and the final Oddish review runs, and asked for one list of everything to review afterwards. This is that list. Each row is added when the item exists; rows marked "decide" need an owner ruling.

| Item | Where | What to check |
| --- | --- | --- |
| Scope table and my unconfirmed choices | [Scope](#scope), [Development log](#development-log) | Decide: weapons, armour levels, vehicles, no plane or parachute, third person only, knock-down and revive, folder name |
| Lessons carried over from the old build | [Lessons from the previous build](#lessons-from-the-previous-build) | Anything missing from the hand, muzzle, feet or seating feedback |
| Instruction (draft, written under the standing go-ahead) | [instruction.md](instruction.md) | Voice and content. CONTRIBUTING asks the owner to hand-write the core; this is my draft for you to rewrite or accept |
| Design brief, nine chapters (draft) | [brief/index.md](environment/inputs/assets/brief/index.md) | Every rule and number is my choice: speeds, damage, zone table, knock-down and revive timings, vehicle rules |
| Contracts (draft) | [controls](environment/inputs/assets/brief/contract/controls.md), [network](environment/inputs/assets/brief/contract/network.md), [scenario](environment/inputs/assets/brief/contract/scenario.md), [locations](environment/inputs/assets/brief/contract/locations.md), [items](environment/inputs/assets/brief/contract/items.md), [observe](environment/inputs/assets/brief/contract/observe.md), [demos](environment/inputs/assets/brief/contract/demos.md) | Decide: listen host only (no dedicated server); the practice start with partial squads; the GameObserve keys and actor tags |
| PUBG reference | [frames](environment/inputs/assets/brief/reference/pubg/keyframes/index.md), [item pictures](environment/inputs/assets/brief/reference/pubg/items/index.md), [movement notes](environment/inputs/assets/brief/reference/pubg/animation_notes.md); download list in [Reference material](#reference-material) | Decide: whether Krafton material may ship in a package; supply recorded motion clips |
| Asset kit, first version | [kit/README.md](environment/inputs/assets/kit/README.md) | Decide: is a kit with no animation clips, one gun and no vehicles acceptable; licences are as the old project recorded them and were not re-checked |
| Tools and start project | [ue-match](environment/inputs/assets/tools/ue-match) (new), `ue-playtest` and `UEGame/` (Erik's, copied from Incident X) | — |
| Task config and workspace setup | [task.toml](task.toml), [setup.sh](environment/setup.sh), [package_task.py](scripts/package_task.py) | Author field is "Abundant" for now; name is the direct-upload form |
| Environment validation trial | [Oddish experiment c7dbd4c6](https://www.oddish.app/experiments/c7dbd4c6), task `squad-battle-royale-25bc78b1` | Passed; result recorded under [Validation](#validation) |
| Seed rollouts, 12 hours each, started 2026-12-04 about 03:20 UTC | [Oddish experiment 9dce16c4](https://www.oddish.app/experiments/9dce16c4): trial `squad-battle-royale-25bc78b1-9` (Codex, gpt-6.2-sol, effort max) and `squad-battle-royale-25bc78b1-12` (Claude Code, Opus 5.5, effort max, restarted about 03:55 UTC), task version 2, verification disabled. Trial `-7` was the first Claude Code attempt and failed at start-up without spending tokens | Look at what each built: the Oddish game capture and the collected project. Decide whether either is a usable start for the oracle. They ran on the draft brief, before your review of it |
| Verifier core | [verify.py](tests/verify.py), [scoring.py](tests/verifier/scoring.py), [contracts.py](tests/verifier/contracts.py), [test_scoring.py](checks/test_scoring.py), planned sessions under [Verification](#verification) | The session list and the reward formula; no session is implemented |
| Client-count spike | [Oddish experiment c6333005](https://www.oddish.app/experiments/c6333005), task `squad-battle-royale-client-spike-20069588`; source in `experiment/spike-40-clients/` (git-ignored); findings in [Client-count spike](#client-count-spike) | Decide: run the full-room session on the editor binary with a machine of about 192 GB, or cook and package the submission and require that it packages; keep rendered seats to two |

## Scope

| Area | In | Out |
| --- | --- | --- |
| Match | Rooms of up to 40 on a LAN, 10 squads of four, a round can start with two squads, rematch without restarting clients | Bots, matchmaking, accounts, voice |
| Map | One map, about 1 km square, five named landmarks at fixed coordinates, about a dozen enterable buildings | Second map, weather, day and night |
| Start | Squads spawn at fixed points on the map edge | Plane, parachute |
| Weapons | Assault rifle (semi and auto), bolt sniper rifle, shotgun; projectiles with travel time and drop; one 4x scope that fits both rifles | Other guns, throwables, other attachments |
| Equipment | Helmet and vest in two levels, first-aid kit, two weapon slots, ammunition | Backpacks, a third armour level, cosmetics |
| Vehicles | A four-seat car and a two-seat motorbike; drivable, seats replicated, stopped by solid objects | Boats, vehicle damage, fuel |
| Zone | Five phases read from a data schedule, a visible wall, damage that rises each phase, shown on the map and the HUD | Bombardment zones, flares |
| Squad play | Squad HUD, map ping, no friendly fire, knock-down and revive, spectating a teammate after death, looting the dead | Emotes, trading |
| Character | One survivor body from the kit in four squad variants, third person with aim-down-sights | First-person mode, prone, customization |
| End | The last squad with a living member wins; victory screen; return to the lobby | Statistics, replay browser |

If the oracle falls behind, cut in this order: motorbike, shotgun, second armour level, map ping. Knock-down and revive stays because it is the one mechanic that exists only because players are in squads.

## What the agent sees

Planned, following Incident X's layout under `/workspace/inputs/assets/`:

- `brief/`: chapter pages `00_overview` to `09_hud_and_map`, one per system, holding every rule and number the game must honour.
- `brief/contract/`: controls, the GameObserve keys and actor tags, how a server and a client are launched, scenario start values, map locations, the item catalogue, and the demo traces the agent must supply. The scenario page states that the zone schedule, loot table and spawn assignment are data the match reads at start.
- `brief/reference/pubg/`: real PUBG: BATTLEGROUNDS material, each file with a source credit. Captioned keyframes; scenes grouped by feature; short clips of motion with a sheet of extracted frames beside each; close views of the character from several sides; and the written animation notes. Each index says what to look for in a frame and what in it is not part of this build. The seed set is in place (see [Reference material](#reference-material)).
- `kit/`: a first version is in place, taken from the old oracle's art in git: the survivor body with its skeleton and textures (MakeHuman, CC0), an assault rifle (CC0), two helmets (ours), two kinds of tree (Quaternius, CC0) and surface photographs (Poly Haven, CC0). It has no animation clips, no sniper rifle, shotgun, scope, vests, first-aid kit or vehicles. The brief tells the agent to retarget the engine's mannequin animation sets to the survivor's skeleton and to build the missing items from engine content; the engine image ships rifle, pistol, unarmed and death animation sets and a vehicle template with an off-road car. Licences are as the old project recorded them and have not been re-checked.
- `UEGame/`: the empty start project with the read-only GameObserve plugin.
- `tools/`: `ue-playtest` for one client and `ue-match` for a server with several clients, plus a public smoke trace.

The agent does not see the private sessions and their start values, which seats are rendered, the judge's paired reference frames, the criteria, the reward formula, the judge model and prompt, the verifier's own GameObserve build, or any oracle source or content.

### Reference material

The owner ruled on 2026-12-04 that real PUBG artifacts seed the reference. This replaced a ruling made earlier the same day that reference media would come from our oracle.

In place now, restored from git commit `2ac23e9d` under `environment/inputs/assets/brief/reference/pubg/`: eight stills (room lobby, rural map, character in cover, aiming view, nearby inventory, vehicle on the road, zone map, winning result), `keyframes/index.md` with a look-for note and source credit per frame, and `animation_notes.md`. Both text files are the old draft's wording and still mention things outside the new scope (first person, the dinner scene, three sight types, three armour levels). They need a rewrite when the brief is written.

Added on 2026-12-04 under the owner's go-ahead for the download list, all from official Krafton sources:

| File in `reference/pubg/` | Source URL | Bytes |
| --- | --- | --- |
| `keyframes/gameplay.jpg` | `https://wstatic-prod-boc.krafton.com/pubg-legacy/2023/01/Gameplay-Screenshot-1536x864.jpg` | 324,713 |
| `keyframes/inventory.jpg` | `https://wstatic-prod-boc.krafton.com/pubg-legacy/2023/01/Inventory-UI-1536x864.jpg` | 137,245 |
| `items/assault_rifle.png` | `pubg/api-assets`: `Assets/Item/Weapon/Main/Item_Weapon_AK47_C_h.png` | 69,893 |
| `items/sniper_rifle.png` | `Assets/Item/Weapon/Main/Item_Weapon_Kar98k_C_h.png` | 58,370 |
| `items/shotgun.png` | `Assets/Item/Weapon/Main/Item_Weapon_Berreta686_C_h.png` | 49,062 |
| `items/scope_4x.png` | `Assets/Item/Attachment/Item_Attach_Weapon_Upper_ACOG_01_C.png` | 320,286 |
| `items/helmet_1.png`, `helmet_2.png` | `Assets/Item/Equipment/Headgear/Item_Head_E_01_Lv1_C.png`, `Item_Head_F_01_Lv2_C.png` | 186,638 and 218,149 |
| `items/vest_1.png`, `vest_2.png` | `Assets/Item/Equipment/Vest/Item_Armor_E_01_Lv1_C.png`, `Item_Armor_D_01_Lv2_C.png` | 263,236 and 263,999 |
| `items/first_aid_kit.png` | `Assets/Item/Use/Heal/Item_Heal_FirstAid_C.png` | 337,463 |
| `items/car.png` | `Assets/Vehicle/Uaz_A_00_C.png`, scaled down from 5760 px wide | 4,500,251 at source |
| `items/motorbike.png` | `Assets/Vehicle/BP_Motorbike_00_C.png`, scaled down | 3,878,519 at source |

The `pubg/api-assets` repository (`https://github.com/pubg/api-assets`, branch `master`) says its contents "must be used according to the Terms of Use" at developer.pubg.com and PUBG's player-created-content policy. That bears on the shipping decision below.

The keyframe index and the animation notes were rewritten for the new scope the same day: each frame now has a "not in this build" column, the video links are gone because the agent has no network, and the notes carry the hand, wrist, finger, muzzle and seating lessons in plain words.

Not fetched: the sight pictures on pubg.com news pages 1730 and 1740. The pages hold dozens of unrelated images and picking the right ones needs a person to look.

Still missing: motion (starting and stopping, moving into the sight and back, a reload, entering and driving a car, knock-down and revive, the wall passing a building), close views of the character from several sides, a HUD with squad list, minimap and compass, and the scope view. The agent has no network, so the video links in the old notes are of no use to it; the material has to be files in the folder.

Where the rest comes from: official Krafton stills already cited in the old notes (the gameplay and inventory stills on Krafton's site, the sight pictures on pubg.com, the equipment art in the `pubg/api-assets` repository), each downloaded only after the owner approves a list with file name, URL and size; and the owner's own recordings of real PUBG play for motion, trimmed to 5 to 10 seconds. Videos are not pulled from YouTube or GameSpot.

What matching means: the PUBG material shows how each feature reads on screen and how good it should look. The game the agent builds is its own, with its own title, map, characters and art; the old index already said "Build your own rural map and game assets". Nothing asks for PUBG's name, logos, map or character designs. The oracle follows the same rule and is built from the CC0 kit.

Oracle captures are private. For each judged criterion the judge sees the PUBG frame the agent was given, the oracle's frame at the same scripted moment, and the submission's frame. Same-moment pairing needs the oracle because real PUBG cannot be scripted.

Open decision for the owner: shipping Krafton's stills and gameplay clips inside a task package that goes to Oddish, and perhaps later to customers, is a rights question. Every file keeps its credit and the set sits in one folder so it can be swapped.

## Design dimensions

Ratings are not assigned here. No `harbor check` has run on this task.

### Novelty

The task adds server-authoritative multiplayer and squad rules to the UE5 group. [Incident X](../incident-x/README.md), [Mayor Life Simulator](../mayor-life-simulator/README.md) and `../lorne/` are single-player rebuilds from a brief with no assets supplied. This task shares their workflow (empty project, brief, reference frames, scripted playtest, frame judge) and differs in three ways that change what is hard: state must agree across up to 40 clients, the rules are about teams, and the agent must turn raw FBX files into working characters, weapons and vehicles. `../../godot/crime-city-sandbox/` planned multiplayer checks in Godot but is a spike on this branch. `../../jax/nine-floors/` is a black-box rebuild with no rendering engine.

Comparisons with Deep SWE, Frontier SWE, Multi-Step SWE and SWE-Marathon v1 have not been made and are unverified.

### Verifiability

Each rule in the brief can be exercised by a scripted session: a dedicated server and several clients, each seat fed its own input trace. Evidence comes from three places that must agree: the server's observation log, each client's log, and frames rendered on selected clients. A frame judge compares named frames with the oracle's frames from the same scripted moment. The approach is Erik's, extended from one client to many.

Uncertain: whether 40 clients fit on one verifier machine in a few minutes, how much run-to-run variation networked sessions show, and whether a judge can rate character quality reliably. Next validation: the 40-client spike, then five repeated oracle runs per session.

### Realism

A studio prototype brief: a design document, a tuning catalogue, reference captures, an art drop from an outsourcer, an engine version and a deadline. The deliverable is an editable project another developer can build and host. GameObserve stands in for the telemetry and input-playback hooks a studio's QA automation uses.

### Difficulty

Expected failure points: replication that works for the host and not for clients; rules enforced on the client only; ten systems that each work alone and break together; characters left in a bind pose or holding weapons at the wrong socket; vehicles that pass through walls; a project that stops building from source late in the session. Erik's single-player tasks put strong models between 0.45 and 0.60. This task adds networking on top.

### Initial feasibility

Rough approach: rules in C++ on the server (game mode, game state, player state), tuning in data, UI in UMG, vertical slices in dependency order. The deleted draft's oracle compiled, cooked, rendered forty players and reached a single-survivor ending on a hosted GPU, which suggests the core is reachable; it never passed a full scored run. Whether an agent can do this in 12 hours is unknown. Oracle validation is pending.

## Workload

The agent budget is 12 hours (`timeout_sec = 43200`), set by the owner on 2026-12-04. This is below the repository's five-day workload target and is recorded as a deliberate ruling for this task.

## Verification

Planned. Nothing below is implemented.

Verification dimensions, assessed independently before the formula combines them: delivery and build; room and squads; world and traversal; loot and equipment; combat; zone; knock-down, elimination and result; character quality; HUD and presentation.

Character quality is checked on the player's own screen and on a teammate's: no bind pose or broken skinning; idle, walk, run, crouch, aim, fire, reload, knocked, seated and death poses that differ; feet that do not slide; both hands on the weapon with the stock at the shoulder; the weapon pointing where the camera aims; worn helmet and vest attached and visible; a physical death.

Requirement-to-evidence map (to be filled per rule once the brief exists):

| Brief chapter | Session | Evidence | Pass condition |
| --- | --- | --- | --- |
| Room and squads | Join, seat, start, full room, rematch | Server and client logs, lobby frames | Seat and squad state agree on every client |
| Map and spawn | Tour of landmarks | Pawn track, engine sweeps, frames | Landmarks at contract coordinates; solid world |
| Loot and equipment | Pick up, swap, contested last item | Server inventory, both clients' views | One owner; both clients see the item leave |
| Weapons and combat | Fire at range, behind cover, at a teammate | Damage events, projectile track, frames | Brief's damage, travel time and drop; no friendly damage |
| Vehicles | Enter, drive, collide, exit with a passenger | Seat state, vehicle track, both views | Seats replicate; vehicle stops at solid objects |
| Zone | Compressed five-phase round | Wall position, health, map frames | Schedule, damage and display match the scenario data |
| Knock-down to result | Knock, revive, eliminate, spectate, win | Player state, frames from both squads | Brief's timers; last squad wins; lobby returns |
| Character | Scripted poses seen by two clients | Pose and socket probes, paired frames | Listed character properties hold in both views |
| HUD and map | Read-outs during the above | On-screen text, frames | Shown values equal reported and simulated values |

Expected values come from the brief's numbers. Oracle runs supply only proof that a trace is playable, tolerance bands and the judge's private reference frames. Every defect in [Lessons from the previous build](#lessons-from-the-previous-build) marked "mutant" becomes a single-defect copy of the oracle that the verifier must catch.

Planned sessions. Each is one room: the first seat hosts, R seats are rendered offscreen and save frames, H seats run without rendering and only play. All use the brief's scenario keys; most start with `allow_partial_squads` so a few seats are enough. None exists yet.

| Session | Seats | What it exercises |
| --- | --- | --- |
| `room_basic` | 1 R, 1 H | Host from the command line, join, pick squad by key, ready, cancel, no countdown without two full squads |
| `seat_race` | 5 H | Two players claim a squad's last seat at once; exactly one is seated |
| `room_full` | 2 R, 38 H, then one more | Forty join, the 41st is turned away, ten squads ready, countdown, round start, the same counts on both rendered clients |
| `solo_loot` | 1 R | Start-site loot, take by key and from the inventory, exchange prompt, carry limits, scope fitting, armour exchange, first-aid kit |
| `solo_guns` | 1 R, 1 H | Fire modes, reload and its interruption, projectile speed and drop, muzzle origin, the three fields of view |
| `duel_damage` | 2 R, 1 H | Body and head damage, helmet and vest reduction, no damage to a squadmate, a wall stops a shot; both players' views |
| `character_views` | 2 R | One survivor posed through every stance, seen on its own screen and from both sides by a squadmate; foot, hand and bone probes |
| `vehicles` | 2 R, 2 H | Seat order, replicated seats, driving the road, stopping at a wall, exiting; the motorbike's two seats; zone damage in a seat |
| `zone_round` | 2 R, 6 H | The schedule at one fifth of its time: wall position, countdown text, map circles, damage per phase, the end with no safe area; a changed final point and spawn rotation |
| `knock_revive` | 2 R, 2 H | Knock-down by injected damage, crawl, the six-second revive and what cancels it, the 30-second limit, the squad-wipe rule |
| `body_loot` | 2 R, 1 H | Exact body contents, two clients choosing the last item, the 2.0 m reach on both sides, a wall in between |
| `spectate_result` | 2 R, 6 H | Watching a squadmate, placement text, one winner awarded once, the result on every client, return to the room, a clean second round |
| `hud_map` | 3 R | Compass per client, ping seen by the squad only, map contents, the Esc menu not pausing the round |
| `stability` | 2 R, 6 H | Three minutes of roaming and firing: frame times, engine errors, crashes |
| `demo_host_room`, `demo_loot_and_swap` | 1 R each | The delivered traces replayed on a new launch with a changed spawn rotation |

Time budget: about 1.5 to 2 hours typical, a 3-hour internal wall budget and `timeout_sec = 14400`. These are estimates until the spike measures them. Erik's verifiers ran 8 to 20 hours, which is why his tasks were not shared.

### Reward formula

Planned, taken from Erik's rubric: `R = max(0, (Σ_P s_i·w_i + Σ_N h_j·w_j) / Σ_P w_i)`, where P are positive criteria with score `s_i` in {0, 0.25, 0.5, 0.75, 1} and weight `w_i`, and N are penalties. Objective criteria use the highest level that does not exceed the pass fraction of their assertions. Denominators stay fixed when checks fail or skip. A submission that does not build scores 0. An infrastructure, budget or judge failure writes no reward. Weights are not chosen yet.

### Reuse of Erik's verifier

Copy from Incident X (Oddish `incident-x-scratch-0283afd7`, v17) into this task and reshape; no code shared across tasks.

| Erik's piece | Becomes here |
| --- | --- |
| `tests/test.sh` with lock-and-kill | Thin `tests/test.sh` calling `tests/verify.py`; grading in a separate container |
| `grader/run.py`, `grader.py` | `tests/verifier/{contracts,registry,runner,scoring}.py`, `verifier/application/`, `verifier/assertions/`, one `verifier/checks/test_<dimension>.py` per dimension |
| `ue-playtest` | Kept, plus a match runner for a server and N seats |
| `cases.json`, `rubric.json`, judge references | `tests/private/` |
| `judge.py` | `verifier/judging/` on Pydantic AI with typed output, Markdown prompts and Logfire spans `swem2.squad-battle-royale.test_accuracy.jugde.<name>` |
| GameObserve | Same contract, with process role and network id added to each record |

## Hackability assessment

Nothing is built, so every boundary is 🟡 YELLOW / UNASSESSED. The highest unresolved severity is unassessed. The table lists the attacks the design must answer and the intended defence; none has been tested.

| Attack | Intended defence |
| --- | --- |
| Report values without implementing them | A reported value counts only when an engine-measured fact and a rendered view agree; penalty for a facade |
| Fake a full room or fake replication | The verifier launches every client process; rendered seats are picked at random; server log, client logs and frames must agree |
| Recognise grading and play a canned sequence | Public tools use the same launch flags; private traces, seat assignments, loot seeds and schedules differ from the public ones; demo traces replayed with changed start values |
| Ship prebuilt binaries or planted evidence | Only source crosses to the verifier; build outputs, caches and symlinks are dropped; frames come from the verifier's plugin; recorded videos are not evidence |
| Tamper with GameObserve | The verifier builds with its own copy |
| Steer the judge with on-screen text | Frames are evidence only; injection cases in the golden set; blank and duplicate frames detected in code |
| Read private files or the reward | Separate container, root-only test and log directories, no credentials in the game's environment, game processes on loopback only |
| Learn the grading from the image | Image-contents manifest and a scan for grading vocabulary; neutral names and stripped metadata on reference media; no oracle project in either image; the public reference holds only PUBG material, so no frame the agent sees is a judged moment |
| Turn an infrastructure failure into a score | Evaluation errors write no reward; stale reward files removed first |

## Lessons from the previous build

The old `pubg-squads` draft went through 46 Oddish versions between 2026-11-26 and 2026-11-29. Its source, verifier, brief and 303-line README are archived in git: `git show 2ac23e9d:tasks/static/game_dev/pubg-squads/README.md`. The tables below carry forward what that work found, taken from that README, its `animation_notes.md` and the Oddish version messages. Version numbers are the old task's. "Mutant" means a single-defect copy of the new oracle that the verifier must catch.

The run history stays on Oddish as an archive: task `swe-m2_game-development_pubg-squads-85aa9566` (v1 to v46) and its experiments `15ef5f35`, `37f5c1df`, `a43875f9`, `4b9da8ed` and `78d12e29`. Use `oddish status <task> --versions` for the version list and `oddish pull <trial-id> --type trial` for a trial's build log, recordings and game capture. Trials worth knowing: 184 (v43, a round completed through looting and the ending), 188 (v44, the muzzle footage) and 196 (v46, the cook crash).

### Character, weapons and effects

| Area | What went wrong | What fixed it | Use here |
| --- | --- | --- | --- |
| Muzzle and tracer origin (v43, fixed v44) | The projectile started at a fixed point in front of the body. The flash used a separate estimate from the size of the whole weapon. | Both read the tip of the equipped mesh. The owner's view and a squadmate's view each use their own mesh. The first tracer frame touches the barrel opening; a squadmate sees it one captured frame later; under recoil from a crouch the flash stays attached. Timing held at 15, 30, 60 and 120 fps. | Brief note. Assertion in both views. Mutant. |
| Finger size (v42, fixed v43) | The palm reached the grip but the fingers shrank to a hundredth. All 30 finger joints inherited a scale of 100 and the pose code assigned 1. | Keep each joint's imported scale while posing. | Bone-scale probe on the cooked skeleton. Mutant. |
| Wrist (v38) | A wrist bent back 125 degrees at rest. | The grip accounts for the direction of the forearm, not only contact with the item. Swept 340 poses per item (17 view angles, five stride points, four action states); each hand within 3.2 mm of the surface. | Pose probe through stances and reload. Mutant. |
| Wrists out of reach (v40) | Wrists drifted out of reach in elevated views and reloads. | Keep both wrists within reach; fit each held prop against the visible shoulder. | Judged during aim-up and reload. |
| Grip contact (v41, v43) | A hand can look joined to the weapon from one side and show a gap from the other. | Right index finger to the trigger, other fingers round the rear grip, stock against the right shoulder, other palm farther forward. Check standing, stepping, crouching and firing, from both sides. | Judged from two opposite views. |
| Sleeves (v42) | First-person sleeves came away from the shoulder when the stance changed, leaving a hollow sleeve ending in mid-air. | Keep the sleeve connected through the edge of the picture. | First person is out of scope; recorded for the scope view. |
| Locomotion (v37, v38) | A sprint foot slid along the ground. | Human locomotion retargeted from motion capture for walk, jog, run and jump; contact timing revised. Both boots held their planted positions across 684 speed and frame-rate cases. | Foot-plant assertion. Mutant. |
| Worn equipment (v22, fixed v23) | Armour pads were attached wrongly and did not follow the limbs. | The pad vertices are skinned to the moving arm and leg bones. | Character check: worn items follow the body. |
| Seating (v36, fixed v38) | The seated pose left about 5 cm under the hips and 10 cm under the boots. A hand-clearance check passed both errors. A frame reviewer could not tell fingers from the held food. | Seat the body on the furniture's own frame; hips on the seat, soles flat. Measure contact at hips and soles, not clearance. | Seat contact for vehicle seats. The dinner scene is out of scope. |
| Hit effect (v43) | Green hit particles appeared oversized in the camera of the player being hit. | Not fixed. | Brief note; judged. |
| Default materials (v17) | The field and characters still showed the engine's default checker material. | Assign real materials before the first capture. | Judged; counts as placeholder. |
| Character import (v18) | The host crashed at round start. The character mesh referenced a skeleton the importer had left in memory, so two asset packages were missing from the cook. | Save the skeleton and physics asset beside the mesh and verify each file before cooking. | Oracle import script; engine trap. |
| Result camera (v23) | The survivor and an eliminated client ended the round with different camera views. | Not recorded as fixed. | Result session captures both clients. |

### Networking and rules

| Area | What went wrong | What fixed it | Use here |
| --- | --- | --- | --- |
| Position corrections (v28, fixed v29) | A client reported X 164.62 m on the road while the host measured 158.62 m. The client rejected position corrections because it could not resolve the scenery component underfoot. Two looters stood within a metre of a body and neither was offered the interaction. | Road, floors and stairs have the same component names on every machine and stay fixed in world space. | Server and client positions compared for a walking player. Mutant. |
| Replication declarations (v5, v33) | The registration macro expects the output array to be named `OutLifetimeProps`; another name gave 22 compile errors. A projectile replication declaration had a misnamed parameter. | Use the engine's names. | Engine trap. |
| Loot panel (v21) | A request for one weapon opened a panel showing another. | Keep the selected source stable and confirm the label on the opened row. | Loot session reads the opened row. |
| Contested pickup (v29, v32) | Worked: two players clicked the last item and ended with one and zero. | — | Kept as a session. The server log decides who won. |
| Full room (v25) | Worked: a listen host and 39 guests stayed connected, the 41st client saw "Room full (40 players)", and four screens each showed 40 alive in ten squads. | — | Feasibility evidence for the spike. |
| Rematch (v28) | A review credited a rematch from lobby screens alone. | Follow two clients through the result, the lobby and the second round. | Rematch session covers all three. |

### Verifier, judge and session scripting

| Area | What went wrong | Use here |
| --- | --- | --- |
| Reading text from pixels | OCR read Y as ¥ (v43), heading 0 as the letter O (v17), lost a decimal in a map coordinate (v19), missed both menu labels (v11), and a roster reader took a heading for a player. | Read on-screen text through GameObserve, never OCR. |
| Many frames at once | The judge missed a stale clock on one of two players when shown twenty HUD frames together. Comparing the two players at each checkpoint caught it. | Judge frames in pairs per checkpoint. |
| Evidence from the wrong session | A reviewer cited a frame from another match. Seeking in a video showed the lobby where sequential decoding showed the result. | Named frames from the verifier's plugin, kept per session; no video as evidence. |
| Frames against readings | A frame summary and the inventory readings disagreed on who won a contested pickup; the transfer counts agreed. | Server log decides ownership; frames confirm visibility. |
| Still pictures and captions | Controls needed: a real moving wall, frozen motion, silent footage, a result shown only in a caption, a stationary player offered as movement. | These are the judge's golden cases. |
| Timing by guesswork | A guest clicked before the Join button had loaded. A recorder clicked Host and timed out. A recording ran past the end of the match while looking for a body. | Wait on reported state, not time. Stage encounters inside the safe circle. |
| A model driving the game | An operator model spent a round looking for an item and never made the simultaneous claim. | Scripted semantic steps; no model in the control loop. |
| Measuring inside the game | An observer inside the game process shares its trust boundary; exact distances measured there were rated high risk. | The verifier's own GameObserve, checked against other clients and frames. |
| Hosted collection | Three trials (130, 134, 146) ended with a file-collection error or an interrupted verifier and no score. No full scored oracle run ever finished. | Short verifier, compressed logs, budget overrun treated as infrastructure. |

### Engine and runner

- Cooking sound waves that have no cached compressed data can crash. Four cues began Bink encoding in the same millisecond on worker threads and the cook died with a segmentation fault in the encoder (v46, trial 196). Earlier rebuilds with staggered encodes passed, so it looks like a race; this was not confirmed against engine source. Encode sounds one at a time before the cook.
- `BuildCookRun` stopped at its cook step with exit code 25 on the hosted worker. Running the cook commandlet directly and then packaging with `-skipcook` worked.
- Unreal Automation Tool writes its staging list under `Engine/Programs/AutomationTool/Saved`, so the build account needs a writable copy of that directory. Under the verifier's umask the private build account also could not traverse its own cache (v10).
- On gVisor sandboxes set `UnrealBuildTool_BuildConfiguration__bAllowUBAExecutor = "false"`, as Erik's tasks do.
- In the verifier sandbox UnrealBuildTool detected one core and compiled serially while the engine itself saw 32.
- Rendering: the NVIDIA Vulkan loader could not find `libGLX_nvidia.so.0` and listed only a software device (v11); a Vulkan startup dialog blocked the lobby (v10); on an L4 with Xvfb the Vulkan test exited before drawing a frame, while an A100 with Primus worked. A device listing is not proof; require a drawn frame. Erik's tasks render offscreen on an A10G instead.
- The menu had to accept native pointer presses, and the window had to be focused before input (v15, v16).
- Blueprint-only projects need the plugin built through Unreal Automation Tool, and the editor user needs read access to the copied inputs.

## Client-count spike

Question: can one verifier machine run a host and 39 clients in a shared round for a few minutes, with a few seats rendered, and what does it cost in time and memory?

Method. The stand-in game is the old oracle from git commit `2ac23e9d`, with one addition in `BRClient.cpp`: a process started with `-SpikeSeat=N` takes seat N, readies up, walks in a circle during play, caps itself at 30 frames a second and logs its real frame rate every five seconds. Rendered seats also save four screenshots. `solve.sh` builds, cooks and packages the game, timing each step, then `measure.py` runs three stages on a machine with 32 processors, 128 GB and one A100:

| Stage | Processes | Rendered offscreen | Build used |
| --- | --- | --- | --- |
| `packaged8` | 8 (two squads) | 2 | Packaged client |
| `packaged40` | 40 (ten squads) | 4 | Packaged client |
| `editor8` | 8 | 2 | Editor binary with `-game`, no cook |

Each stage records the time until every player has joined and until the round starts, then 90 seconds of play: per-process memory, processor use and logged frame rate, machine memory and load, and graphics memory. The third stage answers whether the verifier could skip cooking, as Erik's playtest tool does.

Limits of the method: the stand-in is the old game, not the new one; players only walk, so combat and vehicle replication are not loaded; the host is a listen server, not a dedicated one; the measurement script was tested locally only against stub processes, and the C++ addition is compiled for the first time on the hosted machine.

### First results (trial `squad-battle-royale-client-spike-20069588-4`, 2026-12-04)

The machine was 32 processors and one A100 on Modal. Rendering was offscreen through Vulkan on the NVIDIA card. A saved frame from a rendered seat shows the old game's sky, HUD, compass and "8 alive / 2 squads".

Build from source to a packaged Linux client, about seven minutes in all:

| Step | Seconds |
| --- | --- |
| Give the build account the engine's writable directories | 13 |
| Compile the editor module | 142 |
| Import art and create assets | 41 |
| Cook | 62 |
| Build the client and package | 153 |

Stages:

| Stage | Everyone joined | Round started | Frame rate while measured | Memory for all processes | Graphics memory |
| --- | --- | --- | --- | --- | --- |
| `packaged8`, 2 rendered | 15 s | 20 s | 30 on every process | about 4.6 GB | 2.5 GB |
| `packaged40`, 4 rendered | 25 s | did not start (see below) | 30 on the 36 without rendering; 16 on the 4 rendered, host included | about 14 GB | 5.0 GB |
| `editor8`, 2 rendered | 57 s | 62 s | 30 on every process | about 15.6 GB, so about 2 GB each | 2.2 GB |

What this supports:

- Forty processes of a packaged client fit easily in memory, at roughly a third of a gigabyte each, and all forty were in the room 25 seconds after the host started.
- The editor binary can host and join without cooking, as Erik's playtest tool assumes, at about 2 GB a process. Forty would need about 80 GB. That was not run.
- Rendered seats are the scarce resource. With four rendering at once each fell to 16 frames a second while the graphics card read 97% busy; with two, both held 30.

What it does not show, and why:

- No round with 40 players was played. The old game seats each arrival in the first squad with a free place, my automation then asked every player to move to a squad chosen from its seat number, and in a full room nobody can move. Nobody readied up. The fault is in the spike's automation, not the game. In the eight-player stages there were free seats, so the moves succeeded.
- Per-process memory and processor use were not measured: the packaged game starts through a shell script and the sampler read the script's process. The memory figures above come from the fall in the machine's available memory. The load average reads zero in this sandbox and says nothing.

### Corrected run (trial `squad-battle-royale-client-spike-20069588-11`, 2026-12-04)

Same machine. Players ready up where they are seated, and the sampler sums each game's whole process group. Each stage ran 90 seconds of play with every player walking.

| | 40 packaged, 2 rendered | 40 packaged, 4 rendered | 40 on the editor binary, 2 rendered |
| --- | --- | --- | --- |
| Everyone joined | 25 s | 29 s | 200 s |
| Round started | 31 s, 40 alive | 35 s, 40 alive | 125 s, with the first 8 only |
| Frame rate, rendered processes | 30 (lowest report 28) | 17 (lowest 10) | 30 (lowest 24) |
| Frame rate, processes without rendering | 30 (lowest 29) | 30 (lowest 14) | 30 (lowest 28) |
| Memory, one rendered process | 2.2 to 2.3 GB | 2.3 GB | 4.3 to 4.7 GB |
| Memory, one process without rendering | 0.53 GB | 0.53 GB | 3.0 GB |
| Memory, all 40 | 24 GB | 28 GB | 119 GB |
| Processor, all 40 | about 11 cores | about 11 cores | about 22 cores |
| Graphics memory | 2.5 GB | 5.0 GB | 2.2 GB |

Build times repeated within a few seconds of the first run: 130 s compile, 40 s assets, 64 s cook, 156 s package.

Findings:

- A full 40-player round runs on one machine with packaged clients: everyone in the room in 25 seconds, the round under way in 31, every process at 30 frames a second, 24 GB and about 11 of 32 cores.
- Two rendered seats is the limit for 30 frames a second on one A100. Four halve the rate for every rendered process, and briefly drag the others down.
- The editor binary is about six times heavier per process without rendering (3.0 GB against 0.53 GB) and slow to start: 40 took 200 seconds to join and 119 GB. That is at the edge of a 128 GB machine. For eight processes it is comfortable (about 16 GB, joined in under a minute).
- The editor stage did not play a 40-player round. The old game starts as soon as two full squads are ready, and the first eight editor processes were ready long before the rest had loaded, so the round ran with 8 while 32 waited in the room. The memory and processor figures are for 40 running processes all the same.

What this means for the verifier, as a recommendation for the owner to confirm:

- Run the small sessions (up to about 8 seats) on the editor binary, as Erik's tools do. No cook, no packaging requirement on the candidate.
- For the one full-room session, either give the verifier machine about 192 GB and accept three to four minutes for 41 editor processes to load, or cook and package the submission once (about four minutes for the stand-in) and run that session on packaged clients, which makes "the project packages for Linux" a delivery requirement. I lean to the first because it keeps one launch path and one requirement, if a machine that size is available; that has not been checked.
- Keep rendered seats to two per session. The planned `hud_map` session with three rendered seats should drop to two plus a second pass, or accept a lower frame rate.
- The verifier budget of 1.5 to 2 hours looks reachable: the build is minutes and a session's start-up is under a minute on the editor path for small rooms.

Limits that still apply: the stand-in is the old game with players only walking; the host is a listen server; a different game's content and replication load will differ.

## Validation

Reported by kind, as of 2026-12-04.

- Local checks: `uv run --frozen pytest tasks/static/game_dev/ue5/squad-battle-royale/checks` passes 7 checks. They cover only the reward formula ([scoring.py](tests/verifier/scoring.py)) and the output handling of the entry point ([verify.py](tests/verify.py)): fixed denominators, penalties, the floor rule, refusal of missing or duplicate results, stale reward removal, and no reward from the unfinished verifier. Ruff passes on `tests/`, `checks/` and `scripts/`.
- Oddish preflight: the staged bundle passes with no findings.
- Hosted environment validation, trial `squad-battle-royale-25bc78b1-0`, verification disabled, 16 processors and one A10G on Modal. It establishes the workspace and the tools on an empty project, nothing about the game:
  - The setup hook ran: inputs read-only under `/workspace/inputs/assets` (96 files), the project folder writable by `agent`, both tools on the path, the setup script removed.
  - The empty start project with GameObserve built from source in 171 seconds.
  - `ue-playtest` ran one rendered copy and saved its screenshot. The first launch took 202 seconds of wall time for 225 frames.
  - `ue-match` ran a rendered host and a joining copy without rendering in one room: the join succeeded and both wrote observation logs. The host rendered with Vulkan on the NVIDIA A10 using `-RenderOffscreen`, with no display server and no extra packages on the base image.
  - The screenshots are black because the engine's entry map is empty, so they prove a frame was captured, not that a scene renders.
  - Found: Unreal overwrites the `Name` option of a join address with the machine's user name. The network contract and `ue-match` now use a `PlayerName` option the game reads itself. That change has not been re-run.
- Hosted client-count spike: two runs, written up in [Client-count spike](#client-count-spike). A 40-player round ran on packaged clients of the stand-in game at 30 frames a second in 24 GB.
- Seed rollouts: two 12-hour runs started on task version 2 with verification disabled (see [For review](#for-review)). They produce no reward and are not solver results; they are candidates for an oracle starting point.
- Not done: no scripted session, no judge call, no oracle, no solver trial, no `harbor check`.

## Remaining work

| Phase | Work | Needs |
| --- | --- | --- |
| 1 | Spike: 40 headless clients and a few rendered seats on the hosted sandbox; measure time and memory | Owner go-ahead (GPU cost) |
| 2 | Asset kit, start project, GameObserve network fields, `ue-match`; fill the PUBG reference set | Owner approves the download list and supplies recorded clips |
| 3 | Oracle in vertical slices, each with its sessions; verifier reshaped from Erik's code | Owner go-ahead for seed rollouts |
| 4 | Brief and instruction; rewrite the restored reference index and animation notes for the new scope | Owner writes the core of `instruction.md` and `00_overview.md` |
| 5 | Controls (empty project, single-defect oracle mutants, a legitimate alternative), judge calibration, `harbor check`, task rating | |
| 6 | Oddish: no-op, oracle, solver trials, adversarial QA | Owner go-ahead |

The oracle counts as validated when the real verifier, in a fresh separate container on Oddish, scores it at or above 0.9 with every objective case passing in three consecutive runs.

## Development log

### 2026-12-04

First pass, executed:

- Deleted the local `tasks/static/game_dev/ue5/pubg-squads/` (19 GB, untracked, including its `experiment/` evidence and a local copy of Erik's Path of Master v7 scorer) and `local/tasks/swe-m2-game-developer/battle-royale/` (the older two-player draft).
- Not touched: the Oddish task `swe-m2_game-development_pubg-squads-85aa9566` (v1 to v46), which still holds the old package and oracle; the 289 files tracked in git at the pre-reorganization path `tasks/static/game_dev/pubg-squads/` (commit `2ac23e9d`), which were already absent from the working tree and whose deletion is unstaged; and the copies of that path inside two other worktrees under `.claude/worktrees/`.
- Created this README. No other file was added.

Owner rulings in the first pass: rooms of up to 40 players in squads of four; one map; a fixed set of weapons and vehicles; a check on character quality; reference media captured from our own oracle (superseded in the second pass); a small raw asset kit as the starting art; a 12-hour agent budget.

My choices, not yet confirmed by the owner: the folder name; the specific weapons, armour levels and vehicles in the scope table; no plane or parachute; third person only; knock-down and revive in scope; the verifier time budget; the 0.9 oracle threshold.

Why the old draft was dropped: its verifier had 39 bespoke checks and never produced a full scored oracle pass. The last oracle trial (v46, trial 196) scored 0 because the verifier's rebuild of the oracle crashed during the cook.

The engine and runner findings first listed here now live, extended, in [Lessons from the previous build](#lessons-from-the-previous-build).

Second pass, after the owner revised the plan. Owner rulings: real PUBG artifacts seed the reference, replacing the oracle-capture ruling above; the Oddish task is to be deleted completely; all feedback from the earlier iterations is kept.

Executed:

- Read the old README in full, its `animation_notes.md` and the keyframe index from git commit `2ac23e9d`, and the Oddish version list (46 versions). Wrote the "Lessons from the previous build" section from them.
- Restored ten files from that commit into `environment/inputs/assets/brief/reference/pubg/`: eight stills, `keyframes/index.md` and `animation_notes.md`. All ten match their git blobs (`git hash-object` against `git rev-parse 2ac23e9d:<path>`).
- Rewrote the reference part of "What the agent sees" for PUBG material.

Not done: the Oddish task was not deleted. `oddish delete swe-m2_game-development_pubg-squads-85aa9566 --yes` stops in the CLI with "Cleanup is not available for hosted Oddish instances"; the CLI allows only per-trial deletes on the hosted service. A per-trial delete of trial 196 returned 403, "Insufficient scope. Required: full, got: tasks". Nothing on Oddish changed: the task is still at v46 with all its trials. Removing it needs the owner in the dashboard or an Oddish operator.

Found on Oddish while preparing the delete: five experiments named for the old task. `15ef5f35` (verification, 56 trials), `37f5c1df`, `a43875f9` and `4b9da8ed` (muzzle footage, 5 trials) hold only this task. `78d12e29` (recorder diagnostics) also holds two helper tasks, `ridge-squad-frame-judge-calibration-6b50c122` and `ridge-engine-image-inventory-9f44e425`.

Oddish version messages of the old task, copied here so they are at hand:

- v37: Retarget human locomotion, fit the four carried models to both hands, and verify the two native views.
- v38: Seat surviving squad members on the chair slats, ground their boots, fit the eating and equipment poses to the hands and forearms, and verify both camera views.
- v40: Keep both animated wrists within reach during elevated views and reloads, and fit each held prop against the visible shoulder. Includes the local animation reference, four outfits, independent compasses and the accelerating blue zone.
- v41: Fit the survivor's articulated hands and shoulder to each visible model and capture the same character from opposing views.
- v42: Keep the first-person sleeves connected to the shoulder through changes of stance.
- v43: Preserve the fingers at their imported size when posing the playable hands.
- v44: Attach muzzle flashes and visible tracers to the posed weapon in both player views.

Third pass. Owner ruling: the Oddish task is kept as a history reference, and the instruction to delete it is withdrawn. The task `swe-m2_game-development_pubg-squads-85aa9566` (v1 to v46), its five experiments and the two helper tasks stay as they are. It is an archive only: no new versions or trials go to it, and the rebuilt task will be uploaded under its own name. No further delete attempts are made.

Fourth pass. The owner said to start the spike, then gave a standing go-ahead for the download list, seed rollouts, writing the instruction and the final Oddish review runs, and asked for one list of everything to review; that list is [For review](#for-review) at the top.

Executed:

- Built the client-count spike (see [Client-count spike](#client-count-spike)) and submitted it to Oddish as task `squad-battle-royale-client-spike-20069588`, experiment `c6333005`. Trial 0 failed before starting: its image was built from a Dockerfile, and the Modal build could not pull the private engine base ("authentication required"). Version 2 names the base image as `docker_image` and does its setup at run time; trial 4 is that run.
- Downloaded two Krafton stills and eleven item pictures, listed with URLs and sizes in [Reference material](#reference-material), and rewrote the keyframe index and animation notes for the new scope.
- Drafted the nine brief chapters, the seven contracts and `instruction.md`. The game is called Holdout. The numbers (speeds, damage, zone table, timings, item placement, map coordinates) are mine and are listed for review.
- Assembled a first asset kit from the old oracle's CC0 art in git.
- Copied Erik's empty start project, GameObserve plugin and `ue-playtest` from Incident X unchanged except for the project description, and wrote `ue-match`, which runs a host and joining copies with one input trace each. `ue-match` has only been syntax-checked locally.
- Wrote `task.toml`, the workspace setup script and `scripts/package_task.py`, staged a bundle, passed Oddish preflight, and submitted an environment-validation trial (task `squad-battle-royale-25bc78b1`, experiment `c7dbd4c6`, verification disabled). Its solution only checks the workspace, builds the empty project, runs one copy and then two copies in one room.

Decisions I made that the owner has not seen: a listen host instead of a dedicated server, because the installed engine cannot build a server target and a listen host works with both the editor binary and a packaged client; a practice start (`allow_partial_squads`) so one process can play a round; number keys and Enter for squad and ready in the room so that copies without rendering can take seats; the kit without animation clips.

Later the same night:

- The environment-validation trial passed (details under [Validation](#validation)). It showed that Unreal overwrites the `Name` option of a join address, so the network contract and `ue-match` now use `PlayerName`.
- The spike's first run gave the build times and the eight-player and editor figures in [Client-count spike](#client-count-spike), and exposed two faults in the spike itself. A corrected run is submitted.
- Wrote the verifier's contracts, scoring and entry point with seven local checks, and the planned session list.
- Started the two seed rollouts on task version 2 at about 03:20 UTC with `--disable-verification --no-baseline-gate`: Claude Code with Opus 5.5 and Codex with gpt-6.2-sol, both at effort `max` (Oddish's trial records show `max` for both). Agent machine: 16 processors, 64 GB, one A10G, no network.

- The corrected spike run finished; its table and what it means for the verifier are in [Client-count spike](#client-count-spike).
- The first Claude Code rollout (trial `-7`) failed after three minutes of retries: the sandbox could not reach the model ("Connection dropped"), no tokens spent. Oddish adds the model's host for closed-network tasks on its own, which worked for Codex, but not for this Bedrock model. Restarted as trial `-12` with `--allow-agent-host bedrock-runtime.us-east-1.amazonaws.com --agent-env AWS_REGION=us-east-1`, the fix Orange's notes record for the same problem. At 04:16 UTC trial `-12` had been working for several minutes (reading the kit's FBX, building the project) and trial `-9` was writing game source. Both have a 12-hour limit, so they end by about 15:20 and 16:00 UTC. I am not watching them; their results are to be read when they finish.

Not done: the verifier's sessions and judge (the entry point refuses to produce a reward), the oracle, judge calibration, `harbor check`, task ratings, the final Oddish review runs. The rollouts were started on a brief the owner has not reviewed.
