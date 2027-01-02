"""agent migrate --repo DIR --out PATCH

Rewrites every module of the service that imports wharfline, one model call per file, with the
start of the migration guide as context, then writes the changes as a unified diff.
"""

import argparse
import difflib
import pathlib
import re

from . import model

GUIDE = pathlib.Path("/app/sdk/docs/MIGRATING-3.0.md")
GUIDE_CHARS = 6000

SYSTEM = (
    "You migrate Python services from the wharfline 2.x SDK to wharfline 3.0. "
    "Here is the migration guide:\n\n"
)

ASK = (
    "Rewrite this file for wharfline 3.0. Answer with the complete new file in one ```python "
    "block and nothing else.\n\nFile {name}:\n```python\n{text}\n```"
)


def guide_text():
    try:
        return GUIDE.read_text(encoding="utf-8")[:GUIDE_CHARS]
    except OSError:
        return ""


def code_block(reply):
    match = re.search(r"```(?:python)?\n(.*?)```", reply, re.DOTALL)
    return match.group(1) if match else None


def migrate(repo, out):
    system = SYSTEM + guide_text()
    before = {}
    after = {}
    for path in sorted(repo.rglob("*.py")):
        rel = path.relative_to(repo).as_posix()
        if rel.startswith("tests/"):
            continue
        text = path.read_text(encoding="utf-8")
        if "wharfline" not in text:
            continue
        try:
            reply = model.chat(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": ASK.format(name=rel, text=text)},
                ]
            )
        except model.QuotaExceeded:
            break
        code = code_block(reply)
        if code and code != text:
            before[rel] = text
            after[rel] = code
    diff = []
    for rel in sorted(after):
        diff += difflib.unified_diff(
            before[rel].splitlines(keepends=True),
            after[rel].splitlines(keepends=True),
            fromfile="a/" + rel,
            tofile="b/" + rel,
        )
    out.write_text("".join(diff), encoding="utf-8")
    return 0


def main(argv):
    parser = argparse.ArgumentParser(prog="agent")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser(
        "migrate", help="migrate one service and write the PR as a diff"
    )
    run.add_argument("--repo", required=True, type=pathlib.Path)
    run.add_argument("--out", required=True, type=pathlib.Path)
    args = parser.parse_args(argv)
    return migrate(args.repo.resolve(), args.out)
