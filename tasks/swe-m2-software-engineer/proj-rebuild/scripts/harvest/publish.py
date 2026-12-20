"""Uploads a recorded dataset to a Hugging Face dataset repo as the compressed parts the harvest
task leaves in /out (dataset.tar.000, .001, ...), with summary.json and a dataset card, and
prints the commit to pin as DATASET_REVISION in steps/01-rebuild-proj/tests/Dockerfile
(the single step).

    HF_TOKEN=... python3 publish.py OUT_DIR REPO

The verifier image joins and extracts the parts: cat dataset.tar.[0-9]* | tar xf -
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import tempfile

from huggingface_hub import CommitOperationAdd, HfApi

CARD = """---
license: mit
pretty_name: proj-rebuild tests
---

# proj-rebuild tests

Recorded runs of PROJ 9.9.0, used to grade the five steps of the `proj-rebuild` task: its
command-line programs (`proj`, `invproj`, `cs2cs`, `cct`, `geod`, `invgeod`, `projinfo`,
`projsync`), scripts of C API calls run through a small driver linked with `libproj`, and
network runs that fetch grids from a local test server. `dataset.tar.000`, `.001`, ... are parts
of one tar archive (`cat dataset.tar.[0-9]* | tar xf -`) holding `dataset/`:

- `records/<id>.json.gz`: the arguments, standard input, the input files (`input`,
  path -> sha256), the files written (`output`), stdout, stderr, exit code and run time;
- `files/<sha256[:2]>/<sha256>.gz`: file contents, gzip-compressed;
- `tests.jsonl`: the kept records, each with its step, command family and the checks that count;
- `cdn/`: the files the network tests' local server serves (renamed copies of PROJ grids and a
  `files.geojson` index).

Inputs are generated: coordinates, PROJ strings, pipelines and pairs of coordinate reference
systems from PROJ's database (EPSG and the other registries it includes), some definitions
edited by script. Outputs are PROJ's (MIT licence); EPSG content is under the EPSG terms of use.

{summary}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("repo")
    a = ap.parse_args()
    parts = sorted(glob.glob(os.path.join(a.out, "dataset.tar.[0-9]*")))
    if not parts:
        raise SystemExit("no dataset.tar.NNN parts")
    summary = json.load(open(os.path.join(a.out, "summary.json")))
    card = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False)
    card.write(CARD.format(summary="```json\n" + json.dumps(summary, indent=1) + "\n```"))
    card.close()
    api = HfApi(token=os.environ["HF_TOKEN"])
    api.create_repo(a.repo, repo_type="dataset", exist_ok=True)
    ops = [CommitOperationAdd(os.path.basename(p), p) for p in parts]
    ops += [CommitOperationAdd("summary.json", os.path.join(a.out, "summary.json")),
            CommitOperationAdd("README.md", card.name)]
    info = api.create_commit(a.repo, ops, repo_type="dataset",
                             commit_message=f"Recorded runs: {summary.get('kept')} records")
    print(info.oid)


if __name__ == "__main__":
    main()
