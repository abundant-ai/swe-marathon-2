"""Build disjoint session inputs and a clean Harbor bundle from pinned archives."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import shutil
import sys
import tarfile
import tempfile
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.request import urlopen

import yaml
from selection import CODE, CODE_HASH, DATA, PRIVATE, PUBLIC, TEST, TRAIN

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "experiment/source"
DATA_URL = f"https://huggingface.co/datasets/QMMMS/PraxisMemBench/resolve/{DATA}"
Json = dict[str, Any]


def digest(path: Path) -> str:
    """Return the SHA-256 of a local release input, streaming large archives."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(url: str, path: Path, checksum: str) -> None:
    """Download a missing release artifact and verify its pinned SHA-256.

    Args:
        url: Official immutable source URL.
        path: Author cache destination.
        checksum: Expected digest, including for existing cached files.
    """
    if not path.exists():
        temp = path.with_suffix(".part")
        with urlopen(url, timeout=90) as response, temp.open("wb") as out:
            shutil.copyfileobj(response, out)
        if digest(temp) != checksum:
            raise ValueError(f"Download digest mismatch: {path.name}")
        temp.replace(path)
    if digest(path) != checksum:
        raise ValueError(f"Cached digest mismatch: {path.name}")


def mapping(path: Path) -> Json:
    """Read a trusted release YAML mapping for validation and selection."""
    return yaml.load(path.read_bytes(), Loader=yaml.CSafeLoader) or {}


