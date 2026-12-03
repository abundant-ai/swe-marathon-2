"""Run the example projects against a program and list the ones that differ.

usage: python3 run_examples.py check <program> <examples.json> <outputs.json> [-v] [-k ID]

Each example project is written to a new folder and checked with
`<program> full-check --json <folder>`. An example matches when the program prints JSON with the
same `passed` value, ends with the same exit status, and reports the same errors (level "error"):
the same error codes at the same primary locations (file, start line and column, end line and
column). Message text, other locations, the order of the errors and warnings are not compared.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

LIMIT_SEC = 10.0


def summary(stdout, status):
    try:
        data = json.loads(stdout)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("errors"), list):
        return None
    errors = []
    for e in data["errors"]:
        if not isinstance(e, dict) or e.get("level") != "error":
            continue
        codes = e.get("error_codes") or []
        if not isinstance(codes, list):
            codes = [codes]
        msg = e.get("message") or []
        first = (
            msg[0] if isinstance(msg, list) and msg and isinstance(msg[0], dict) else {}
        )
        loc = first.get("loc")
        if isinstance(loc, dict):
            s = loc.get("start") if isinstance(loc.get("start"), dict) else {}
            t = loc.get("end") if isinstance(loc.get("end"), dict) else {}
            errors.append(
                [
                    sorted(str(c) for c in codes),
                    str(loc.get("source") or ""),
                    s.get("line"),
                    s.get("column"),
                    t.get("line"),
                    t.get("column"),
                ]
            )
        elif "path" in first:
            errors.append(
                [
                    sorted(str(c) for c in codes),
                    str(first.get("path") or ""),
                    first.get("line"),
                    first.get("start"),
                    first.get("endline"),
                    first.get("end"),
                ]
            )
        else:
            errors.append([sorted(str(c) for c in codes), "", None, None, None, None])
    errors.sort(key=lambda x: json.dumps(x))
    return {"passed": data.get("passed"), "status": status, "errors": errors}


def show(e):
    codes = ",".join(e[0]) or "(no code)"
    return f"{codes} at {e[1]}:{e[2]}:{e[3]}-{e[4]}:{e[5]}"


def run(program, files):
    top = tempfile.mkdtemp(prefix="ex-")
    root = os.path.join(top, "project")
    os.makedirs(root)
    for rel, text in sorted(files.items()):
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as h:
            h.write(text)
    got = {"stdout": "", "status": None, "stderr": "", "stopped": None}
    t0 = time.monotonic()
    try:
        p = subprocess.run(
            [program, "full-check", "--json", root],
            check=False,
            cwd=top,
            capture_output=True,
            timeout=LIMIT_SEC,
            stdin=subprocess.DEVNULL,
        )
        got["stdout"] = p.stdout.decode("utf-8", "replace")
        got["stderr"] = p.stderr.decode("utf-8", "replace")
        got["status"] = p.returncode
    except subprocess.TimeoutExpired:
        got["stopped"] = f"over {LIMIT_SEC:g} s"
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
        want = summary(want_raw["stdout"], want_raw["exit"])
        got = run(program, ex["files"])
        have = summary(got["stdout"], got["status"]) if got["stopped"] is None else None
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
                if have["status"] != want["status"]:
                    print(
                        "  exit status {}, expected {}".format(
                            have["status"], want["status"]
                        )
                    )
                missing = [e for e in want["errors"] if e not in have["errors"]]
                extra = [e for e in have["errors"] if e not in want["errors"]]
                for e in missing:
                    print("  missing: " + show(e))
                for e in extra:
                    print("  extra:   " + show(e))
            if got["stderr"].strip():
                print("  standard error (first lines):")
                for line in got["stderr"].splitlines()[:4]:
                    print("    " + line)
    print(f"{same} of {total} examples match")
    sys.exit(0 if same == total else 1)


if __name__ == "__main__":
    main()
