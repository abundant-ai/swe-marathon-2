#!/usr/bin/env bash
# incident-x-from-scratch scoring entry. Builds and plays /workspace/exports/project/UEGame.uproject,
# scores it against tests/rubric.json and writes {"reward": x} to /logs/verifier/reward.json; logs and runtime evidence go to /logs/artifacts/.
# No reward is ever pre-written: on an infrastructure failure it exits non-zero and writes none.
# Whole-game scorer (rubric.json criteria from scripted play sessions + LLM judge) for Harbor's shared-verifier mode: Harbor runs this
# as root inside the agent's container after the agent phase, and uploads tests/ only at scoring time (it empties /tests before each step).
#  - root: lock the hidden files, stop every process the agent left behind, prepare a private work dir
#  - grader: runs as root; it builds the project (UnrealBuildTool runs the agent's *.Build.cs / *.Target.cs) and launches Unreal
#    as the image's `ue` user (uid 1000), never root and never `agent` (uid 1001): the agent's code cannot read or modify the
#    grader, judge, cases or tools (root-only below), and the agent itself can never read the grader, cases or work dir
#  - root again: delete the hidden files and temp leftovers, lock /logs/verifier so a later step's agent cannot read them
set -u
T="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VU=ue
chown -R root:root "$T" 2>/dev/null; chmod -R go-rwx "$T" 2>/dev/null || true
# the playtest tool the grader runs (as `ue`) stays root-owned and read-only for everyone else
chown root:root /usr/local/bin/ue-playtest 2>/dev/null; chmod 755 /usr/local/bin/ue-playtest 2>/dev/null || true
MARK=$(mktemp /root/.verify_start.XXXXXX)

# Stop everything the agent left running. Only the container keepalive survives: PID 1 (Harbor's `sh -c "sleep infinity"`,
# run as the image user `agent`) and its real /usr/bin/sleep child (a sleep binary cannot run code). Processes are
# frozen first and then killed, in several rounds, so nothing can respawn in between.
agent_procs() {
  for p in $(pgrep -u agent); do
    [ "$p" = 1 ] && continue
    # /proc/<pid>/exe is only readable by the process owner here (no CAP_SYS_PTRACE), so read it as `agent`
    if [ "$(runuser -u agent -- readlink "/proc/$p/exe" 2>/dev/null)" = /usr/bin/sleep ] && [ "$(ps -o ppid= -p "$p" | tr -d ' ')" = 1 ]; then continue; fi
    echo "$p"
  done
}
for round in 1 2 3 4 5; do
  P=$(agent_procs); [ -z "$P" ] && break
  kill -STOP $P 2>/dev/null; kill -KILL $P 2>/dev/null; sleep 1
done
echo "[test.sh] agent processes left: $(agent_procs | wc -l)"

