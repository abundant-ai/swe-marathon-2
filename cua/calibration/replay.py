"""Select evidence for one trial and reuse the verifier for review and grading."""

import json
import re
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent
from typing import Any, Literal

from cua_verifier import (
    CuaReport,
    MultimodalJudge,
    SessionEvidence,
    recorded_judge_inputs,
    rejudge_run,
)
from cua_verifier.schema import lint_task
from pydantic import BaseModel


class Trial(BaseModel):
    """Identity a hosted worker can supply alongside the same saved files."""

    task_id: str
    task_version_id: str
    task_content_hash: str
    trial_id: str
    attempt: int
    source: Literal["solver", "reference", "defect"]
    split: Literal["train", "heldout"]
    family: str | None = None


def _frames(
    folder: Path, cid: str, recorded: list[str]
) -> tuple[dict[str, list[str]], str]:
    """Index this attempt's retained frames. Fingerprint the same pool for every arm."""
    raw = (folder / "evidence.json").read_bytes()
    ev = SessionEvidence.model_validate_json(raw)
    if cid not in ev.criterion_ids:
        raise ValueError(f"Wrong evidence for {cid}")
    named = [Path(p).name for p in ev.named_shots.get(cid, [])]
    automatic = [Path(p).name for p in ev.screenshots]
    restored = list(dict.fromkeys(recorded + named))
    available = list(
        dict.fromkeys([p for p in automatic if (folder / p).is_file()] + restored)
    )
    digest = sha256(raw)
    for name in sorted(available):
        if Path(name).name != name or not name.endswith(".png"):
            raise ValueError(f"Invalid screenshot name {name!r}")
        paths = [
            p
            for p in (folder / name, folder / "shots" / name)
            if p.is_file() and p.resolve().is_relative_to(folder.resolve())
        ]
        if len(paths) != 1:
            raise ValueError(f"{cid}: missing or ambiguous screenshot {name}")
        digest.update(sha256(name.encode()).digest())
        digest.update(sha256(paths[0].read_bytes()).digest())
    return {
        "recorded": recorded,
        "named": restored,
        "available": available,
    }, digest.hexdigest()


def _page(key: str, payload: list[Any], blind: Path) -> str:
    """Write anonymous images and quote all captured text as inert Markdown."""
    blocks = [f"Case {key}"]
    frame = 0
    for part in payload:
        if isinstance(part, str):
            text = re.sub(r'[^\s"()]+\.png', "[frame]", part, flags=re.IGNORECASE)
            blocks.append(indent(text, "    "))
        else:
            frame += 1
            name = f"{sha256(part.data).hexdigest()}.png"
            (blind / name).write_bytes(part.data)
            blocks.append(f"[Frame {frame}]({name})")
    return "\n\n".join(blocks) + "\n"


class Packet:
    """One original trial with a pinned set of criteria. Labels never enter this object."""

    def __init__(self, root: Path, criteria: set[str] | None, selection: str) -> None:
        """Verify the recorded inputs before changing the report copy used for replay."""
        self.root = root
        self.trial = Trial.model_validate_json((root / "trial.json").read_bytes())
        raw = (root / "reward-details.json").read_bytes()
        self.report = CuaReport.model_validate_json(raw)
        self.rubric = lint_task(root, params=self.report.params)
        self.ids: dict[str, str] = {}
        self.selection = selection
        verdicts = {v.criterion_id: v for v in self.report.verdicts}
        base = sha256(
            self.trial.model_dump_json(exclude={"family"}).encode()
            + raw
            + self.rubric.model_dump_json().encode()
        )
        for criterion, _ in recorded_judge_inputs(
            root / "cua_traces", self.rubric, self.report, criterion_ids=criteria
        ):
            cid = criterion.id
            v = verdicts[cid]
            parts = Path(v.artifacts_dir).parts[-2:]
            if (
                v.excluded
                or len(parts) != 2
                or ".." in parts
                or Path(*parts).is_absolute()
            ):
                raise ValueError(f"No usable attempt for {cid}")
            variants, digest = _frames(
                root / "cua_traces" / Path(*parts), cid, v.shots_judged
            )
            self.ids[cid] = sha256(
                base.digest() + digest.encode() + cid.encode()
            ).hexdigest()
            v.shots_judged = variants[selection]
        if not self.ids:
            raise ValueError("No cases selected")

    def review(self, out: Path) -> None:
        """Write blind Markdown and a private label template. Keep grades out of the pages."""
        out.mkdir(mode=0o700)
        blind = out / "blind"
        blind.mkdir()
        inputs = recorded_judge_inputs(
            self.root / "cua_traces",
            self.rubric,
            self.report,
            criterion_ids=set(self.ids),
        )
        with (out / "labels.jsonl").open("x") as labels:
            for i, (criterion, payload) in enumerate(inputs, 1):
                key = self.ids[criterion.id]
                page = _page(key, payload, blind)
                (blind / f"{i:03}.md").write_text(page)
                row = {
                    "case_id": key,
                    "criterion_id": criterion.id,
                    "expected": None,
                    "basis": "",
                }
                labels.write(json.dumps(row) + "\n")

    async def run(self, judge: MultimodalJudge | None) -> list[dict[str, Any]]:
        """Replay selected criteria, or read the archived baseline if no model is supplied."""
        report = self.report
        if judge is None and self.selection != "recorded":
            raise ValueError("Changing screenshots requires a Judge")
        if judge is not None:
            with TemporaryDirectory() as tmp:
                path = Path(tmp) / "selection.json"
                path.write_text(report.model_dump_json())
                report = await rejudge_run(
                    self.root / "cua_traces",
                    self.rubric,
                    judge,
                    reward_details=path,
                    params=report.params,
                    criterion_ids=set(self.ids),
                )
        rows = []
        for v in report.verdicts:
            if v.criterion_id not in self.ids:
                continue
            if v.status == "error":
                raise ValueError(f"{v.criterion_id}: {v.reason}")
            fields = {
                "criterion_id",
                "status",
                "level",
                "reason",
                "failure_source",
                "shots_judged",
            }
            rows.append(
                {
                    **self.trial.model_dump(exclude_none=True),
                    "case_id": self.ids[v.criterion_id],
                    "selection": self.selection,
                    "model": report.judge_model_resolved or report.judge_model,
                    "replayed": judge is not None,
                    "provenance": report.provenance,
                    **v.model_dump(include=fields),
                }
            )
        return rows
