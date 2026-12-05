# Agent image: what the agent sees

The task runs in the prebuilt image pinned in `task.toml` (`[environment] docker_image`,
`sha256:06989f054079a5320ac36d9112bd3b36e9a0495b644599942fbb836ed1d9cb56`). The image is about 114 GB because it holds a full
Unreal Engine 5.8.4 installed build, so it is not rebuilt from the task package. This folder lets a reviewer audit everything
the agent can read in it without the engine. Nothing here is used at run time; the verifier does not read this folder.

| File | Content |
|---|---|
| `../../environment/Dockerfile` | the build recipe of the task layers on top of the engine base image |
| `image-contents.txt` | generated inside the image as user `agent`: environment variables, engine version and file count, directory listings, sha256/mode/owner/size of every file under `/workspace`, `/opt/library`, `/usr/local`, `/etc/profile.d`, `/etc/environment`, `/home/agent`, `/opt/zen-data`, and the Debian package list |
| `files/` | byte-exact copies of the files the task adds to the image outside `/workspace/inputs`: `files/usr/local/bin/` (`ue-playtest`, `build-and-smoke.sh`), `files/etc/` (environment and profile scripts) |

The `/workspace/inputs` tree (brief with its 209 reference screenshots, tools, empty `UEGame` start project) is in
`../../environment/inputs/`, and the `sleep` keepalive shim is in `../../environment/extra/`. `/opt/library/UEGame` is
byte-identical to `environment/inputs/assets/UEGame`.

Agent-visible surfaces of the image, in full:
- `/workspace/inputs/assets/` (read-only): `brief/`, `tools/`, `UEGame/`. `/workspace/exports/project/` starts empty (agent-owned).
- `/usr/local/bin/`: `ue-playtest`, `build-and-smoke.sh`, `sleep` (diagnostic shim that execs `/usr/bin/sleep`).
- `/opt/unreal` (engine, unmodified Epic installed build), `/opt/zen-data` (empty shared derived-data cache), stock Ubuntu 22.04 packages.
- No grader, rubric, cases, judge, reference solution or test files are present in the image (`/tests` and `/logs` are absent during the agent phase).
