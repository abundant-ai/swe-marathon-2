"""Uploads a recorded dataset to a Hugging Face dataset repo as the compressed parts the harvest
task leaves in /out (dataset.tar.000, .001, ...), with summary.json and a dataset card, and
prints the commit to pin as DATASET_REVISION in tests/Dockerfile.

    HF_TOKEN=... python3 publish.py OUT_DIR REPO [--as more]

With `--as more` the parts are uploaded as more.tar.NNN with summary-more.json, beside the first
harvest's: the cases of cases_more.py, recorded later. The verifier image extracts both and joins
them (tests/Dockerfile).
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import tempfile
from pathlib import Path

from huggingface_hub import CommitOperationAdd, HfApi

CARD = """---
license: gpl-3.0
pretty_name: kicad-rebuild tests
---

# kicad-rebuild tests

Recorded runs of KiCad 10.0.8's `kicad-cli` (`sch`, `sym`, `pcb`, `fp` and `jobset run`), used to grade the
`kicad-rebuild` task. `dataset.tar.000`, `.001`, ... are parts of one tar archive
(`cat dataset.tar.[0-9]* | tar xf -`) holding `dataset/`, and `more.tar.000`, ... another with the
3D exports, renders, imports, `python-bom` and legacy-format runs recorded later (record ids
`n...`); the two join into one dataset:

- `records/<id>.json`: the project folder before the run (`input`, path -> sha256), the
  arguments, the files written (`output`), stdout, stderr, exit code and run time;
- `files/<sha256[:2]>/<sha256>.gz`: file contents, gzip-compressed. Plots (SVG, PDF,
  PostScript, including those inside zips; not 3D PDF) are kept as their pages rendered at 100
  dpi in colour (PNG, listed under `rendered`);
- `tests.jsonl`: the kept records, each with its command family and the checks that count.

Inputs come from KiCad's demo and template projects, its QA boards and schematics, its importer
and legacy-format test data, and its symbol and footprint libraries (GPL-3.0 and CC-BY-SA 4.0 with KiCad's library exception),
some with one file edited by script.

{summary}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("repo")
    ap.add_argument("--as", dest="name", default="dataset", choices=("dataset", "more"))
    a = ap.parse_args()
    parts = sorted(glob.glob(os.path.join(a.out, "dataset.tar.[0-9]*")))
    if not parts:
        raise SystemExit("no dataset.tar.NNN parts")
    summary = json.loads(Path(a.out, "summary.json").read_text())
    api = HfApi(token=os.environ["HF_TOKEN"])
    if a.name == "more":  # the card keeps the first harvest's summary and adds this one
        first = json.loads(
            Path(
                api.hf_hub_download(a.repo, "summary.json", repo_type="dataset")
            ).read_text()
        )
        summary = {"dataset": first, "more": summary}
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as card:
        card.write(
            CARD.format(summary="```json\n" + json.dumps(summary, indent=1) + "\n```")
        )
    api.create_repo(a.repo, repo_type="dataset", exist_ok=True)
    ops = [
        CommitOperationAdd(os.path.basename(p).replace("dataset", a.name, 1), p)
        for p in parts
    ]
    ops += [
        CommitOperationAdd(
            "summary.json" if a.name == "dataset" else "summary-more.json",
            os.path.join(a.out, "summary.json"),
        ),
        CommitOperationAdd("README.md", card.name),
    ]
    info = api.create_commit(
        a.repo,
        ops,
        repo_type="dataset",
        commit_message=f"Recorded runs ({a.name}): {json.loads(Path(a.out, 'summary.json').read_text()).get('kept')} records",
    )
    print(info.oid)


if __name__ == "__main__":
    main()
