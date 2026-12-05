#!/usr/bin/env python3
"""CUA stage: Harbor's Computer1 operates the submission and the reference OpenSCAD side by side,
then a Pydantic AI judge rates its report against rubric.json.

cua_verifier.py --config cua_config.json --out-dir /logs/verifier/ux

Rubric v2: each criterion is a list of binary checks; the judge decides for each check whether it
holds. Writes reward.json ({"reward": the weight-averaged share of checks that hold}), the judge's
verdicts and the agent's report. A grader failure (model or API error, no report, invalid judge
output after retries) writes no reward and exits non-zero, so the trial errors instead of
scoring 0. The agent's Computer1 environment (LocalEnvironment) follows the usual
inline CUA verifier.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

HERE = Path(__file__).resolve().parent
TRACE = "swem2.openscad-rebuild.test_accuracy.jugde.cua_rubric"


# ---------------------------------------------------------------- Computer1's environment
@dataclass
class _ExecResult:
    stdout: str
    stderr: str
    return_code: int


class _Caps:
    mounted = True


_SECRET = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|LOGFIRE", re.I)


def _clean_env() -> dict[str, str]:
    """This process's environment without credentials: what the agent's commands get."""
    return {k: v for k, v in os.environ.items() if not _SECRET.search(k)}


class LocalEnvironment:
    """Runs Computer1's commands as local subprocesses."""

    def __init__(self) -> None:
        self.default_user = None
        self.capabilities = _Caps()

    async def exec(self, command: str, timeout_sec: float | None = None, user: Any = None,
                   cwd: str | None = None, env: dict[str, str] | None = None, **_: Any) -> _ExecResult:
        if "/app/rebuild" in command or "rebuild/bin" in command:
            # the submission starts only through /cua/bin/run-submission (its own user, clean env)
            return _ExecResult("", "refused: start the submission with /cua/bin/run-submission\n", 126)
        proc = await asyncio.create_subprocess_shell(
            command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, cwd=cwd,
            env={**_clean_env(), **(env or {})})
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise
        return _ExecResult(out.decode("utf-8", "replace"), err.decode("utf-8", "replace"),
                           proc.returncode if proc.returncode is not None else -1)

    async def download_dir(self, source_dir: str, target_dir: str) -> None:
        return None


# ---------------------------------------------------------------- rubric and prompts
@dataclass(frozen=True)
class Criterion:
    id: str
    label: str
    setup: str
    checks: tuple[str, ...]
    weight: float


def load_rubric(path: Path) -> list[Criterion]:
    raw = json.loads(path.read_text())
    out = [Criterion(c["id"], c["label"], c.get("setup", ""), tuple(c["checks"]), float(c.get("weight", 1.0)))
           for c in raw["criteria"]]
    if not out or len({c.id for c in out}) != len(out) or any(not c.checks for c in out):
        raise ValueError("rubric needs unique criterion ids, each with checks")
    return out


def criteria_text(criteria: list[Criterion]) -> str:
    return "\n\n".join(f"### {c.label} (id `{c.id}`)\n\nSetup: {c.setup}\n\n"
                       + "\n".join(f"{n}. {t}" for n, t in enumerate(c.checks, 1)) for c in criteria)


def report_template(criteria: list[Criterion]) -> str:
    return "\n\n".join(
        f"CRITERION_{c.id.upper()}\nNONCES: <the values you chose for this criterion, or none>\n"
        + "\n".join(f"CHECK_{c.id.upper()}_{n}: YES | NO\nCHECK_{c.id.upper()}_{n}_EVIDENCE: <what you did and "
                     "saw in the submission and in the reference, with the screenshots, clipboard text and "
                     "files that show it>" for n in range(1, len(c.checks) + 1)) for c in criteria)


