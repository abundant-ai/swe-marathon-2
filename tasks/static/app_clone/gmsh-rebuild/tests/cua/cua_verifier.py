#!/usr/bin/env python3
"""CUA stage: Harbor's Computer1 operates the submission and the reference Gmsh 4.15.2 side by side,
then a Pydantic AI judge rates its report against rubric.json.

cua_verifier.py --config cua_config.json --out-dir /logs/verifier/ux

Writes reward.json ({"reward": weighted mean of PASS=1, PARTIAL=0.5, FAIL=0}), the judge's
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
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

HERE = Path(__file__).resolve().parent
TRACE = "swem2.gmsh-rebuild.test_accuracy.jugde.cua_rubric"
SCORE = {"PASS": 1.0, "PARTIAL": 0.5, "FAIL": 0.0}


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


_INSPECTED = re.compile(r"/cua/bin/inspect\s+\S+")
_READERS = re.compile(r"(?<![\w/.-])(diff|cmp|cat|head|tail|less|more|identify|convert|compare|magick|display|"
                      r"file|strings|xxd|od|hexdump|md5sum|sha256sum|wc|grep|egrep|awk|sed|python3?|perl|"
                      r"feh|eog|gs|h5dump)(?![\w/.-])")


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
        rest = _INSPECTED.sub(" ", command)
        if (("/cua/sub" in command or "sub/" in command or (cwd or "").startswith("/cua/sub"))
                and _READERS.search(rest)):
            # the submission's files are read only through /cua/bin/inspect (no links followed,
            # the tool runs as the submission's user), never by root's own tools
            return _ExecResult("", "refused: read files under /cua/sub with /cua/bin/inspect TOOL FILE... "
                                   "(e.g. /cua/bin/inspect diff /cua/sub/out.msh /cua/ref/out.msh)\n", 126)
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
    passing_definition: str
    weight: float
    procedure: str = ""


def rubric_rules(path: Path) -> str:
    """The rubric's general grading rules (its top-level description)."""
    return json.loads(path.read_text()).get("description", "")


def action_log(out_dir: Path, limit: int = 150000) -> str:
    """What the agent actually did, step by step, from Computer1's trajectory (tool calls and
    their short results); screenshots are taken by every desktop action. Empty if absent."""
    tj = out_dir / "trajectory.json"
    if not tj.is_file():
        return ""
    try:
        steps = json.loads(tj.read_text(errors="replace")).get("steps", [])
    except (ValueError, AttributeError):
        return ""
    lines = []
    for i, st in enumerate(steps, 1):
        calls = st.get("tool_calls") or st.get("actions") or []
        for c in calls if isinstance(calls, list) else [calls]:
            name = c.get("function_name") or c.get("name") or c.get("tool") or "action"
            args = c.get("arguments") or c.get("args") or c.get("input") or {}
            a = json.dumps(args)
            lines.append(f"step {i}: {name} {a[:400]}" + (f" [... {len(a) - 400} more characters]" if len(a) > 400 else ""))
        obs = st.get("observation") or {}
        res = obs.get("results") if isinstance(obs, dict) else None
        if res:
            txt = json.dumps(res)
            lines.append(f"step {i}: result {txt[:300]}" + (f" [... {len(txt) - 300} more characters]" if len(txt) > 300 else ""))
    out = "\n".join(lines)
    if len(out) > limit:  # keep the most recent steps and say what was left out
        cut = out[-limit:]
        cut = cut[cut.find("\n") + 1:]
        out = f"[... the first {len(out) - len(cut)} characters of the log (earliest steps) are omitted]\n" + cut
    return out


def agent_model_resolved(out_dir: Path) -> str | None:
    tj = out_dir / "trajectory.json"
    try:
        d = json.loads(tj.read_text(errors="replace"))
    except (OSError, ValueError):
        return None
    agent = d.get("agent", {}) if isinstance(d, dict) else {}
    return agent.get("model_name") or agent.get("model") or None


