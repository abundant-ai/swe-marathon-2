# What the agent's image contains

`task.toml` runs the agent in the prebuilt image

    022499036267.dkr.ecr.us-east-1.amazonaws.com/unreal-engine/games/incident-x/linux@sha256:d12aa8f0fa1d9ef6d673352e2689b6b2a66aab24ffa1793551db624df09fdbe6

This folder lets a reviewer audit everything that image adds without downloading the engine:

- `Dockerfile` is the exact build definition of that image (sha256 `82cebbb8529bf18e6ef80cc4c906078f203f5a0d2aa66885eb181b66c34b2593`).
  Its `FROM` line pins the base image, which contains Ubuntu 22.04, the stock Unreal Engine 5.8.4 tree in `/opt/unreal`,
  the users `agent` (uid 1001) and `ue` (uid 1000), and `/usr/local/bin/sleep` (the container keep-alive; it prints resource
  figures for `sleep infinity`). Harbor does not build this Dockerfile; the image was built from it and pushed under the
  digest above.
- `inputs/` is the build context the Dockerfile copies: `inputs/assets/brief` (the design brief, at
  `/workspace/inputs/assets/brief`), `inputs/assets/tools` (`ue-playtest`, `build-and-run.sh`, also installed in
  `/usr/local/bin`) and `inputs/assets/UEGame` (the empty start project, also at `/opt/library/UEGame`). These are the only
  task files in the image. Their bytes in the image were compared with this folder after the build: identical.
- `image-contents.tsv` lists every path in the image outside `/opt/unreal`, with mode, owner, size and sha256
  (30476 paths; 30470 visible to the agent user).
- Nothing from `tests/` is in the image: a walk of the whole filesystem (330503 files) found no grader,
  judge, cases, rubric or test script file and no `/tests`, `/solution` or grader directory. `tests/` reaches the container
  only for grading, after the agent phase.
- Startup: the image's entry is Harbor's `sleep infinity`; there is no login message, no MOTD and no profile script except
  `/etc/profile.d/01-locale-fix.sh` (Ubuntu `base-files`) and `/etc/profile.d/ubt-no-detour.sh` (one environment variable
  for UnrealBuildTool, see the Dockerfile). `/home/agent/.bashrc` is Ubuntu's `/etc/skel/.bashrc`.

## Word scan of the agent's view
Every file the agent can read outside the engine, plus everything no Ubuntu package owns, was searched for
benchmark, eval, evaluation, grader, verifier, checker, test case, rubric and score (case-insensitive; image environment
variables too: none). Remaining hits:

| path | words | note |
|---|---|---|
| `/etc/profile.d/01-locale-fix.sh` | eval | the shell builtin `eval` (stock Ubuntu file) |
| `/home/agent/.bashrc` | eval | the shell builtin `eval` (stock Ubuntu file) |
| `/usr/local/bin/ue-playtest` | benchmark | the Unreal command-line switch `-benchmark` (fixed time step, focus and audio handling for unattended runs) |
| `/workspace/inputs/assets/tools/ue-playtest` | benchmark | the Unreal command-line switch `-benchmark` (fixed time step, focus and audio handling for unattended runs) |

Stock Ubuntu packages and the engine tree contain these words in their own code and are not task material.