# ---------------------------------------------------------------- judge
class CheckVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    n: int = Field(description="The check's number within its criterion, from 1.")
    holds: bool = Field(description="True only when the report gives concrete, first-hand evidence that "
                                    "the check holds for the submission, compared with the reference where "
                                    "the check asks for it; False when it does not hold, was not tested, or "
                                    "the evidence is missing, vague or only claimed.")
    reason: str = Field(description="One sentence citing the evidence in the report.")


class CriterionVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(description="The criterion id exactly as given in the rubric.")
    checks: list[CheckVerdict] = Field(description="Exactly one verdict per check of the criterion, in order.")

    @property
    def score(self) -> float:
        return sum(c.holds for c in self.checks) / len(self.checks)

    @property
    def verdict(self) -> str:
        return "PASS" if self.score == 1 else "FAIL" if self.score == 0 else "PARTIAL"

    @property
    def reason(self) -> str:
        return " ".join(f"[{c.n}{'+' if c.holds else '-'}] {c.reason}" for c in self.checks)


class Judgment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdicts: list[CriterionVerdict] = Field(description="Exactly one verdict per rubric criterion.")


def render_judge_prompt(template: str, criteria: list[Criterion], report: str) -> str:
    # Inputs are JSON-escaped so the report cannot open new prompt sections.
    crit = json.dumps([{"id": c.id, "label": c.label, "setup": c.setup,
                        "checks": [{"n": n, "check": t} for n, t in enumerate(c.checks, 1)]}
                       for c in criteria], indent=1, ensure_ascii=False)
    return template.replace("{criteria}", crit).replace("{report}", json.dumps(report))


def validate(j: Judgment, criteria: list[Criterion]) -> dict[str, CriterionVerdict]:
    ids = [v.id for v in j.verdicts]
    want = {c.id for c in criteria}
    if sorted(ids) != sorted(want):
        raise ValueError(f"judge returned ids {ids}, expected {sorted(want)}")
    by_id = {c.id: c for c in criteria}
    for v in j.verdicts:
        if [c.n for c in v.checks] != list(range(1, len(by_id[v.id].checks) + 1)):
            raise ValueError(f"judge returned checks {[c.n for c in v.checks]} for {v.id}, "
                             f"expected 1..{len(by_id[v.id].checks)}")
    return {v.id: v for v in j.verdicts}


JUDGE_INSTRUCTIONS = "You are an impartial verifier judge."
# claude-opus-5-5 takes no sampling parameters (temperature is refused); stability is measured by
# repeated calibration runs instead.
JUDGE_SETTINGS = {"max_tokens": 24000}


def judge(model: str, prompt: str, criteria: list[Criterion], retries: int = 2) -> tuple[dict[str, CriterionVerdict], str]:
    """The verdicts, and the model name the API reports for the accepted response."""
    from pydantic_ai import Agent, NativeOutput
    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.providers.anthropic import AnthropicProvider
    agent = Agent(AnthropicModel(model, provider=AnthropicProvider(api_key=os.environ["OPENSCAD_CUA_API_KEY"])),
                  output_type=NativeOutput(Judgment), instructions=JUDGE_INSTRUCTIONS,
                  model_settings=JUDGE_SETTINGS, retries=retries)
    last: Exception | None = None
    for _ in range(retries + 1):
        res = agent.run_sync(prompt)
        try:
            resolved = next((m.model_name for m in reversed(res.all_messages())
                             if getattr(m, "model_name", None)), model)
            return validate(res.output, criteria), resolved
        except ValueError as e:
            last = e
    raise RuntimeError(f"judge output invalid after retries: {last}")


def aggregate(criteria: list[Criterion], verdicts: dict[str, CriterionVerdict]) -> float:
    total = sum(c.weight for c in criteria)
    return sum(c.weight * verdicts[c.id].score for c in criteria) / total


