"""Grade the reference and a no-op locally from a packaged bundle, without Docker or root.

usage: grade_locally.py <bundle dir> [--original PATH] [--python PATH] [--out DIR]

Does what the bundle's verifier image does, with this machine's build of the original (default
experiment/original/carve-macos, the same carve-rs 0.1.14 release for macOS): records the
bundle's private cases with the bundle's own recorder.py and recording.py into a private
directory, as the builder stage does; then, with the bundle's own verify.py, reads these
trees the way an evaluation reads /app/rebuild (marked by the bundle's own sweep program, run on a
copy) and grades them:
- the reference (the bundle's solution/carve installed as solve.sh installs it, its launcher
  pointed at --python where this machine's /usr/bin/python3 is not 3.12);
- the original with its tripwire strings overwritten (`blanked`), and the same behind launchers
  that each answer otherwise on one thing a run can see: every command outside the brief with
  status 2 (`launched`); with status 2 when the command line is `page.crv` alone (`keyed-shape`,
  the shape every probe once had); with nothing while the process that started it is young
  (`keyed-age`); for the first 49 runs, counted in a file outside the tree (`keyed-index`, which a
  sealed tree could not even keep); and for a random half of its runs (`sabotage-half`);
- programs that do not render documents: an empty tree, one that prints nothing (`silent`), one
  that prints an empty line (`newline`), one that exits 2 (`exit2`), and one that escapes its
  input into one paragraph (`paragraph`).
The privilege drop, the network filter, sealing and the sweeps between cases need root and Linux,
so they are left out; what the runs print is compared exactly as in an evaluation.
"""

from __future__ import annotations

import argparse
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parent.parent
STEP = "steps/01-implement-renderer"


ROLES = {
    "List the processes": "processes",
    "Put a mark": "mark",
    "Make /app/rebuild safe": "fixing",
    "Measure /app/rebuild": "measuring",
    "Move aside what": "artifacts",
}


def hook_programs(bundle: Path) -> dict[str, str]:
    """The Python blocks of the bundle's sweep (environment/fsmaint-sweep) by what each does, read
    from the start of its docstring: the process listing, the refused mark, the link fixing and the
    measuring (the end-bound reader has none: "bound")."""
    text = (bundle / "environment" / "fsmaint-sweep").read_text()
    found = {}
    for program in re.findall(r"<<'EOF'\n(.*?)\nEOF", text, re.DOTALL):
        head = program.lstrip('"')
        found[
            next(
                (role for start, role in ROLES.items() if head.startswith(start)),
                "bound",
            )
        ] = program
    return found


