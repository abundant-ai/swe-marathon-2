"""Build the flat, self-contained Harbor bundle of this task and print its content hash.

usage: package_task.py [--output DIR]
       package_task.py --record-inputs BASIS   (after staging and recording: write INPUTS_RECORD and stop)

The bundle holds what the platform needs and nothing else: task.toml, instruction.md, environment/ (the agent image
inputs, including the key the collect hook signs its mark with), tests/ (the verifier image inputs, including the
staged private cases, fonts, the meson wheel and the same key) and solution/ (the reference patch). The README,
notes, development scripts and the private store stay out. Packaging first makes the key if there is none
(scripts/pipeline/fsmaint_key.py) and stages it for the verifier. It stops when a staged input is missing, when the
two copies of the key differ, when environment/docs/notes.md no longer matches the instruction, when an
agent-visible file names a private case, or when tests/inputs or tests/private/expected.json is not what the expected
outputs were recorded with (INPUTS_RECORD, written by --record-inputs right after a recording; fix round 3, R3-S24:
the recording belongs to those bytes).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
# The sha256 of every staged font and of expected.json at the last recording, in the private store (its own git).
INPUTS_RECORD = TASK / "private" / "inputs-sha256.json"
SHIPPED = ("task.toml", "instruction.md", "environment", "tests", "solution")
EXCLUDED_NAMES = {".gitignore", ".DS_Store", "__pycache__"}
REQUIRED = (
    "tests/private/cases.jsonl",
    "tests/private/expected.json",
    "tests/private/fsmaint.key",
    "tests/driver/hbdrv.c",
    "environment/data/fsmaint.key",
    "environment/fsmaint-reserve",
    "environment/fsmaint-netcheck",
    "environment/fsmaint-sweep",
    "solution/private/deleted.txt",
)


def stage_key() -> None:
    """Make the collect hook's key when there is none and put it where the verifier image gets it."""
    path = TASK / "scripts" / "pipeline" / "fsmaint_key.py"
    spec = importlib.util.spec_from_file_location("fsmaint_key", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.stage_key()


def collect() -> dict[str, bytes]:
    content: dict[str, bytes] = {}
    for top in SHIPPED:
        path = TASK / top
        files = (
            [path]
            if path.is_file()
            else sorted(p for p in path.rglob("*") if p.is_file())
        )
        for f in files:
            rel = f.relative_to(TASK)
            if any(part in EXCLUDED_NAMES for part in rel.parts):
                continue
            content[rel.as_posix()] = f.read_bytes()
    for name in REQUIRED:
        if name not in content:
            raise SystemExit(f"missing {name}: stage the private material first")
    if not any(n.startswith("tests/wheels/meson-") for n in content):
        raise SystemExit("missing the meson wheel in tests/wheels/")
    if not any(n.startswith("solution/private/tree/src/") for n in content):
        raise SystemExit("missing the reference sources in solution/private/tree/")
    if content["environment/data/fsmaint.key"] != content["tests/private/fsmaint.key"]:
        raise SystemExit(
            "the two copies of the collect hook's key differ: run fsmaint_key.py"
        )
    stray = [n for n in content if n.endswith((".patch", ".diff"))]
    if stray:
        raise SystemExit(f"patch files in the bundle: {stray[:3]}")
    return content


def check_notes(content: dict[str, bytes]) -> None:
    instruction = content["instruction.md"].decode()
    notes = content["environment/docs/notes.md"].decode()
    start = instruction.index("## The notes, 14.3.1 to 15.2.0")
    section = instruction[start:].split("\n", 1)[1]
    following = section.find("\n## ")
    body = (section if following < 0 else section[:following]).strip("\n")
    if body not in notes:
        raise SystemExit(
            "environment/docs/notes.md does not match the instruction's notes"
        )


def check_leaks(content: dict[str, bytes]) -> None:
    cases = [
        json.loads(line)
        for line in content["tests/private/cases.jsonl"].decode().splitlines()
        if line
    ]
    ids = {c["id"] for c in cases}
    fonts = {Path(c["font"]).name for c in cases if c["font"].startswith("synth/")}
    visible = {
        n: d
        for n, d in content.items()
        if n.startswith("environment/") or n == "instruction.md"
    }
    for name, data in visible.items():
        text = data.decode(errors="replace")
        hits = [i for i in ids if i in text] + [f for f in fonts if f in text]
        if hits:
            raise SystemExit(f"{name} names private material: {hits[:3]}")


def inputs_digest(content: dict[str, bytes]) -> dict:
    """The sha256 of each file under tests/inputs, of expected.json, and of the whole of them."""
    files = {
        n.removeprefix("tests/"): hashlib.sha256(d).hexdigest()
        for n, d in sorted(content.items())
        if n.startswith("tests/inputs/") or n == "tests/private/expected.json"
    }
    whole = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {"sha256": whole, "files": files}


def record_inputs(content: dict[str, bytes], basis: str) -> None:
    now = inputs_digest(content)
    INPUTS_RECORD.write_text(
        json.dumps({"basis": basis, **now}, indent=1, sort_keys=True) + "\n"
    )
    print(
        json.dumps(
            {
                "recorded": str(INPUTS_RECORD),
                "sha256": now["sha256"],
                "files": len(now["files"]),
            }
        )
    )


def check_inputs(content: dict[str, bytes]) -> None:
    """Refuse a bundle whose fonts or expected outputs are not the recorded ones."""
    if not INPUTS_RECORD.exists():
        raise SystemExit(
            f"no {INPUTS_RECORD.name}: record the staged inputs (package_task.py --record-inputs BASIS) right after"
            " the expected outputs are recorded"
        )
    record = json.loads(INPUTS_RECORD.read_text())
    now = inputs_digest(content)
    if now["sha256"] != record["sha256"]:
        names = sorted(set(now["files"]) | set(record["files"]))
        differ = [n for n in names if now["files"].get(n) != record["files"].get(n)]
        raise SystemExit(
            f"tests/inputs or expected.json differ from what was recorded ({record.get('basis')}): {len(differ)}"
            f" files, first {differ[:4]}; re-record the expected outputs with these inputs, or restage them"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=TASK / "experiment" / "dist")
    parser.add_argument(
        "--record-inputs",
        metavar="BASIS",
        help="record the staged inputs' sha256 (BASIS: which recording they belong to) and stop",
    )
    args = parser.parse_args()
    stage_key()
    content = collect()
    if args.record_inputs:
        record_inputs(content, args.record_inputs)
        return
    check_notes(content)
    check_leaks(content)
    check_inputs(content)
    slug = re.search(
        r'^name = "abundant/([^"]+)"', content["task.toml"].decode(), flags=re.MULTILINE
    ).group(1)
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    staging = args.output.resolve() / "flat" / digest[:12] / slug
    if staging.exists():
        shutil.rmtree(staging)
    for name, data in content.items():
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if name.endswith(".sh") or name.startswith("environment/fsmaint-"):
            target.chmod(0o755)
        elif name.endswith("fsmaint.key"):
            target.chmod(0o600)
    (staging.parent / "SHA256SUMS").write_text(
        "".join(f"{h}  {n}\n" for n, h in sorted(hashes.items()))
    )
    print(
        json.dumps(
            {
                "task_path": str(staging),
                "content_sha256": digest,
                "files": len(content),
                "bytes": sum(len(d) for d in content.values()),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
