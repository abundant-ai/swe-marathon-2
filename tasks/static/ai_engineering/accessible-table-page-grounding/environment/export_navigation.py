"""Run a chosen navigation program once per complete publication and save its JSON response."""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path


def export(publications, output, program):
    output.mkdir(exist_ok=True)
    for doc in sorted(publications.iterdir()):
        if not (doc / "catalogue.json").is_file():
            continue
        with tempfile.NamedTemporaryFile(dir=output, delete=False) as dst:
            tmp = Path(dst.name)
            try:
                subprocess.run(
                    [*program, "--catalogue", str(doc / "catalogue.json")],
                    stdout=dst,
                    check=True,
                )
                dst.flush()
                os.replace(tmp, output / (doc.name + ".json"))
            finally:
                tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("publications", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("program", nargs=argparse.REMAINDER)
    a = p.parse_args()
    export(a.publications, a.output, a.program)