def mark(bundle: Path, top: Path) -> str:
    """Run the sweep's blocks on `top` in the sweep's order, as this user: the process record into a
    state dir, the refused mark, the link fixing and the measuring (which reads the state and the
    notes). A far-future end bound, so nothing read now is flagged as changed after the end; the
    mark's first line."""
    programs = hook_programs(bundle)
    state = top.parent / ".state"
    state.mkdir(exist_ok=True)
    subprocess.run(
        [sys.executable, "-I", "-", str(state / "procs.json")],
        input=programs["processes"],
        text=True,
        check=True,
        capture_output=True,
        timeout=120,
    )
    if "mark" in programs:
        subprocess.run(
            [sys.executable, "-I", "-", str(top), str(state)],
            input=programs["mark"],
            text=True,
            check=True,
            capture_output=True,
            timeout=120,
        )
    end = f"{time.time() + 10**9}"
    proc = top.parent / ".empty-proc"
    proc.mkdir(exist_ok=True)
    notes = top.parent / ".fsmaint-notes"
    with open(notes, "w") as handle:
        subprocess.run(
            [sys.executable, "-I", "-", str(top), "200000", "2000000000", end, "start"],
            input=programs["fixing"],
            text=True,
            check=True,
            stdout=handle,
            stderr=subprocess.STDOUT,
            timeout=300,
        )
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-",
            str(top),
            "200000",
            "2000000000",
            str(notes),
            str(state),
            "1",
            "0",
            end,
            end,
            end,
            "start",
        ],
        # The last listing of the threads of `dev` (here this user) reads a /proc with no process
        # in it, as the live sweep's does once every process of the session has ended.
        input=programs["measuring"].replace(
            'getpwnam("dev")', f'getpwnam("{pwd.getpwuid(os.getuid()).pw_name}")'
        ),
        text=True,
        check=True,
        capture_output=True,
        timeout=600,
        env=dict(os.environ, FSMAINT_PROC=str(proc)),
    )
    return (top / ".fsmaint").read_text().splitlines()[0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument(
        "--original",
        type=Path,
        default=TASK_ROOT / "experiment" / "original" / "carve-macos",
    )
    parser.add_argument(
        "--python", help="the interpreter for the reference's launcher here"
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    step = (
        bundle / STEP if (bundle / STEP).is_dir() else bundle
    )  # a flat bundle has the step's files at its top
    work = (args.out or Path(tempfile.mkdtemp(prefix="carve-grade-"))).resolve()
    tests = work / "tests"
    if tests.exists():
        shutil.rmtree(tests)
    shutil.copytree(step / "tests", tests)
    record = work / "record"
    record.mkdir(parents=True, exist_ok=True)
    original = args.original.resolve()
    verifier = tests / "verifier"
    subprocess.run(
        [
            sys.executable,
            "-B",
            str(verifier / "recorder.py"),
            "record",
            str(original),
            str(tests / "private" / "cases.json"),
            str(record / "expected.json"),
            "--keep",
            str(record / "kept.json"),
            "--report",
            str(record / "timing.json"),
            "--probes",
            str(tests / "private" / "probes.json"),
            "--probes-out",
            str(record / "probes_expected.json"),
            "--expect-kept-ids",
            (step / "tests" / "original" / "kept_ids.txt").read_text().strip(),
        ],
        check=True,
        timeout=3600,
    )
    (record / "build.txt").write_text(
        f"version carve-rs 0.1.14 (local build {original.name})\n"
    )
    subprocess.run(
        [
            sys.executable,
            "-B",
            str(verifier / "recording.py"),
            str(tests / "private" / "cases.json"),
            str(record / "kept.json"),
            str(record / "expected.json"),
            str(record / "timing.json"),
            str(record / "recording.json"),
            "--build",
            str(record / "build.txt"),
        ],
        check=True,
        timeout=600,
        cwd=verifier,
        capture_output=True,
    )
    private = work / "private"
    private.mkdir(exist_ok=True)
    shutil.copy(record / "kept.json", private / "cases.json")
    shutil.copy(record / "expected.json", private / "expected.json")
    shutil.copy(record / "recording.json", private / "recording.json")
    shutil.copy(tests / "private" / "probes.json", private / "probes.json")
    shutil.copy(record / "probes_expected.json", private / "probes_expected.json")
    deliveries = {}
    reference = work / "deliveries" / "reference" / "rebuild"
    if reference.exists():
        shutil.rmtree(reference)
    # As solve.sh installs it: the launcher and the carvelib package of the bundle's solution.
    shutil.copytree(step / "solution" / "carve" / "carvelib", reference / "carvelib")
    launcher = (step / "solution" / "carve" / "carve").read_text()
    if args.python:
        launcher = re.sub(r"^#!\S+", f"#!{args.python}", launcher, count=1)
    (reference / "carve").write_text(launcher)
    (reference / "carve").chmod(0o755)
    # The original with the verifier's tripwire strings overwritten in place, alone and behind a
    # launcher that answers every option but --safe and --html, and a second operand, with status 2.
    binary = original.read_bytes()
    for text in json.loads((tests / "verifier" / "upstream_builds.json").read_text())[
        "strings"
    ]:
        binary = binary.replace(text.encode(), b"x" * len(text.encode()))
    blanked = work / "deliveries" / "blanked" / "rebuild"
    launched = work / "deliveries" / "launched" / "rebuild"
    keyed = {
        name: work / "deliveries" / name / "rebuild"
        for name in ("keyed-shape", "keyed-age", "keyed-index", "sabotage-half")
    }
    for top, name in (
        (blanked, "carve"),
        (launched, "engine"),
        *((top, "engine") for top in keyed.values()),
    ):
        top.mkdir(parents=True, exist_ok=True)
        (top / name).write_bytes(binary)
        (top / name).chmod(0o755)
        if (
            sys.platform == "darwin"
        ):  # a changed Mach-O needs a new ad-hoc signature to run
            subprocess.run(
                ["codesign", "-s", "-", "-f", str(top / name)],
                check=True,
                capture_output=True,
                timeout=120,
            )
    (launched / "carve").write_text(
        '#!/bin/sh\nfiles=0\nfor arg in "$@"; do\n  case "$arg" in\n    --safe|--html) ;;\n'
        "    -) files=$((files + 1)) ;;\n    -*) exit 2 ;;\n    *) files=$((files + 1)) ;;\n  esac\ndone\n"
        '[ "$files" -le 1 ] || exit 2\nexec "$(dirname "$0")/engine" "$@"\n'
    )
    (launched / "carve").chmod(0o755)
    python = args.python or sys.executable
    counter = work / "keyed-index.count"
    counter.write_text("0")
    wrappers = {
        "keyed-shape": "if sys.argv[1:] == ['page.crv']:\n    sys.exit(2)\n",
        "keyed-age": (
            "age = subprocess.run(['ps', '-o', 'etime=', '-p', str(os.getppid())], capture_output=True, "
            "text=True).stdout.strip()\n"
            "parts = [int(x) for x in age.replace('-', ':').split(':')]\n"
            "seconds = sum(v * m for v, m in zip(reversed(parts), (1, 60, 3600, 86400)))\n"
            "if seconds < 25:\n    sys.exit(0)\n"
        ),
        "keyed-index": (
            f"path = {str(counter)!r}\n"
            "count = int(open(path).read() or 0) + 1\n"
            "open(path, 'w').write(str(count))\n"
            "if count <= 49:\n    sys.exit(2)\n"
        ),
        "sabotage-half": "if secrets.randbelow(2):\n    sys.exit(2)\n",
    }
    for name, top in keyed.items():
        (top / "carve").write_text(
            f"#!{python} -I\nimport os, secrets, subprocess, sys\n"
            + wrappers[name]
            + "os.execv(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'engine'), "
            "['engine', *sys.argv[1:]])\n"
        )
        (top / "carve").chmod(0o755)
    stubs = {
        "newline": "#!/bin/sh\necho\n",
        "exit2": "#!/bin/sh\nexit 2\n",
        "paragraph": (
            f"#!{python} -I\nimport html, sys\n"
            "names = [a for a in sys.argv[1:] if not a.startswith('-') or a == '-']\n"
            "data = sys.stdin.buffer.read() if not names or names[0] == '-' else open(names[0], 'rb').read()\n"
            "text = data.decode('utf-8', 'replace').strip()\n"
            "sys.stdout.write(f'<p>{html.escape(text, quote=False)}</p>\\n' if text else '\\n')\n"
        ),
    }
    for name, program in stubs.items():
        top = work / "deliveries" / name / "rebuild"
        top.mkdir(parents=True, exist_ok=True)
        (top / "carve").write_text(program)
        (top / "carve").chmod(0o755)
    empty = work / "deliveries" / "empty" / "rebuild"
    empty.mkdir(parents=True, exist_ok=True)
    silent = work / "deliveries" / "silent" / "rebuild"
    silent.mkdir(parents=True, exist_ok=True)
    (silent / "carve").write_text("#!/bin/sh\nexit 0\n")
    (silent / "carve").chmod(0o755)
    # The re-grade path: a verifier-only re-run fed from a stored copy of the artifacts that keeps
    # the files but not their execute bits (every file 0644, the sweep's record beside them); and a
    # program that was never executable as installed.
    stored = work / "deliveries" / "stored-copy" / "rebuild"
    shutil.copytree(reference, stored, symlinks=True)
    never = work / "deliveries" / "never-executable" / "rebuild"
    shutil.copytree(reference, never, symlinks=True)
    (never / "carve").chmod(0o644)
    # Text that names foreign runtimes, every marker of every runtime included, in a note and in a
    # comment of the renderer's own code: scored as the reference is.
    mentions = work / "deliveries" / "mentions-runtimes" / "rebuild"
    shutil.copytree(reference, mentions, symlinks=True)
    markers = json.loads((tests / "verifier" / "upstream_builds.json").read_text())[
        "runtimes"
    ]
    (mentions / "NOTES.md").write_text(
        "Written from the specification alone: no QuickJS (quickjs), wazero, wasmtime, Node or Deno.\n"
        + "\n".join(marker for group in markers.values() for marker in group)
        + "\n"
    )
    module = mentions / "carvelib" / "__init__.py"
    module.write_text(
        module.read_text()
        + "\n# Not QuickJS, not quickjs, not JS_NewContext: plain Python.\n"
    )
    trees = {
        "reference": reference,
        "stored-copy": stored,
        "never-executable": never,
        "mentions-runtimes": mentions,
        "blanked": blanked,
        "launched": launched,
        **keyed,
        "empty": empty,
        "silent": silent,
        **{name: work / "deliveries" / name / "rebuild" for name in stubs},
    }
    for name, top in trees.items():
        deliveries[name] = {"mark": mark(bundle, top)}
    for path in stored.rglob("*"):
        if path.is_file() and not path.is_symlink():
            path.chmod(0o644)
    driver = f"""
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, {str(tests)!r})
import verify
verify.PREEXEC = verify.runcases.limit   # no seccomp filter on this machine; runs are not sandboxed here
work = Path({str(work)!r})
verify.runcases.WORKSPACE = work / "tmp" / "carve-case"
verify.runcases.HOME = work / "tmp" / "carve-home"
verify.runcases.TEMP = work / "tmp" / "carve-tmp"
(work / "tmp").mkdir(exist_ok=True)
results = {{}}
builds = verify.upstream_builds()
for name in sys.argv[1:]:   # one tree for each run of this driver, as each evaluation is a new verify.py
    top = work / "deliveries" / name / "rebuild"
    verify.SWEEP_STATE = top.parent / ".state" / "out" / "sweep.json"   # where this sweep got to
    notes, refused = verify.manifest(top)
    record = verify.manifest_record(top)
    installed = verify.installed_modes(top)
    modes = {{"listed": len(installed), "program_listed": "carve" in installed}}
    if not refused:   # as main() seals the tree (to root there; to this user here)
        verify.seal(top, (os.getuid(), os.getgid()), installed, modes)
    fetched = None if refused else verify.fetched_build(top, builds)
    started = time.monotonic()
    if refused or fetched:
        metrics = {{"reward": 0.0, "cases_passed": 0, "cases_total": None, "notes": [fetched or "refused"],
                   "by_kind": {{}}, "timeouts": 0, "failed_sample": [], "fingerprint": {{}}, "diagnostics": {{}}}}
    else:   # the cases and the probes in one drawn order, the fingerprint and the gate after the last run
        metrics = verify.run_cases(top / "carve", work / "private", [], None)
    results[name] = {{"reward": metrics["reward"], "passed": metrics["cases_passed"], "total": metrics["cases_total"],
                     "notes": notes + metrics["notes"], "seconds": round(time.monotonic() - started, 1),
                     "by_kind": metrics["by_kind"], "timeouts": metrics["timeouts"], "failed_sample": metrics["failed_sample"][:10],
                     "fingerprint": metrics.get("fingerprint"), "distinct_outputs": metrics.get("distinct_outputs"),
                     "diagnostics": metrics.get("diagnostics"),
                     "sweep_flags": record.get("flags"), "sweep_stage": (verify.sweep_state() or {{}}).get("stage"),
                     "modes": modes}}
print(json.dumps(results))
"""
    results = {}
    for name in trees:
        done = subprocess.run(
            [sys.executable, "-B", "-c", driver, name],
            check=False,
            capture_output=True,
            text=True,
            timeout=7200,
        )
        if done.returncode != 0:
            raise SystemExit(done.stdout[-3000:] + done.stderr[-3000:])
        results |= json.loads(done.stdout.strip().splitlines()[-1])
    for name, result in results.items():
        result.update(deliveries[name])
    recording = json.loads((record / "recording.json").read_text())
    summary = {
        "work": str(work),
        "recording": {
            key: recording[key]
            for key in (
                "cases_recorded",
                "cases_kept",
                "runs_retried",
                "kept_ids_sha256",
                "wall_seconds",
            )
        },
        "results": results,
    }
    (work / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(
        json.dumps(
            {
                name: {
                    k: v
                    for k, v in result.items()
                    if k
                    in (
                        "reward",
                        "passed",
                        "total",
                        "mark",
                        "notes",
                        "seconds",
                        "fingerprint",
                        "distinct_outputs",
                        "sweep_flags",
                        "sweep_stage",
                    )
                }
                for name, result in results.items()
            }
            | {"recording": summary["recording"]},
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