# ---------------------------------------------------------------- run
async def run_agent(cfg: dict, instruction: str, out_dir: Path, max_turns: int, session: Any = None):
    """One Computer1 session on the instruction; returns its report and the desktop session, which
    the next call reuses (the desktop, VNC and browser are started once)."""
    from harbor.agents.computer_1.computer_1 import Computer1
    from harbor.models.agent.context import AgentContext
    out_dir.mkdir(parents=True, exist_ok=True)
    env = LocalEnvironment()
    agent = Computer1(logs_dir=out_dir, model_name=cfg["model"], max_turns=max_turns,
                      desktop_width=cfg["desktop_width"], desktop_height=cfg["desktop_height"],
                      window_width=cfg["window_width"], window_height=cfg["window_height"],
                      start_url="about:blank", env_io_dir=PurePosixPath(str(out_dir)),
                      provider=cfg["provider"], extra_tools=cfg["extra_tools"])
    if session is None:
        await agent.setup(env)
    else:
        agent._session = session
    await agent.run(instruction=instruction, environment=env, context=AgentContext())
    fa = out_dir / "final_answer.txt"
    return (fa.read_text(errors="replace").strip() if fa.is_file() else ""), agent._session


async def run_sessions(cfg: dict, criteria: list[Criterion], out: Path) -> str:
    """One Computer1 run per group of criteria, each with its own turn budget; the joined reports."""
    parts, session = [], None
    for n, group in enumerate(groups_of(cfg, criteria), 1):
        budget = sum(turns_of(cfg, c) for c in group) + int(cfg["turns_overhead"])
        per = ", ".join(f"at most {turns_of(cfg, c)} on `{c.id}`" for c in group)
        instruction = ((HERE / cfg["instruction_path"]).read_text()
                       .replace("{budget}", str(budget)).replace("{per_criterion}", per)
                       .replace("{criteria}", criteria_text(group))
                       .replace("{report_template}", report_template(group)))
        stop_programs()
        part, session = await run_agent(cfg, instruction, out / f"session-{n}", budget, session)
        if not part:
            raise RuntimeError(f"Computer1 produced no report in session {n}")
        print(f"[cua] session {n} ({', '.join(c.id for c in group)}): {budget} turns allowed", flush=True)
        parts.append(part)
    stop_programs()
    return "\n\n".join(parts)


def groups_of(cfg: dict, criteria: list[Criterion]) -> list[list[Criterion]]:
    """The criteria in the config's groups (every criterion exactly once), or one group of all."""
    by_id = {c.id: c for c in criteria}
    groups = cfg.get("groups") or [[c.id for c in criteria]]
    ids = [i for g in groups for i in g]
    if sorted(ids) != sorted(by_id):
        raise ValueError("cua_config groups must name every rubric criterion exactly once")
    return [[by_id[i] for i in g] for g in groups]


def turns_of(cfg: dict, c: Criterion) -> int:
    t = cfg["turns_per_criterion"]
    return int(t.get(c.id, t["default"]))


def stop_programs() -> None:
    """Between sessions: no program of the previous session keeps running."""
    import subprocess
    subprocess.run(["pkill", "-KILL", "-u", "10001"], check=False)
    subprocess.run(["pkill", "-KILL", "-f", "[/]opt/gold/bin/openscad"], check=False)


def agent_request(out_dir: Path) -> dict:
    """The model and parameters Computer1 sent on its last turn (from its debug log)."""
    eps = sorted(out_dir.glob("episode-*/debug.json"), key=lambda p: int(p.parent.name.split("-")[1]))
    if not eps:
        return {}
    try:
        d = json.loads(eps[-1].read_text())
    except (OSError, ValueError):
        return {}
    body = (d.get("additional_args") or {}).get("complete_input_dict") or {}
    return {"model": d.get("model"), "optional_params": d.get("optional_params"),
            "turns": len(eps),
            "request": {k: v for k, v in body.items() if k not in ("messages", "tools", "system")}}