# Output dir: Harbor creates /logs/verifier world-writable. The grader's playtest output under report/ is written by `ue`,
# so the dir is root:ue 710: root and ue can enter it, the agent cannot even traverse it.
# No reward is ever pre-written: reward.json / reward.txt are produced only by a completed scoring run (grader.py, last step).
# Stale ones (an earlier step of this trial) are removed so an aborted run cannot leave a score behind.
mkdir -p /logs/verifier /logs/artifacts && rm -rf /logs/verifier/reward.json /logs/verifier/reward.txt /logs/verifier/reward-details.json /logs/verifier/breakdown.json /logs/verifier/*.tmp
chown root:$VU /logs/verifier; chmod 710 /logs/verifier
# /logs/artifacts is world-writable during the agent phase: drop anything the agent may have planted where the scorer writes
# (report = screenshots the judge reads, game archive, judge/details mirrors); report/ is root:ue, reachable by `ue` only
rm -rf /logs/artifacts/report /logs/artifacts/game /logs/artifacts/judge /logs/artifacts/reward-details.json
# 751: the grader's isolated lane users (not in group ue) must traverse it to reach their own session output dirs; no listing
mkdir -p /logs/artifacts/report && chown root:$VU /logs/artifacts/report && chmod 751 /logs/artifacts/report
# The grader runs as root (hidden files stay root-only) and itself builds the project and launches Unreal as `ue`.
# The work dir must be reachable by `ue` AND by the grader's isolated lane users (execution.workers == 2), who cannot traverse
# ue's private home (mode 750). Work dir, its sibling dirs (lanes, canaries, warm cache) and the pristine start copy live in one
# root-owned base dir on the container's root filesystem (not agent-writable, same filesystem so hard links work):
# mode 711 = traverse only. Every agent process is already stopped; the base dir is deleted below.
VB=/opt/.verify; rm -rf "$VB"; mkdir -p "$VB"; chown root:root "$VB"; chmod 711 "$VB"
W=$VB/work; WT=/home/$VU/.verify_tmp; S=$VB/start; rm -rf "$WT"; mkdir -p "$WT"; chown $VU:$VU "$WT"; chmod 700 "$WT"
# start project = a private copy of the image's pristine EMPTY project (the grader hard-links it into its work dir and chowns
# that to `ue`; a copy keeps /opt/library/UEGame itself untouched); the verifier's own GameObserve (grader/plugins/) replaces its copy
cp -a /opt/library/UEGame "$S"
echo "[test.sh] fs: $(stat -c '%d %a %U:%G %n' / /opt "$VB" /tmp /home/$VU /logs /logs/artifacts /logs/artifacts/report /logs/verifier 2>&1 | tr '\n' ';')"
umask 022
# Judge credentials ([verifier.env]) reach only grader.py, which runs as root and removes them from its environment before it starts
# anything (the build and the Unreal sessions as `ue`, ImageMagick); `ue` cannot read a root process's /proc/<pid>/environ, and the
# judge is called only after every `ue` process is gone.
TMPDIR="$WT" TASK_DIR="$T/grader" START_DIR="$S" SUBMISSION_DIR=/workspace/exports/project \
  VERIFIER_WORK="$W" VERIFIER_OUT=/logs/verifier ARTIFACTS_OUT=/logs/artifacts python3 "$T/grader/run.py"
rc=$?
# Guard: a completed run whose gate (the same built game, run first) simulated frames but whose later play sessions all
# simulated nothing is an infrastructure failure (e.g. the sessions could not reach their work dir), never a score.
# A gate with 0 frames is the grader's own verdict (pristine canary ran: agent defect; canary failed: grader already exits 3): kept.
if [ $rc -eq 0 ]; then
  python3 - <<'GUARD'
import glob, json, os, sys
try: built = json.load(open("/logs/verifier/reward-details.json")).get("build_ok") is True
except Exception: built = False
dirs = sorted(d for d in glob.glob("/logs/artifacts/report/sessions/*") if os.path.isdir(d))
def frames(d):
    try: return json.load(open(os.path.join(d, "summary.json"))).get("frames_simulated") or 0
    except Exception: return 0
gate = frames("/logs/artifacts/report/gate")
if built and gate > 0 and dirs and all(frames(d) == 0 for d in dirs):
    print(f"[test.sh] guard: gate simulated {gate} frames but all {len(dirs)} play sessions simulated 0 frames"); sys.exit(3)
GUARD
  if [ $? -eq 3 ]; then rc=97; fi
fi
if [ $rc -ne 0 ]; then
  # infrastructure failure (grader crash, Unreal unable to run a pristine project, judge unreachable after retries, invalid rubric):
  # the spec requires an error, never an invalid score
  rm -rf /logs/verifier/reward.json /logs/verifier/reward.txt
  echo "[test.sh] INFRASTRUCTURE ERROR: scoring did not complete (grader exit $rc); no reward written. Agent defects (e.g. a project that fails to build) are scored, not errors."
fi

# Save the delivered game for later play/inspection (does not affect the reward; failures only warn):
# /logs/artifacts/game/incident-x-project.tar.zst = Source, Content, Config, Plugins, Demos, *.uproject without Binaries, Intermediate,
# Saved, DerivedDataCache. The scorer builds only the editor target (no packaged build), so there is no runnable build to add.
# Harbor collects /logs/artifacts before the verifier runs, so the game archive and the report are also linked into /logs/verifier/.
(
  set +e
  G=/logs/artifacts/game; mkdir -p "$G"; P=/workspace/exports/project
  if [ -d "$P" ]; then
    cd "$P" && items=$(for x in Source Content Config Plugins Demos *.uproject; do [ -e "$x" ] && printf '%s\n' "$x"; done)
    if [ -n "$items" ]; then
      printf '%s\n' "$items" | timeout 1800 tar --exclude=Binaries --exclude=Intermediate --exclude=Saved --exclude=DerivedDataCache \
        -I 'zstd -T0 -3' -cf "$G/incident-x-project.tar.zst" -T - \
        && echo "[test.sh] game archive: $G/incident-x-project.tar.zst ($(du -h "$G/incident-x-project.tar.zst" | cut -f1))" \
        || { echo "[test.sh] warning: could not archive the delivered project"; rm -f "$G/incident-x-project.tar.zst"; }
    else echo "[test.sh] warning: nothing to archive in $P"; fi
  else echo "[test.sh] warning: no delivered project at $P"; fi
  mkdir -p /logs/verifier/game
  for f in "$G"/*; do [ -f "$f" ] && { ln -f "$f" /logs/verifier/game/ 2>/dev/null || cp -f "$f" /logs/verifier/game/; }; done
  [ -d /logs/artifacts/report ] && { rm -rf /logs/verifier/report; cp -al /logs/artifacts/report /logs/verifier/report 2>/dev/null || { rm -rf /logs/verifier/report; cp -a /logs/artifacts/report /logs/verifier/report; }; }
  chmod -R a+rX "$G" /logs/verifier/game 2>/dev/null
) || true
# Shrink what Harbor downloads from /logs/verifier (reward.json is already written; nothing here affects it or the exit code):
# in the /logs/verifier/report copy only, each observe.jsonl becomes observe.jsonl.zst (zstd --rm drops only that hard link, so
# the /logs/artifacts copy stays raw). A file whose compression fails or times out stays raw; a partial .zst is removed.
(
  set +e
  if [ -d /logs/verifier/report ] && command -v zstd >/dev/null 2>&1; then
    timeout 120 find /logs/verifier/report -type f -name observe.jsonl -exec zstd -q -T0 -3 --rm {} \; 2>/dev/null
    find /logs/verifier/report -type f -name observe.jsonl.zst 2>/dev/null | while read -r z; do [ -e "${z%.zst}" ] && rm -f "$z"; done
  fi
  echo "[test.sh] output size: $(du -sh /logs/verifier /logs/artifacts 2>/dev/null | tr '\n\t' '; ')"
) || true

pkill -9 -u $VU 2>/dev/null || true
# isolated lane users the grader could not remove (grader killed by the verifier timeout)
for u in $(getent passwd | awk -F: '$1 ~ /^uev_/ {print $1}'); do pkill -9 -u "$u" 2>/dev/null; sleep 0.2; userdel "$u" 2>/dev/null; done
sleep 1
rm -rf "$T/grader" "$T/rubric.json" "$W" "$WT" "$S" "$VB"
# Unreal / build temp leftovers from grading (owned by ue, or engine temp names created by root during the build)
find /tmp /var/tmp /dev/shm -xdev -regextype posix-extended -mindepth 1 -maxdepth 1 -newer "$MARK" \( -user $VU -o \
  -regex '.*/(Uba|uba_|Zen_|UnrealEditor|UnrealTraceServer|CrashReport|UE-|UnrealBuildTool).*' \) -exec rm -rf {} + 2>/dev/null
rm -f "$MARK"
chown -R root:root /logs/verifier 2>/dev/null; chmod -R go-rwx /logs/verifier 2>/dev/null || true
# judge prompts (they contain the rubric anchors) and details mirrored to /logs/artifacts: root-only, like /logs/verifier
for f in /logs/artifacts/judge /logs/artifacts/reward-details.json /logs/artifacts/report /logs/artifacts/game; do [ -e "$f" ] && { chown -R root:root "$f"; chmod -R go-rwx "$f"; }; done
exit $rc
