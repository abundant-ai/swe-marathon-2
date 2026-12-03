"""Run the example projects against a program and list the ones that differ.

usage: python3 run_examples.py check <program> <examples.json> <outputs.json> [-v] [-k ID]

Each example project is written to a new folder and checked with
`<program> full-check --json <folder>`, run with the same small environment CI gives it (a new
empty home and temporary folder, PATH, a UTF-8 locale and the toolchains' settings). An example
matches when the program ends within 10 seconds, prints at most 16 MB that form one JSON
document in Flow's format with the same `passed` value, ends with the same exit status, and
reports the same errors (level "error"): the same error codes at the same primary locations
(file, start line and column, end line and column). Message text, other locations, the order
of the errors and warnings are not compared. What is compared is flowcheck/signature.py, the
same rules CI uses.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flowcheck.signature import MAX_OUTPUT_BYTES, describe, signature

LIMIT_SEC = 10.0
RUN_PATH = "/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin"


def run_env(home):
    return {
        "PATH": RUN_PATH,
        "HOME": home,
        "TMPDIR": home,
        "USER": os.environ.get("USER", "dev"),
        "LOGNAME": os.environ.get("USER", "dev"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "RUSTUP_HOME": "/usr/local/rustup",
        "CARGO_HOME": os.path.join(home, ".cargo"),
        "CARGO_NET_OFFLINE": "true",
        "GOPROXY": "off",
    }


def run(program, files):
    top = tempfile.mkdtemp(prefix="ex-")
    root = os.path.join(top, "project")
    home = os.path.join(top, "home")
    os.makedirs(root)
    os.makedirs(home)
    for rel, text in sorted(files.items()):
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as h:
            h.write(text)
    got = {"stdout": b"", "status": None, "stderr": "", "stopped": None}
    out_path, err_path = os.path.join(top, "stdout"), os.path.join(top, "stderr")
    t0 = time.monotonic()
    try:
        with open(out_path, "w+b") as out, open(err_path, "w+b") as err:
            proc = subprocess.Popen(
                [program, "full-check", "--json", root],
                cwd=home,
                env=run_env(home),
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                start_new_session=True,
            )
            try:
                got["status"] = proc.wait(timeout=LIMIT_SEC)
            except subprocess.TimeoutExpired:
                got["stopped"] = f"over {LIMIT_SEC:g} s"
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
                proc.wait()
            elapsed = time.monotonic() - t0
            if got["stopped"] is None and elapsed > LIMIT_SEC:
                got["stopped"] = f"over {LIMIT_SEC:g} s"
            out.seek(0)
            got["stdout"] = out.read(MAX_OUTPUT_BYTES + 1)
            if got["stopped"] is None and len(got["stdout"]) > MAX_OUTPUT_BYTES:
                got["stopped"] = "output over the limit (16 MB)"
            err.seek(0)
            got["stderr"] = err.read(1 << 16).decode("utf-8", "replace")
    except OSError as e:
        got["stopped"] = f"cannot run: {e}"
    got["seconds"] = round(time.monotonic() - t0, 2)
    shutil.rmtree(top, ignore_errors=True)
    return got


def main():
    if len(sys.argv) < 5 or sys.argv[1] != "check":
        sys.exit(__doc__)
    program = os.path.abspath(sys.argv[2])
    with open(sys.argv[3], encoding="utf-8") as h:
        examples = json.load(h)
    with open(sys.argv[4], encoding="utf-8") as h:
        outputs = json.load(h)
    verbose = "-v" in sys.argv
    only = sys.argv[sys.argv.index("-k") + 1] if "-k" in sys.argv else None
    same = total = 0
    for ex in examples:
        if only and only not in ex["id"]:
            continue
        total += 1
        want_raw = outputs[ex["id"]]
        want = signature(want_raw["stdout"], want_raw["exit"])
        got = run(program, ex["files"])
        have = (
            signature(got["stdout"], got["status"]) if got["stopped"] is None else None
        )
        if have is not None and have == want:
            same += 1
            continue
        print("DIFFERS {}".format(ex["id"]))
        if verbose:
            if got["stopped"]:
                print("  stopped: " + got["stopped"])
            elif have is None:
                print(
                    "  output is not full-check JSON (exit status {})".format(
                        got["status"]
                    )
                )
            else:
                if have["passed"] != want["passed"]:
                    print(
                        "  passed: {}, expected {}".format(
                            have["passed"], want["passed"]
                        )
                    )
                if have["exit"] != want["exit"]:
                    print(
                        "  exit status {}, expected {}".format(
                            have["exit"], want["exit"]
                        )
                    )
                missing = [e for e in want["errors"] if e not in have["errors"]]
                extra = [e for e in have["errors"] if e not in want["errors"]]
                for e in missing:
                    print("  missing: " + describe(e))
                for e in extra:
                    print("  extra:   " + describe(e))
            if got["stderr"].strip():
                print("  standard error (first lines):")
                for line in got["stderr"].splitlines()[:4]:
                    print("    " + line)
    print(f"{same} of {total} examples match")
    sys.exit(0 if same == total else 1)


if __name__ == "__main__":
    main()
