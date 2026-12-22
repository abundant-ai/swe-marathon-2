"""Exercise the real Explorer and Judge on one clean or defective desktop."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cua_verifier.check import Label, Observation, observed_grade
from cua_verifier.desktop import DesktopSession
from cua_verifier.executor import CuaInfraError, Policy, run_cua, write_reward_outputs
from cua_verifier.explorer import PydanticAiExplorer
from cua_verifier.judge import MultimodalJudge
from cua_verifier.reference import desktop
from cua_verifier.schema import CuaReport, Rubric, SessionSpec
from cua_verifier.session import BashPolicy, BashResult
from cua_verifier.target import AppTarget

DISPLAY = ":99"
DISPLAY_START = (
    "Xvfb :99 -screen 0 1680x950x24 -nolisten tcp >/tmp/display.log 2>&1 </dev/null &"
)
CAPTURE = """python3 -c "from PIL import ImageGrab; import sys; ImageGrab.grab().save(sys.stdout.buffer,'PNG')" 2>/dev/null || import -window root png:-"""


async def grade(
    execute,
    session: SessionSpec,
    directory: Path,
    model: str,
    setup: str,
    params: dict,
    *,
    allow: str,
    judge_output: list[str],
):
    """Only the isolated setup sees the variant. The grader receives the original rubric."""
    pattern = re.compile(allow)
    target = AppTarget(kind="desktop", display=DISPLAY, width=1680, height=950)
    await execute(DISPLAY_START)
    rc, output = await execute("set -eo pipefail\n" + setup)
    if rc:
        raise ValueError(
            f"Challenge setup failed ({rc}): {output[-400:].decode(errors='replace')}"
        )

    async def command(args, env, timeout):
        if args[0] in ("import", "scrot"):
            rc, png = await execute(CAPTURE, 8_000_000)
            if not rc and png.startswith(b"\x89PNG"):
                Path(args[-1]).write_bytes(png)
                return 0, b"", b""
            return 1, b"", b"Desktop capture failed"
        async with asyncio.timeout(timeout):
            return (*await execute(shlex.join(args)), b"")

    async def shell(text, timeout):
        try:
            async with asyncio.timeout(min(timeout, 60)):
                rc, raw = await execute(text, 12001)
        except TimeoutError:
            return BashResult("", "Command timed out", 124)
        return BashResult(
            raw[:12000].decode(errors="replace"), "", rc, truncated=len(raw) > 12000
        )

    policy = BashPolicy(
        enabled=bool(allow),
        runner=shell,
        judge_output_patterns=judge_output,
        validator=lambda cmd, cwd: (
            None
            if pattern.fullmatch(cmd.strip())
            else "Use one allowed command at a time."
        ),
    )
    explorer = PydanticAiExplorer(
        model,
        bash_policy=policy,
        session_factory=lambda t, folder: DesktopSession(
            DISPLAY, folder, width=t.width, height=t.height, runner=command
        ),
    )
    report = await run_cua(
        target,
        Rubric(sessions=[session]),
        directory,
        explorer=explorer,
        judge=MultimodalJudge(model),
        policy=Policy(),
        params=params,
    )
    write_reward_outputs(report, directory)
    return report


class Variant(Label):
    variant: str = Field(min_length=1)
    mechanism: str = ""


class Challenges(BaseModel):
    """Private recipe. Setup and variant commands run only inside the offline desktop."""

    model_config = ConfigDict(extra="forbid")
    setup: str = Field(min_length=1)
    allow: str = ""
    judge_output: list[str] = Field(default_factory=list)
    cases: list[Variant] = Field(min_length=2)
    gcovr_summary: str | None = None

    @model_validator(mode="after")
    def validate_pairs(self):
        if len({c.case_id for c in self.cases}) != len(self.cases):
            raise ValueError("Case IDs must be unique")
        for cid in {c.criterion_id for c in self.cases}:
            cases = [c for c in self.cases if c.criterion_id == cid]
            if len({c.expected == "pass" for c in cases}) != 2:
                raise ValueError(f"{cid}: include a working and a defective case")
            if len({c.variant.strip() for c in cases}) != len(cases):
                raise ValueError(f"{cid}: each variant must be distinct")
        for regex in [self.allow, *self.judge_output]:
            try:
                re.compile(regex)
            except re.error as exc:
                raise ValueError("Invalid challenge command pattern") from exc
        return self


def source_counts(raw: bytes) -> list[dict]:
    """Read instrumented counts from gcovr --json-summary, never from model estimates."""
    summary = json.loads(raw)
    rows = []
    if not isinstance(summary, dict) or "gcovr/summary_format_version" not in summary:
        raise ValueError("Expected a gcovr summary")
    for key, label in (
        ("line", "Lines"),
        ("function", "Functions"),
        ("branch", "Branches"),
    ):
        total = summary.get(key + "_total", 0)
        hits = summary.get(key + "_covered", None if total else 0)
        if type(total) is not int or type(hits) is not int or not 0 <= hits <= total:
            raise ValueError(f"Invalid {key} counts")
        if total:
            rows.append({"label": label, "hits": hits, "total": total})
    if not rows:
        raise ValueError("No instrumented code in the summary")
    return rows


async def exercise(
    plan: Challenges,
    rubric: Rubric,
    archive,
    digest: str,
    model: str,
    root: Path,
    deadline: float,
    params: dict,
) -> list[dict]:
    """Freeze labels, isolate each variant and retain only completed trials on resume."""
    owners = {c.id: s for s in rubric.sessions for c in s.criteria}
    for case in plan.cases:
        if case.criterion_id not in owners:
            raise ValueError(f"Unknown challenge criterion {case.criterion_id}")
        session = owners[case.criterion_id]
        if session.id in {".", ".."}:
            raise ValueError("Invalid session filename")
        if "{P:" in session.model_dump_json():
            raise ValueError(f"{session.id} needs rendered inputs. Pass --params.")
        if case.expected == "partial" and not any(
            c.id == case.criterion_id and len(c.levels) > 2 for c in session.criteria
        ):
            raise ValueError(f"{case.criterion_id} has no partial grade")
    identity = [
        plan.model_dump(exclude_none=True),
        params,
        PydanticAiExplorer(model).system_prompt_sha256,
        MultimodalJudge(model).system_prompt_sha256,
    ]
    folder = (
        root
        / hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]
    )
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "challenges.json").write_text(plan.model_dump_json(indent=2))

    async def run_one(index, case):
        path = folder / str(index)
        session = owners[case.criterion_id]
        saved = path / "reward-details.json"
        profile = path / "gcovr.json"
        source = []
        if plan.gcovr_summary and profile.is_file():
            source = source_counts(profile.read_bytes())
        row = Observation(
            **case.model_dump(include=set(Label.model_fields)),
            kind="run",
            status="error",
            reason="Waiting for challenge budget",
        )
        if saved.exists():
            report = CuaReport.model_validate_json(saved.read_bytes())
            if (
                report.provenance.get("rubric_sha256")
                != Rubric(sessions=[session]).sha256
            ):
                raise ValueError("Challenge rubric changed")
            row = observed_grade(case, report)
        if (
            row.status == "error" or (plan.gcovr_summary and not source)
        ) and deadline - time.monotonic() > 20:
            print(
                f"Explorer + Judge · {index}/{len(plan.cases)} · {case.criterion_id}",
                file=sys.stderr,
            )
            try:
                # Interrupted attempts can contain named shots and action logs.
                # Keep them out of the next run's evidence directory.
                if path.exists():
                    path.rename(folder / f"{index}-attempt-{time.time_ns()}")
                async with asyncio.timeout(deadline - time.monotonic()):
                    with desktop(archive, digest) as execute:
                        report = await grade(
                            execute,
                            session,
                            path,
                            model,
                            plan.setup + "\n" + case.variant,
                            params,
                            allow=plan.allow,
                            judge_output=plan.judge_output,
                        )
                        row = observed_grade(case, report)
                        if plan.gcovr_summary:
                            rc, raw = await execute(plan.gcovr_summary, 16_000_000)
                            if not rc:
                                try:
                                    source = source_counts(raw)
                                except ValueError:
                                    pass
                                else:
                                    profile.write_bytes(raw)
            except TimeoutError:
                if row.status == "error":
                    row.reason = (
                        "Challenge timed out. Resume with a larger review budget."
                    )
            except (
                CuaInfraError,
                ValueError,
                OSError,
                subprocess.SubprocessError,
            ) as exc:
                if row.status == "error":
                    row.reason = f"Blocked ({type(exc).__name__}): {str(exc)[:250]}"
        return {
            **row.model_dump(),
            "source": source,
            "coverage_error": "Missing or invalid gcovr summary"
            if plan.gcovr_summary and not source
            else None,
            "mechanism": f"{session.id}/{case.mechanism}" if case.mechanism else "",
            "report": str(saved.relative_to(root.parent)) if saved.is_file() else None,
        }

    # Bound concurrent model sessions and keep results in label order.
    rows = []
    for start in range(0, len(plan.cases), 3):
        rows.extend(
            await asyncio.gather(
                *(
                    run_one(i, case)
                    for i, case in enumerate(plan.cases[start : start + 3], start + 1)
                )
            )
        )
    return rows