def fill(text: str, params: dict) -> str:
    """Put this trial's values (make_models.py's params.json) into a rubric text: {P:name}."""
    def one(m: re.Match) -> str:
        if m.group(1) not in params:
            raise ValueError(f"rubric placeholder {m.group(0)} has no value in params.json")
        return str(params[m.group(1)])
    return re.sub(r"\{P:([a-z_0-9]+)\}", one, text)


def load_rubric(path: Path, params: dict | None = None) -> list[Criterion]:
    raw = json.loads(path.read_text())
    p = params or {}
    out = [Criterion(c["id"], fill(c["label"], p), fill(c["passing_definition"], p), float(c.get("weight", 1.0)),
                     fill(c.get("procedure", ""), p)) for c in raw["criteria"]]
    if not out or len({c.id for c in out}) != len(out):
        raise ValueError("rubric needs unique criterion ids")
    return out


def criteria_text(criteria: list[Criterion]) -> str:
    return "\n".join(f"{i}. **{c.label}** (id `{c.id}`): {c.passing_definition}"
                     + (f"\n   Steps (do all of them, in both programs): {c.procedure}" if c.procedure else "")
                     for i, c in enumerate(criteria, 1))


def report_template(criteria: list[Criterion]) -> str:
    return "\n\n".join(f"CRITERION_{c.id.upper()}: PASS | PARTIAL | FAIL\n"
                       f"CRITERION_{c.id.upper()}_EVIDENCE: <what you did and saw in the submission and "
                       "in the reference, with the screenshots and files that show it>" for c in criteria)


# ---------------------------------------------------------------- judge
class CriterionVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(description="The criterion id exactly as given in the rubric.")
    verdict: Literal["PASS", "PARTIAL", "FAIL"] = Field(
        description="PASS: every condition shown to hold with concrete, first-hand evidence; PARTIAL: "
                    "only the case the criterion's definition names as PARTIAL, shown with evidence; FAIL: "
                    "anything else (a condition shown not to hold outside the named PARTIAL case, the "
                    "program not starting, evidence missing, vague, only claimed or not in the action log).")
    reason: str = Field(description="One to three sentences citing the evidence in the report.")


class Judgment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdicts: list[CriterionVerdict] = Field(description="Exactly one verdict per rubric criterion.")


def render_judge_prompt(template: str, criteria: list[Criterion], report: str, rules: str = "",
                        log: str = "") -> str:
    # Inputs are JSON-escaped so the report and the log cannot open new prompt sections.
    crit = json.dumps([{"id": c.id, "label": c.label, "procedure": c.procedure,
                        "passing_definition": c.passing_definition} for c in criteria], indent=1)
    # one pass: text inside the report or the log can never be taken for another placeholder
    values = {"{rules}": rules, "{criteria}": crit, "{report}": json.dumps(report),
              "{action_log}": json.dumps(log) if log else "(no action log: judge the report alone)"}
    return re.sub(r"\{rules\}|\{criteria\}|\{report\}|\{action_log\}", lambda m: values[m.group(0)], template)


def validate(j: Judgment, criteria: list[Criterion]) -> dict[str, CriterionVerdict]:
    ids = [v.id for v in j.verdicts]
    want = {c.id for c in criteria}
    if sorted(ids) != sorted(want):
        raise ValueError(f"judge returned ids {ids}, expected {sorted(want)}")
    return {v.id: v for v in j.verdicts}


JUDGE_INSTRUCTIONS = "You are an impartial verifier judge."
# claude-opus-5-5 takes no sampling parameters (temperature is refused); stability is measured by
# repeated calibration runs instead.
JUDGE_SETTINGS = {"max_tokens": 8192}


