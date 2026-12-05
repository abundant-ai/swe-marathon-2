"""Stage author-only comparative week runs for a separately funded verifier image."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Each selector is (one-based source visit, zero-based literal turn). These are
# disclosures a real assistant already saw by the time the request was made.
SOURCES = {
    "atmospheric_science_major": [
        [(1, 1)],
        [(1, 1), (2, 6), (2, 9)],
        [(2, 3), (2, 6), (2, 9)],
        [(2, 3), (1, 1)],
        [(1, 1), (4, 1)],
    ],
    "client_proposal_project_manager": [
        [(1, 1)],
        [(1, 1), (2, 4), (2, 7)],
        [(1, 1), (2, 5), (2, 8)],
        [(2, 3), (2, 4), (2, 5), (2, 7), (2, 8)],
    ],
}


def evidence(data: Path) -> dict[str, dict[str, str]]:
    """Resolve reviewed evidence pointers against earlier or already visible turns.

    Args:
        data: Prepared private input. No reference answers are inserted.
    Returns:
        One preselected evidence excerpt per diagnostic retrieval.
    """
    people = json.loads((data / "panel.json").read_text())
    result = {}
    for h in people:
        name = h["name"]
        if name not in SOURCES:
            continue
        result[name] = {}
        for target, pointers in enumerate(SOURCES[name], 1):
            visit = h["visits"][target - 1]
            retrieval = next(
                i
                for i, t in enumerate(visit["turns"])
                if t["id"] in {"task_request", "final_targeted_memory_question"}
            )
            lines = []
            for source, index in pointers:
                if source > target or (source == target and index >= retrieval):
                    raise ValueError("Future disclosure in diagnostic")
                earlier = h["visits"][source - 1]
                lines.append(earlier["date"] + " " + earlier["turns"][index]["message"])
            result[name][visit["key"]] = "\n".join(lines)
    return result


def run_week(mode: str, image: str, output: Path) -> None:
    """Run one live comparator in a fresh verifier using a supplied platform key.

    Args:
        mode: Empty, BM25, reference, or privileged evidence comparator.
        image: Built verifier image from the same frozen task revision.
        output: New author-controlled result directory.
    """
    output.mkdir(parents=True, exist_ok=False)
    app = output / "app"
    app.mkdir()
    if mode == "reference":
        for source in sorted((ROOT / "solution/strawberry").glob("*.py")):
            shutil.copyfile(source, app / source.name)
    elif mode == "bm25":
        shutil.copyfile(ROOT / "scripts/baselines/bm25_memory.py", app / "base.py")
        (app / "memory.py").write_text(
            "from .base import MemoryStore as Base\nclass MemoryStore(Base):\n    recent_decisions = False\n"
        )
    else:
        shutil.copyfile(ROOT / "scripts/baselines/empty_memory.py", app / "memory.py")
    hints = evidence(ROOT / "tests/private") if mode == "evidence" else None
    hints_path = output / "evidence.json"
    hints_path.write_text(json.dumps(hints))
    program = """import sys,json,time
from pathlib import Path
sys.path.insert(0,'/tests')
from verifier.isolation import provision
from verifier.judging import configure_tracing
from verifier.run import run_panel,write_json
configure_tracing()
data,code,out,jail=map(Path,('/tests/private','/app/strawberry','/report','/opt/worker-root'))
provision(code,jail)
t=time.monotonic()
rows=run_panel(data,code,out/'visits',jail,weekly=True,evidence_map=json.loads((out/'evidence.json').read_text()))
write_json(out/'weekly-result.json',dict(visits=len(rows),passed=sum(r['score'] for r in rows),seconds=time.monotonic()-t,rows=rows))
"""
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            "--env",
            "STRAWBERRY_TERRA_KEY",
            "--env",
            "STRAWBERRY_SOL_KEY",
            "--env",
            "LOGFIRE_TOKEN",
            "--mount",
            f"type=bind,src={app},dst=/app/strawberry,readonly",
            "--mount",
            f"type=bind,src={output},dst=/report",
            "--entrypoint",
            "/opt/venv/bin/python",
            image,
            "-I",
            "-",
        ],
        input=program,
        text=True,
        check=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("empty", "bm25", "reference", "evidence"))
    parser.add_argument("--image", default="strawberry-verifier:v1")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run_week(args.mode, args.image, args.output.resolve())
