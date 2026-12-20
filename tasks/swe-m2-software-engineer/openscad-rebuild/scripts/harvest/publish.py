"""Uploads a recorded dataset to a Hugging Face dataset repo as the compressed parts the harvest
task leaves in /out (dataset.tar.000, .001, ...), with summary.json and a dataset card, and
prints the commit to pin as DATASET_REVISION in tests/Dockerfile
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
license: gpl-2.0
pretty_name: openscad-rebuild tests
---

# openscad-rebuild tests

Recorded runs of OpenSCAD 2026.11-RC1, used to grade the `openscad-rebuild` task.
`dataset.tar.000`, `.001`, ... are parts of one tar archive (`cat dataset.tar.[0-9]* | tar xf -`)
holding `dataset/`:

- `rec/records.jsonl`: one record per case: the OpenSCAD calls (arguments with `{{DATA}}`,
  `{{EXAMPLES}}`, `{{GEN}}` and `{{OUT}}` placeholders, standard input, environment, files a call
  writes first), and per call the exit code, the hashes and stability of stdout, the console
  messages and every file written, and whether the call is graded;
- `rec/files/<case>/1/<call>/`: stdout, stderr, the files written (`outputs/`) and the inputs an
  earlier call wrote (`fixtures/`);
- `gui/<session>/`: the files a scripted GUI session wrote and the settings it left;
- `tree/`: the inputs: OpenSCAD's test data (`data/`) and examples (`examples/`), both from the
  OpenSCAD repository (GPL-2.0), and generated models and files (`gen/`).

Cases come from OpenSCAD's own test suite and from generated models, options and GUI sessions
added where OpenSCAD's code was not yet covered.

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
                             commit_message=f"Recorded runs: {summary.get('graded_steps')} graded steps")
    print(info.oid)


if __name__ == "__main__":
    main()