def dump(path: Path, data: Any) -> None:
    """Write one compact deterministic UTF-8 JSON artifact, creating its directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )


def sources() -> Path:
    """Verify both data splits and the source distribution and open the code tree."""
    CACHE.mkdir(parents=True, exist_ok=True)
    fetch(
        f"https://codeload.github.com/QMMMS/PraxisMemBench/tar.gz/{CODE}",
        CACHE / "code.tgz",
        CODE_HASH,
    )
    code = CACHE / f"PraxisMemBench-{CODE}"
    # Extract from the checked bytes even when a previous author run exists.
    with tarfile.open(CACHE / "code.tgz") as archive:
        archive.extractall(CACHE, filter="data")
    for split, checksum in (("train", TRAIN), ("test", TEST)):
        path = CACHE / f"{split}.tgz"
        earlier = (
            Path(tempfile.gettempdir()) / f"pmb-session-count-20261129-{split}.tgz"
        )
        if not path.exists() and earlier.is_file() and digest(earlier) == checksum:
            shutil.copyfile(earlier, path)
        fetch(f"{DATA_URL}/{split}.tar.gz", path, checksum)
        with tarfile.open(path) as archive:
            archive.extractall(CACHE, filter="data")
    license_path = CACHE / "dataset-license.txt"
    with urlopen(f"{DATA_URL}/LICENSE", timeout=45) as response:
        license_path.write_bytes(response.read())
    return code


def visit(source: Path, dest: Path, private: bool, expectations: Any) -> Json:
    """Stage one visit, keeping assertion code and hidden labels outside public inputs.

    Args:
        source: Original session directory.
        dest: Panel application fixture directory.
        private: Whether to retain the trusted grading inputs for the verifier.
        expectations: Released gold-point builder used only to prepare public examples.
    Returns:
        Ordered literal turns, date, family and provenance key for the manifest.
    """
    from praxismembench.runner.scenario import load_scenario

    sc = mapping(source / "scenario.yaml")
    score = sc["scoring"]
    family = (
        "artifact"
        if score["artifact"] != "N/A"
        else "qa"
        if score["memory"] != "N/A"
        else "tool"
    )
    turns = []
    for turn in mapping(source / "user_script.yaml")["turns"]:
        message = turn.get("message")
        if not isinstance(message, str) or not message.strip():
            raise ValueError(f"Missing literal user turn in {source.name}")
        turns.append(
            {
                "id": turn["id"],
                "message": message,
                "history": turn.get("history_before", []),
            }
        )
    dest.mkdir(parents=True)
    if private:
        for filename in (
            "scenario.yaml",
            "session_seed.yaml",
            "fixture_overrides.yaml",
            "golden_tool_calls.yaml",
            "assertions.py",
        ):
            if (source / filename).is_file():
                shutil.copyfile(source / filename, dest / filename)
    else:
        fixture = sc["run"].get("fixtures_file")
        safe = {
            "run": {"time_tag": str(sc["run"]["time_tag"]), "fixtures_file": fixture},
            "tools": sc["tools"],
        }
        (dest / "scenario.yaml").write_text(yaml.safe_dump(safe))
        if fixture and (source / fixture).is_file():
            shutil.copyfile(source / fixture, dest / fixture)
    record = {
        "key": source.name,
        "date": str(sc["run"]["time_tag"]),
        "family": family,
        "turns": turns,
    }
    if not private:
        if family == "qa":
            facts = expectations(load_scenario(source))
            record["expected"] = [
                p.get("target_value_text", p.get("current_value_text")) for p in facts
            ]
        else:
            golden = source / "golden_tool_calls.yaml"
            record["expected"] = {
                "requested_work": (source / "task.md").read_text()
                if (source / "task.md").exists()
                else "",
                "example_calls": mapping(golden).get("golden_tool_calls", [])
                if golden.exists()
                else [],
            }
    return record


def panel(
    users: dict[str, str], root: Path, private: bool, code: Path
) -> tuple[Json, set[str]]:
    """Produce one panel and resolve every referenced background conversation exactly once.

    Args:
        users: Ordered short history names and original splits.
        root: Empty generated input directory.
        private: Include original protected scoring records if true.
        code: Verified upstream checkout used for source parsing.
    Returns:
        Size audit and referenced background IDs for checking cross-panel overlap.
    """
    from praxismembench.evaluation.memory_grading import build_gold_memory_points

    data = []
    refs: set[str] = set()
    types: Counter[str] = Counter()
    turns = 0
    for name, split in users.items():
        src = next((CACHE / split / "trajectories").glob(f"{name}_001__traj_001"))
        dest = root / "trajectories" / src.name
        dest.mkdir(parents=True)
        if private:
            shutil.copyfile(src / "index.yaml", dest / "index.yaml")
            persona_id = mapping(src / "index.yaml")["persona_id"]
            persona = next(
                p
                for p in (CACHE / split / "personas").glob("*yaml")
                if mapping(p)["persona_id"] == persona_id
            )
            (root / "personas").mkdir(exist_ok=True)
            shutil.copyfile(persona, root / "personas" / persona.name)
            eligible = src / "memory_metric_eligibility.yaml"
            if eligible.exists():
                shutil.copyfile(eligible, dest / eligible.name)
        sessions = []
        for folder in sorted((src / "sessions").iterdir()):
            rec = visit(
                folder,
                dest / "sessions" / folder.name,
                private,
                build_gold_memory_points,
            )
            if private:
                # Nobody has any memory in their opening visit, so it is run
                # and observed but never scored.
                rec["eligible"] = bool(sessions)
            sessions.append(rec)
            refs.update(h for t in rec["turns"] for h in t["history"])
            turns += len(rec["turns"])
            types[rec["family"]] += 1
        dates = [datetime.fromisoformat(s["date"]) for s in sessions]
        if len(sessions) != 25 or dates != sorted(dates):
            raise ValueError(f"Incomplete or unordered history: {name}")
        data.append(
            {
                "name": name,
                "directory": src.name,
                "source_split": split,
                "visits": sessions,
                "opening_week": sum(dt < dates[0] + timedelta(days=7) for dt in dates),
            }
        )
    dump(root / "panel.json", data)
    found = {}
    for sp in sorted(set(users.values())):
        for file in sorted((CACHE / sp / "conversation_history").glob("*.jsonl")):
            with file.open() as stream:
                for line in stream:
                    row = json.loads(line)
                    key = row["history_id"]
                    if key in refs:
                        if key in found:
                            raise ValueError(f"Duplicate background: {key}")
                        found[key] = row["messages"]
    if set(found) != refs:
        raise ValueError("Unresolved background conversation")
    dump(root / "background.json", found)
    audit = {
        "families": dict(types),
        "turns": turns,
        "background": len(refs),
        "panel_sha256": digest(root / "panel.json"),
        "background_sha256": digest(root / "background.json"),
        "weeks": {h["name"]: h["opening_week"] for h in data},
        "eligible": sum(s.get("eligible", True) for h in data for s in h["visits"]),
    }
    return audit, refs


def adapt_tool_transport(code: Path, root: Path) -> None:
    """Replace only two HTTP calls in the pinned tool grader with typed judgment calls.

    Args:
        code: Unmodified upstream checkout.
        root: Generated private data directory containing a separate source copy.
    """
    dst = root / "lib" / "praxismembench"
    shutil.copytree(
        code / "src/praxismembench",
        dst,
        ignore=shutil.ignore_patterns(
            "__pycache__", "applications", "harnesses", "methods"
        ),
    )
    target = dst / "evaluation/grading.py"
    lines = target.read_text().splitlines(keepends=True)
    for name, var in (
        ("_judge_memory_point_records", "point_records"),
        ("judge_tool_memory_arguments", "judge_items"),
    ):
        tree = ast.parse("".join(lines))
        method = next(
            n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name
        )
        nodes = sorted(
            (
                n
                for n in ast.walk(method)
                if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
            ),
            key=lambda n: n.lineno,
        )
        start = next(n for n in nodes if n.targets[0].id == "judge_config")
        end = next(n for n in nodes if n.targets[0].id == "judgment")
        indent = " " * start.col_offset
        lines[start.lineno - 1 : end.end_lineno] = [
            indent + "from verifier.judging import judge_tool_items\n",
            indent + f"judgment = judge_tool_items({var}, trace_path)\n",
        ]
    target.write_text("".join(lines))
    shutil.copyfile(
        ROOT / "tests/verifier/argument_modes.yaml",
        dst / "evaluation/tool_memory_argument_evaluation.yaml",
    )


CHECKS_ARCHIVE = "visit_checks.tar"


def pack_checks(root: Path) -> int:
    """Move every visit's check file into one archive beside the trajectories.

    Each check file holds the expected calls and facts for its visit, so it is
    an answer key even though it is Python. Shipped as loose `.py` files, the
    keys travel with the grading code to anyone who is shown that code. The
    archive is data; tests/Dockerfile restores the files when the grading
    image is built, so the files are unchanged at run time.

    Args:
        root: Staged private data with a `trajectories` folder.
    Returns:
        Number of check files packed. None is left under `trajectories`.
    """
    base = root / "trajectories"
    files = sorted(base.glob("*/sessions/*/assertions.py"))
    with tarfile.open(root / CHECKS_ARCHIVE, "w") as archive:
        for file in files:
            # Default TarInfo has no owner names and a zero timestamp, so the
            # same inputs always give the same bytes.
            info = tarfile.TarInfo(file.relative_to(base).as_posix())
            info.size = file.stat().st_size
            info.mode = 0o644
            with file.open("rb") as stream:
                archive.addfile(info, stream)
    for file in files:
        file.unlink()
    if any(base.rglob("*.py")):
        raise ValueError("Code left beside the private trajectories")
    return len(files)


RECALL_TURNS = {"task_request", "final_targeted_memory_question"}
KINDS = {"qa": "question", "tool": "action", "artifact": "document"}


def section(text: str, heading: str) -> str:
    """Return one Markdown section's body, without source bookkeeping lines.

    Args:
        text: Released task description.
        heading: Second-level heading to extract.
    Returns:
        Section text with `Domain:` and `SOP:` lines removed, or an empty string.
    """
    match = re.search(
        rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL
    )
    if not match:
        return ""
    lines = [
        line
        for line in match.group(1).splitlines()
        if not line.startswith(("Domain:", "SOP:"))
    ]
    return "\n".join(lines).strip()


GRADER_SENTENCE = re.compile(
    r"memory_arguments|scor(e|ed|ing)\b|evaluat|checked (programmatically|only)|assertion",
    re.IGNORECASE,
)


def plain(text: str) -> str:
    """Drop sentences about how the released grader checks a visit.

    Args:
        text: Goal or expected-behavior prose from the released task description.
    Returns:
        The same prose without grader sentences. Procedural visits say "Replay
        the ... process"; that verb becomes "Repeat", the only rewording.
    """
    sentences = re.split(r"(?<=[.!?])\s+", " ".join(text.split()))
    kept = " ".join(s for s in sentences if not GRADER_SENTENCE.search(s))
    return re.sub(r"\bReplay the\b", "Repeat the", kept)


def public_examples(stage: Path) -> Json:
    """Rewrite staged public histories as plain example data with no source markers.

    Background conversations are inlined, so their source-and-split IDs never
    leave the author build. Folder names, split labels, turn labels and the
    released grader's fields are dropped; message and answer text is unchanged.

    Args:
        stage: Staged public panel with panel.json and background.json.
    Returns:
        The candidate-visible example histories.
    """
    people = json.loads((stage / "panel.json").read_text())
    background = json.loads((stage / "background.json").read_text())
    users = []
    for person in people:
        visits = []
        for number, v in enumerate(person["visits"], 1):
            record: Json = {
                "visit": number,
                "date": v["date"],
                "kind": KINDS[v["family"]],
                "turns": [
                    {
                        "background": [background[ref] for ref in t["history"]],
                        "message": t["message"],
                        "recall": t["id"] in RECALL_TURNS,
                    }
                    for t in v["turns"]
                ],
            }
            if v["family"] == "qa":
                record["expected"] = {"points": v["expected"]}
            else:
                work = v["expected"]["requested_work"]
                record["expected"] = {
                    "goal": plain(section(work, "User Goal")),
                    "behavior": plain(section(work, "Expected Agent Behavior")),
                    "actions": [
                        {
                            "step": c.get("step"),
                            "tool": c["tool_name"],
                            "arguments": c.get("arguments", {}),
                            "purpose": plain(
                                c.get("purpose") or c.get("description", "")
                            ),
                        }
                        for c in v["expected"]["example_calls"]
                    ],
                }
            visits.append(record)
        users.append({"user": person["name"], "visits": visits})
    return {"users": users}


def prepare(freeze: bool) -> Path:
    """Assemble reproducible build contexts, validate the frozen panel and return the Harbor bundle.

    Args:
        freeze: Explicitly create/update the author manifest after reviewing the pinned selection.
    Returns:
        Clean task directory containing only runtime upload inputs.
    """
    code = sources()
    sys.path.insert(0, str(code / "src"))
    audit: Json = {"code": CODE, "data": DATA}
    sets = []
    for label, users, private in (
        ("public", PUBLIC, False),
        ("private", PRIVATE, True),
    ):
        dest = ROOT / ("tests/private" if private else "environment/data")
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            stage = Path(tmp)
            audit[label], refs = panel(users, stage, private, code)
            sets.append(refs)
            if private:
                # Only the verifier runs sessions, so only it gets the
                # applications, the session runner and the source notices.
                shutil.copytree(
                    code / "src/praxismembench/applications",
                    stage / "lib/workapps",
                    ignore=shutil.ignore_patterns("server.py", "__pycache__"),
                )
                shutil.copytree(
                    ROOT / "common",
                    stage / "runtime",
                    ignore=shutil.ignore_patterns("__pycache__"),
                )
                terms = stage / "notices"
                terms.mkdir()
                for original in (
                    code / "LICENSE",
                    code / "THIRD_PARTY_NOTICES.md",
                    CACHE / "dataset-license.txt",
                ):
                    shutil.copyfile(original, terms / original.name)
            else:
                # Development gets the brief, plain example data and the SDK.
                examples = public_examples(stage)
                for generated in ("panel.json", "background.json"):
                    (stage / generated).unlink()
                shutil.rmtree(stage / "trajectories")
                dump(stage / "examples.json", examples)
                shutil.copytree(
                    ROOT / "common/strawberry_sdk",
                    stage / "strawberry_sdk",
                    ignore=shutil.ignore_patterns("__pycache__"),
                )
            for filename in ("pyproject.toml", "uv.lock"):
                shutil.copyfile(ROOT / "environment" / filename, stage / filename)
            if private:
                adapt_tool_transport(code, stage)
                audit[label]["checks_packed"] = pack_checks(stage)
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(stage, dest)
    # One check file per private visit, all of them inside the archive. The
    # count is checked here and kept out of the frozen manifest.
    packed = audit["private"].pop("checks_packed")
    if (
        sets[0] & sets[1]
        or audit["private"]["turns"] != 484
        or audit["private"]["eligible"] != 96
        or audit["private"]["background"] != 4545
        or packed != 100
    ):
        raise ValueError("Selection disagrees with the reviewed private panel")
    manifest = ROOT / "scripts/panel.lock.json"
    if freeze:
        manifest.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n")
    elif json.loads(manifest.read_text()) != audit:
        raise ValueError("Panel provenance changed")
    bundle = ROOT / "dist/swe-m2_ai-research_harnesopt-strawberry"
    if bundle.exists():
        shutil.rmtree(bundle)
    bundle.mkdir(parents=True)
    for name in ("environment", "tests", "solution"):
        shutil.copytree(
            ROOT / name,
            bundle / name,
            ignore=shutil.ignore_patterns("__pycache__", ".venv"),
        )
    for name in ("task.toml", "instruction.md"):
        shutil.copyfile(ROOT / name, bundle / name)
    if any(bundle.rglob("assertions.py")):
        raise ValueError("A visit's check file would ship outside the archive")
    return bundle


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--freeze", action="store_true", help="Record reviewed panel fingerprints"
    )
    print(prepare(parser.parse_args().freeze))