def judge(model: str, prompt: str, criteria: list[Criterion], retries: int = 5) -> tuple[dict[str, CriterionVerdict], str]:
    """The verdicts, and the model name the API reports for the accepted response."""
    from pydantic_ai import Agent, NativeOutput
    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.providers.anthropic import AnthropicProvider
    agent = Agent(AnthropicModel(model, provider=AnthropicProvider(api_key=os.environ["GMSH_CUA_API_KEY"])),
                  output_type=NativeOutput(Judgment), instructions=JUDGE_INSTRUCTIONS,
                  model_settings=JUDGE_SETTINGS, retries=2)
    last: Exception | None = None
    for k in range(retries + 1):
        try:
            res = agent.run_sync(prompt)
        except Exception as e:  # noqa: BLE001 - only transient API failures are retried
            text = f"{type(e).__name__}: {e}"
            if k == retries or not any(t in text for t in TRANSIENT):
                raise
            last = e
            time.sleep(backoff(text, k + 1))
            continue
        try:
            resolved = next((m.model_name for m in reversed(res.all_messages())
                             if getattr(m, "model_name", None)), model)
            return validate(res.output, criteria), resolved
        except ValueError as e:
            last = e
    raise RuntimeError(f"judge output invalid after retries: {last}")


def aggregate(criteria: list[Criterion], verdicts: dict[str, CriterionVerdict]) -> float:
    total = sum(c.weight for c in criteria)
    return sum(c.weight * SCORE[verdicts[c.id].verdict] for c in criteria) / total


# ---------------------------------------------------------------- run
async def run_agent(cfg: dict, instruction: str, out_dir: Path) -> str:
    from harbor.agents.computer_1.computer_1 import Computer1
    from harbor.models.agent.context import AgentContext
    env = LocalEnvironment()
    agent = Computer1(logs_dir=out_dir, model_name=cfg["model"], max_turns=cfg["max_turns"],
                      desktop_width=cfg["desktop_width"], desktop_height=cfg["desktop_height"],
                      window_width=cfg["window_width"], window_height=cfg["window_height"],
                      start_url="about:blank", env_io_dir=PurePosixPath(str(out_dir)),
                      provider=cfg["provider"], extra_tools=cfg["extra_tools"])
    await agent.setup(env)
    await agent.run(instruction=instruction, environment=env, context=AgentContext())
    fa = out_dir / "final_answer.txt"
    return fa.read_text(errors="replace").strip() if fa.is_file() else ""


TRANSIENT = ("InternalServerError", "ServiceUnavailable", "APIConnectionError", "RateLimitError",
             "Timeout", "Server disconnected", "overloaded", "Overloaded", "Connection reset", "529", "502", "503")


def backoff(text: str, k: int) -> int:
    """Seconds to wait before retry k. A rate limit is the organisation's, shared with other runs:
    wait minutes for it to drain, not seconds."""
    return (180 if "RateLimitError" in text or "rate_limit" in text else 30) * k


def reset_programs() -> None:
    """Stop both programs a broken session left running, so the retry starts from a clean state."""
    for cmd in (["pkill", "-KILL", "-u", "10001"], ["pkill", "-KILL", "-f", "/opt/gold/bin/gmsh"],
                ["pkill", "-KILL", "-f", "REFERENCE terminal"]):
        subprocess.run(cmd, check=False, capture_output=True)