## Engine tree (`/opt/unreal`, not shipped here)
| directory | files | bytes |
|---|---:|---:|
| `/opt/unreal/Directory.Build.props` | 1 | 900 |
| `/opt/unreal/Directory.Build.targets` | 1 | 1,308 |
| `/opt/unreal/Engine/Binaries` | 20270 | 23,284,414,623 |
| `/opt/unreal/Engine/Build` | 211 | 35,660,104 |
| `/opt/unreal/Engine/Config` | 88 | 772,836 |
| `/opt/unreal/Engine/Content` | 40056 | 1,571,965,076 |
| `/opt/unreal/Engine/DerivedDataCache` | 1 | 1,134,377,482 |
| `/opt/unreal/Engine/Documentation` | 837 | 15,663,919 |
| `/opt/unreal/Engine/Extras` | 11141 | 3,529,589,666 |
| `/opt/unreal/Engine/Intermediate` | 21812 | 5,378,594,351 |
| `/opt/unreal/Engine/Platforms` | 93 | 148,797,218 |
| `/opt/unreal/Engine/Plugins` | 133840 | 34,571,544,181 |
| `/opt/unreal/Engine/Programs` | 66 | 247,774 |
| `/opt/unreal/Engine/Shaders` | 1227 | 13,803,935 |
| `/opt/unreal/Engine/Source` | 64667 | 6,188,235,773 |
| `/opt/unreal/FeaturePacks/TP_FirstPerson.upack` | 1 | 139,281 |
| `/opt/unreal/FeaturePacks/TP_FirstPersonBP.upack` | 1 | 137,661 |
| `/opt/unreal/FeaturePacks/TP_HandheldARBP.upack` | 1 | 1,128,439 |
| `/opt/unreal/FeaturePacks/TP_ThirdPerson.upack` | 1 | 186,185 |
| `/opt/unreal/FeaturePacks/TP_ThirdPersonBP.upack` | 1 | 186,087 |
| `/opt/unreal/FeaturePacks/TP_TopDown.upack` | 1 | 138,578 |
| `/opt/unreal/FeaturePacks/TP_TopDownBP.upack` | 1 | 138,405 |
| `/opt/unreal/FeaturePacks/TP_VehicleAdvBP.upack` | 1 | 118,487 |
| `/opt/unreal/FeaturePacks/TP_VirtualRealityBP.upack` | 1 | 139,132 |
| `/opt/unreal/Templates/Media` | 5 | 855,881 |
| `/opt/unreal/Templates/TP_AEC_ArchvisBP` | 50 | 4,635,792 |
| `/opt/unreal/Templates/TP_AEC_BlankBP` | 13 | 241,076 |
| `/opt/unreal/Templates/TP_AEC_CollabBP` | 10 | 231,424 |
| `/opt/unreal/Templates/TP_AEC_HandheldARBP` | 14 | 2,437,362 |
| `/opt/unreal/Templates/TP_AEC_ProdConfigBP` | 41 | 2,742,571 |
| `/opt/unreal/Templates/TP_Blank` | 13 | 113,659 |
| `/opt/unreal/Templates/TP_BlankBP` | 8 | 106,701 |
| `/opt/unreal/Templates/TP_DMXBP` | 28 | 12,379,746 |
| `/opt/unreal/Templates/TP_FirstPerson` | 408 | 6,537,149 |
| `/opt/unreal/Templates/TP_FirstPersonBP` | 83 | 1,049,000 |
| `/opt/unreal/Templates/TP_HandheldARBP` | 14 | 2,909,419 |
| `/opt/unreal/Templates/TP_InCamVFXBP` | 38 | 4,288,626 |
| `/opt/unreal/Templates/TP_ME_BlankBP` | 13 | 187,168 |
| `/opt/unreal/Templates/TP_ME_CineBP` | 51 | 1,096,387 |
| `/opt/unreal/Templates/TP_ME_VProdBP` | 39 | 20,320,255 |
| `/opt/unreal/Templates/TP_MFG_BlankBP` | 16 | 373,705 |
| `/opt/unreal/Templates/TP_MFG_CollabBP` | 10 | 219,697 |
| `/opt/unreal/Templates/TP_MFG_HandheldARBP` | 17 | 7,703,834 |
| `/opt/unreal/Templates/TP_MFG_ProdConfigBP` | 53 | 29,789,762 |
| `/opt/unreal/Templates/TP_MotionDesignBP` | 10 | 3,448,818 |
| `/opt/unreal/Templates/TP_PhotoStudioBP` | 79 | 193,655,495 |
| `/opt/unreal/Templates/TP_SIM_Blank` | 15 | 169,952 |
| `/opt/unreal/Templates/TP_SIM_BlankBP` | 8 | 167,633 |
| `/opt/unreal/Templates/TP_ThirdPerson` | 684 | 6,751,713 |
| `/opt/unreal/Templates/TP_ThirdPersonBP` | 82 | 771,108 |
| `/opt/unreal/Templates/TP_TopDown` | 382 | 7,004,821 |
| `/opt/unreal/Templates/TP_TopDownBP` | 93 | 1,273,612 |
| `/opt/unreal/Templates/TP_UEIntro_BP` | 610 | 40,618,017 |
| `/opt/unreal/Templates/TP_VehicleAdv` | 224 | 62,284,353 |
| `/opt/unreal/Templates/TP_VehicleAdvBP` | 94 | 3,116,310 |
| `/opt/unreal/Templates/TP_VirtualRealityBP` | 13 | 173,110 |
| `/opt/unreal/Templates/TP_nDisplayBP` | 62 | 83,731,974 |
| `/opt/unreal/Templates/TemplateCategories.ini` | 1 | 5,811 |
| `/opt/unreal/Templates/TemplateResources` | 2425 | 560,066,743 |
| `/opt/unreal/zen-manifest.json` | 1 | 32,244,092 |
