"""Record what the Roc 0.1.0 release build prints for every example program.

usage: python3 record_examples.py ROC EXAMPLES_DIR OUT_JSON

Each example folder is copied to a new folder and checked with
`roc check --no-color --no-cache -j1 main.roc` from inside it, with a minimal environment and a
new home and temporary folder. The output file maps each example's name to its exit status,
standard error and standard output.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile


def record(roc, folder):
    top = tempfile.mkdtemp(prefix="ex-")
    try:
        work = os.path.join(top, "p")
        home = os.path.join(top, "h")
        shutil.copytree(folder, work)
        os.mkdir(home)
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": home,
            "TMPDIR": home,
            "XDG_CACHE_HOME": home,
            "LANG": "C.UTF-8",
            "TZ": "UTC",
        }
        p = subprocess.run(
            [roc, "check", "--no-color", "--no-cache", "-j1", "main.roc"],
            check=False,
            cwd=work,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=120,
        )
        return {
            "exit": p.returncode,
            "stderr": p.stderr.decode("utf-8", "replace"),
            "stdout": p.stdout.decode("utf-8", "replace"),
        }
    finally:
        shutil.rmtree(top, ignore_errors=True)


def main():
    roc, examples, out = sys.argv[1:4]
    outputs = {}
    for name in sorted(os.listdir(examples)):
        folder = os.path.join(examples, name)
        if os.path.isfile(os.path.join(folder, "main.roc")):
            outputs[name] = record(roc, folder)
    with open(out, "w", encoding="utf-8") as h:
        json.dump(outputs, h, indent=1, sort_keys=True, ensure_ascii=False)
    print(f"{len(outputs)} examples recorded")


if __name__ == "__main__":
    main()