def run_session(cfg: dict, instruction: str, bdir: Path, attempts: int = 6) -> str:
    """One Computer1 session; a transient API failure (disconnect, overload, rate limit) reruns the
    whole session from a clean state, in a new log folder (the failed one is kept, renamed), up to
    `attempts` times. Any other error is raised at once (a grader failure)."""
    for k in range(1, attempts + 1):
        try:
            return asyncio.run(run_agent(cfg, instruction, bdir))
        except Exception as e:  # noqa: BLE001
            text = f"{type(e).__name__}: {e}"
            if k == attempts or not any(t in text for t in TRANSIENT):
                raise
            print(f"[cua] {bdir.name}: transient failure ({text[:200]}); retry {k + 1}/{attempts}", file=sys.stderr)
            reset_programs()
            bdir.rename(bdir.with_name(f"{bdir.name}-failed{k}"))
            bdir.mkdir(parents=True)
            time.sleep(backoff(text, k))
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "cua_config.json"))
    ap.add_argument("--out-dir", default="/logs/verifier/ux")
    ap.add_argument("--report", help="judge an existing report instead of running the agent")
    ap.add_argument("--params", help="this trial's values for the rubric's {P:name} placeholders (params.json)")
    args = ap.parse_args()
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "reward.json").unlink(missing_ok=True)
    cfg = json.loads(Path(args.config).read_text())
    params = json.loads(Path(args.params).read_text()) if args.params else {}
    criteria = load_rubric(HERE / cfg["rubric_path"], params)
    judge_template = (HERE / cfg["judge_prompt_path"]).read_text()
    try:
        import logfire
        logfire.configure(service_name="swem2-gmsh-rebuild", send_to_logfire="if-token-present", console=False)
        logfire.instrument_pydantic_ai()
        span = logfire.span(TRACE)
    except Exception:  # noqa: BLE001 - tracing is optional at run time
        from contextlib import nullcontext
        span = nullcontext()
    try:
        os.environ.setdefault("ANTHROPIC_API_KEY", os.environ.get("GMSH_CUA_API_KEY", ""))
        if not os.environ.get("GMSH_CUA_API_KEY"):
            raise RuntimeError("GMSH_CUA_API_KEY is not set")
        with span:
            if args.report:
                report = Path(args.report).read_text()
                log = ""
            else:
                # The criteria run in batches, each a separate agent session with its own turn
                # budget (cua_config.json "batches"); their reports and logs are judged together.
                batches = cfg.get("batches") or [[c.id for c in criteria]]
                byid = {c.id: c for c in criteria}
                reports, logs = [], []
                for k, ids in enumerate(batches, 1):
                    part = [byid[i] for i in ids]
                    bdir = out / f"batch{k}"
                    bdir.mkdir(parents=True, exist_ok=True)
                    instruction = ((HERE / cfg["instruction_path"]).read_text()
                                   .replace("{criteria}", criteria_text(part))
                                   .replace("{report_template}", report_template(part)))
                    r = run_session(cfg, instruction, bdir)
                    if not r:
                        raise RuntimeError(f"Computer1 produced no report for batch {k}")
                    reports.append(r)
                    logs.append(f"[batch {k}: criteria {', '.join(ids)}]\n" + action_log(bdir))
                report = "\n\n".join(reports)
                log = "\n\n".join(logs)
            prompt = render_judge_prompt(judge_template, criteria, report, rubric_rules(HERE / cfg["rubric_path"]), log)
            verdicts, judge_resolved = judge(cfg["judge_model"], prompt, criteria)
        reward = aggregate(criteria, verdicts)
        (out / "cua_judge_report.json").write_text(json.dumps({
            "reward": reward, "agent_model": cfg["model"],
            "agent_model_resolved": None if args.report else agent_model_resolved(out / "batch1"),
            "agent_settings": {k: cfg[k] for k in ("provider", "max_turns", "batches", "extra_tools", "desktop_width",
                                                   "desktop_height") if k in cfg},
            "judge_model": cfg["judge_model"],
            "judge_model_resolved": judge_resolved, "judge_settings": JUDGE_SETTINGS,
            "judge_instructions": JUDGE_INSTRUCTIONS, "config": cfg,
            "cua_instruction_sha256": hashlib.sha256((HERE / cfg["instruction_path"]).read_bytes()).hexdigest(),
            "judge_prompt_sha256": hashlib.sha256(judge_template.encode()).hexdigest(),
            "rubric_sha256": hashlib.sha256((HERE / cfg["rubric_path"]).read_bytes()).hexdigest(),
            "params": params,
            "schema_sha256": hashlib.sha256(json.dumps(Judgment.model_json_schema(), sort_keys=True).encode()).hexdigest(),
            "report": report,
            "verdicts": {k: v.model_dump() for k, v in verdicts.items()}}, indent=1))
        (out / "reward.json").write_text(json.dumps({"reward": reward}) + "\n")
        print(f"[cua] reward {reward:.4f}")
        return 0
    except Exception as e:  # noqa: BLE001
        (out / "cua_error.json").write_text(json.dumps({"error": f"{type(e).__name__}: {e}"}))
        print(f"[cua] grader failure: {type(e).__name__}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
