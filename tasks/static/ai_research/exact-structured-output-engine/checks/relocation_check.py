"""The reference engine built and served from another path, as the build machine does: the tree is copied
to a temporary folder (no `/app` path inside), built there with `bash ./build.sh` (which must make
bin/ssm), and every visible trace is replayed against the copy with tools/check_traces, which runs the
scoring machine's sequence (vocab, compile, free, compile, reset, the steps, quit).

usage: python3 -I checks/relocation_check.py PUBLIC_VOCAB_DIR
"""

import os
import shutil
import subprocess
import sys
import tempfile

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    vocab_dir = sys.argv[1]
    root = tempfile.mkdtemp(prefix="ssm-relocated-")
    try:
        eng = os.path.join(root, "built", "engine")
        shutil.copytree(
            os.path.join(TASK, "solution", "engine"),
            eng,
            ignore=lambda _d, names: [n for n in names if n == "__pycache__"],
        )
        for leftover in ("bin",):
            if os.path.isdir(os.path.join(eng, leftover)):
                shutil.rmtree(os.path.join(eng, leftover))
        subprocess.run(["/bin/bash", "./build.sh"], cwd=eng, check=True)
        exe = os.path.join(eng, "bin", "ssm")
        if not os.path.isfile(exe) or os.path.islink(exe):
            raise SystemExit("the build made no regular bin/ssm")
        app = os.path.join(root, "app")
        os.makedirs(app)
        for sub in ("customers", "traces"):
            os.symlink(
                os.path.join(TASK, "environment", "app", sub), os.path.join(app, sub)
            )
        os.symlink(os.path.abspath(vocab_dir), os.path.join(app, "vocab"))
        r = subprocess.run(
            [
                sys.executable,
                "-I",
                os.path.join(TASK, "environment", "app", "tools", "check_traces"),
                "--engine",
                exe,
                "--app",
                app,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        lines = r.stdout.strip().splitlines()
        for line in lines:
            if "DIFFERS" in line:
                print(line)
        print(lines[-1] if lines else r.stderr[-500:])
        return r.returncode
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