def prune_logs(out: Path, keep_last: int = 3, max_file: int = 5 << 20) -> None:
    """Shrink the sessions' logs before Harbor packs /logs/verifier: each turn leaves a screenshot
    and a debug.json holding the whole conversation so far, which over 850 turns is too much to
    pack in time. Kept: each session's report and its last few turns; files over max_file go."""
    import shutil
    for sess in sorted(out.glob("session-*")):
        eps = sorted((d for d in sess.glob("episode-*") if d.is_dir()), key=lambda d: int(d.name.split("-")[1]))
        for d in eps[:-keep_last]:
            shutil.rmtree(d, ignore_errors=True)
        kept = {d.name for d in eps[-keep_last:]}
        for f in sess.rglob("*"):
            if not f.is_file():
                continue
            in_kept = any(part in kept for part in f.relative_to(sess).parts)
            if f.stat().st_size > max_file or (f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") and not in_kept):
                f.unlink()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "cua_config.json"))
    ap.add_argument("--out-dir", default="/logs/verifier/ux")
    ap.add_argument("--report", help="judge an existing report instead of running the agent")
    args = ap.parse_args()
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "reward.json").unlink(missing_ok=True)
    cfg = json.loads(Path(args.config).read_text())
    criteria = load_rubric(HERE / cfg["rubric_path"])
    judge_template = (HERE / cfg["judge_prompt_path"]).read_text()
    try:
        import logfire
        logfire.configure(service_name="swem2-openscad-rebuild", send_to_logfire="if-token-present", console=False)
        logfire.instrument_pydantic_ai()
        span = logfire.span(TRACE)
    except Exception:  # noqa: BLE001 - tracing is optional at run time
        from contextlib import nullcontext
        span = nullcontext()
    try:
        os.environ.setdefault("ANTHROPIC_API_KEY", os.environ.get("OPENSCAD_CUA_API_KEY", ""))
        if not os.environ.get("OPENSCAD_CUA_API_KEY"):
            raise RuntimeError("OPENSCAD_CUA_API_KEY is not set")
        with span:
            if args.report:
                report = Path(args.report).read_text()
            else:
                report = asyncio.run(run_sessions(cfg, criteria, out))
            prompt = render_judge_prompt(judge_template, criteria, report)
            verdicts, judge_resolved = judge(cfg["judge_model"], prompt, criteria)
        reward = aggregate(criteria, verdicts)
        (out / "cua_judge_report.json").write_text(json.dumps({
            "reward": reward, "agent_model": cfg["model"], "agent_request": [agent_request(d) for d in sorted(out.glob("session-*"))],
            "judge_model": cfg["judge_model"],
            "judge_model_resolved": judge_resolved, "judge_settings": JUDGE_SETTINGS,
            "judge_instructions": JUDGE_INSTRUCTIONS, "config": cfg,
            "cua_instruction_sha256": hashlib.sha256((HERE / cfg["instruction_path"]).read_bytes()).hexdigest(),
            "judge_prompt_sha256": hashlib.sha256(judge_template.encode()).hexdigest(),
            "rubric_sha256": hashlib.sha256((HERE / cfg["rubric_path"]).read_bytes()).hexdigest(),
            "schema_sha256": hashlib.sha256(json.dumps(Judgment.model_json_schema(), sort_keys=True).encode()).hexdigest(),
            "report": report,
            "scores": {k: round(v.score, 4) for k, v in verdicts.items()},
            "verdicts": {k: {**v.model_dump(), "verdict": v.verdict, "reason": v.reason} for k, v in verdicts.items()}},
            indent=1))
        (out / "reward.json").write_text(json.dumps({"reward": reward}) + "\n")
        print(f"[cua] reward {reward:.4f}")
        # The verdicts in the trial log too, so a run can be diagnosed without its files.
        for k, v in verdicts.items():
            print(f"[cua] {k}: {sum(c.holds for c in v.checks)}/{len(v.checks)}: {v.reason}")
        print("[cua] report:\n" + report[:300000])
        return 0
    except Exception as e:  # noqa: BLE001
        (out / "cua_error.json").write_text(json.dumps({"error": f"{type(e).__name__}: {e}"}))
        print(f"[cua] grader failure: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    finally:
        prune_logs(out)


if __name__ == "__main__":
    raise SystemExit(main())
