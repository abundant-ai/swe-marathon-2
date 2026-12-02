#!/usr/bin/env python3
"""CUA stage: Harbor's Computer1 operates the submission and the reference CalculiX GraphiX (cgx) side by side,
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
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

HERE = Path(__file__).resolve().parent
TRACE = "swem2.calculix-rebuild.test_accuracy.jugde.cua_rubric"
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
    """The run's drawn values (make_models.py's params.json) in place of {name} placeholders."""
    return re.sub(r"\{(\w+)\}", lambda m: str(params[m.group(1)]) if m.group(1) in params else m.group(0), text)


def load_rubric(path: Path, params: dict | None = None) -> list[Criterion]:
    raw = json.loads(path.read_text())
    p = params or {}
    out = [Criterion(c["id"], c["label"], fill(c["passing_definition"], p), float(c.get("weight", 1.0)),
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
                       f"in the reference, naming the shots ({c.id}-<label>) and files that show it>" for c in criteria)


def report_block(report: str, cid: str) -> str:
    """The criterion's own block of a session report (verdict line and evidence), or the whole
    report when the agent did not keep to the format."""
    m = re.search(rf"CRITERION_{re.escape(cid.upper())}\s*:.*?(?=\n\s*CRITERION_(?!{re.escape(cid.upper())}_EVIDENCE)[A-Z0-9_]+\s*:|\Z)",
                  report, re.S)
    return m.group(0).strip() if m else report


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
    cause: Literal["none", "difference_shown", "evidence_missing"] = Field(
        description="none for PASS. Otherwise: difference_shown when the shots, the log or the report's "
                    "figures show the submission behaving differently from the reference (or not starting, or "
                    "failing a step the reference completes); evidence_missing when no such difference is shown "
                    "and the verdict is not PASS only because a step was not done, a shot is missing or unreadable, "
                    "the agent slipped, or the reference itself was not brought to the compared state.")


class Judgment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdicts: list[CriterionVerdict] = Field(description="Exactly one verdict per rubric criterion.")


def render_judge_prompt(template: str, criteria: list[Criterion], report: str, rules: str = "",
                        log: str = "", shots: list[str] | None = None) -> str:
    # Inputs are JSON-escaped so the report and the log cannot open new prompt sections.
    crit = json.dumps([{"id": c.id, "label": c.label, "procedure": c.procedure,
                        "passing_definition": c.passing_definition} for c in criteria], indent=1)
    shot_text = ("\n".join(f"{i}. {n}" for i, n in enumerate(shots, 1)) if shots
                 else "(no shots were saved for this criterion)")
    # one pass: text inside the report or the log can never be taken for another placeholder
    values = {"{rules}": rules, "{criteria}": crit, "{report}": json.dumps(report),
              "{action_log}": json.dumps(log) if log else "(no action log: judge the report alone)",
              "{shots}": shot_text}
    return re.sub(r"\{rules\}|\{criteria\}|\{report\}|\{action_log\}|\{shots\}", lambda m: values[m.group(0)], template)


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
MAX_SHOTS = 24          # per criterion; more are thinned evenly, keeping the first and last
SHOT_WIDTH = 1600       # the desktop's own width: the judge sees what the agent saw


def criterion_shots(shot_dir: Path | None, cid: str) -> list[Path]:
    """The shots the agent saved for this criterion (`<id>-<label>.png`), in the order taken."""
    if not shot_dir or not shot_dir.is_dir():
        return []
    got = sorted((p for p in shot_dir.glob(f"{cid}-*.png") if p.is_file() and not p.is_symlink()),
                 key=lambda p: (p.stat().st_mtime, p.name))
    if len(got) > MAX_SHOTS:
        step = (len(got) - 1) / (MAX_SHOTS - 1)
        got = [got[round(i * step)] for i in range(MAX_SHOTS)]
    return got


def shot_bytes(p: Path) -> bytes:
    """JPEG of a shot (the API limits image size); the PNG itself if conversion fails."""
    r = subprocess.run(["convert", str(p), "-resize", f"{SHOT_WIDTH}x>", "-quality", "85", "jpeg:-"],
                       capture_output=True, timeout=60)
    return r.stdout if r.returncode == 0 and r.stdout else p.read_bytes()


async def judge_one(model: str, prompt: str, criterion: Criterion, shots: list[Path],
                    retries: int = 2) -> tuple[CriterionVerdict, str]:
    """One criterion's verdict, from its prompt and its shots; and the model the API reports."""
    from pydantic_ai import Agent, BinaryContent, NativeOutput
    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.providers.anthropic import AnthropicProvider
    agent = Agent(AnthropicModel(model, provider=AnthropicProvider(api_key=os.environ["CALCULIX_CUA_API_KEY"])),
                  output_type=NativeOutput(Judgment), instructions=JUDGE_INSTRUCTIONS,
                  model_settings=JUDGE_SETTINGS, retries=retries)
    content: list[Any] = [prompt]
    for i, p in enumerate(shots, 1):
        content.append(f"Shot {i}: {p.stem}")
        data = shot_bytes(p)
        content.append(BinaryContent(data=data, media_type="image/jpeg" if data[:2] == b"\xff\xd8" else "image/png"))
    last: Exception | None = None
    for _ in range(retries + 1):
        res = await agent.run(content)
        try:
            resolved = next((m.model_name for m in reversed(res.all_messages())
                             if getattr(m, "model_name", None)), model)
            return validate(res.output, [criterion])[criterion.id], resolved
        except ValueError as e:
            last = e
    raise RuntimeError(f"judge output invalid after retries ({criterion.id}): {last}")


def judge_all(model: str, template: str, rules: str, items: list[dict], parallel: int = 4
              ) -> tuple[dict[str, CriterionVerdict], str]:
    """Judge each criterion on its own: items hold criterion, report, log and shot_dir."""
    async def run() -> list[tuple[CriterionVerdict, str]]:
        sem = asyncio.Semaphore(parallel)

        async def one(it: dict) -> tuple[CriterionVerdict, str]:
            c = it["criterion"]
            shots = criterion_shots(it.get("shot_dir"), c.id)
            prompt = render_judge_prompt(template, [c], report_block(it["report"], c.id), rules, it.get("log", ""),
                                         [p.stem for p in shots])
            async with sem:
                return await judge_one(model, prompt, c, shots)
        return await asyncio.gather(*(one(it) for it in items))
    res = asyncio.run(run())
    return {v.id: v for v, _ in res}, res[0][1] if res else model


def aggregate(criteria: list[Criterion], verdicts: dict[str, CriterionVerdict]) -> float:
    total = sum(c.weight for c in criteria)
    return sum(c.weight * SCORE[verdicts[c.id].verdict] for c in criteria) / total


# ---------------------------------------------------------------- run
def batch_turns(cfg: dict, ids: list[str]) -> int:
    """The session's turn budget: cua_config.json "turns" by criterion (largest of the session's),
    else max_turns."""
    t = cfg.get("turns", {})
    return max([int(t[i]) for i in ids if i in t] or [int(cfg["max_turns"])])


async def run_agent(cfg: dict, instruction: str, out_dir: Path, turns: int | None = None) -> str:
    from harbor.agents.computer_1.computer_1 import Computer1
    from harbor.models.agent.context import AgentContext
    env = LocalEnvironment()
    agent = Computer1(logs_dir=out_dir, model_name=cfg["model"], max_turns=turns or cfg["max_turns"],
                      desktop_width=cfg["desktop_width"], desktop_height=cfg["desktop_height"],
                      window_width=cfg["window_width"], window_height=cfg["window_height"],
                      start_url="about:blank", env_io_dir=PurePosixPath(str(out_dir)),
                      provider=cfg["provider"], extra_tools=cfg["extra_tools"])
    await agent.setup(env)
    await agent.run(instruction=instruction, environment=env, context=AgentContext())
    fa = out_dir / "final_answer.txt"
    return fa.read_text(errors="replace").strip() if fa.is_file() else ""


SHOTS = Path("/cua/shots")      # written by /cua/bin/shot (root only)
MODELS = Path("/cua/models")    # params.json from make_models.py


def stop_programs() -> None:
    """Ends the cgx and ccx instances an earlier session left running (both programs)."""
    subprocess.run(["pkill", "-KILL", "-u", "10001"], capture_output=True)
    subprocess.run(["pkill", "-KILL", "-f", "/opt/gold/bin/"], capture_output=True)
    subprocess.run(["pkill", "-f", "xterm -geometry"], capture_output=True)


def collect_shots(bdir: Path) -> Path:
    """Moves the session's shots into its folder (the next session starts with none)."""
    dest = bdir / "shots"
    dest.mkdir(parents=True, exist_ok=True)
    if SHOTS.is_dir():
        for p in sorted(SHOTS.iterdir()):
            if p.is_file() and not p.is_symlink() and p.suffix == ".png":
                shutil.move(str(p), dest / p.name)
            else:
                p.unlink(missing_ok=True)
    return dest


def items_from_run(src: Path, criteria: list[Criterion], batches: list[list[str]]) -> tuple[list[dict], list[str]]:
    """Judge inputs from a finished run's folder (batch*/final_answer.txt, trajectory.json, shots)."""
    byid = {c.id: c for c in criteria}
    items, reports = [], []
    for k, ids in enumerate(batches, 1):
        bdir = src / f"batch{k}"
        fa = bdir / "final_answer.txt"
        r = fa.read_text(errors="replace").strip() if fa.is_file() else ""
        if not r:
            raise RuntimeError(f"no report for batch {k} in {src}")
        reports.append(r)
        log = f"[batch {k}: criteria {', '.join(ids)}]\n" + action_log(bdir)
        items += [{"criterion": byid[i], "report": r, "log": log, "shot_dir": bdir / "shots"} for i in ids]
    return items, reports


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "cua_config.json"))
    ap.add_argument("--out-dir", default="/logs/verifier/ux")
    ap.add_argument("--report", help="judge an existing run (a folder with batch*/final_answer.txt, "
                                     "batch*/trajectory.json, batch*/shots and params.json) instead of running the agent")
    args = ap.parse_args()
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "reward.json").unlink(missing_ok=True)
    cfg = json.loads(Path(args.config).read_text())
    src = Path(args.report) if args.report else None
    params_file = (src / "params.json") if src else MODELS / "params.json"
    params = json.loads(params_file.read_text()) if params_file.is_file() else {}
    criteria = load_rubric(HERE / cfg["rubric_path"], params)
    judge_template = (HERE / cfg["judge_prompt_path"]).read_text()
    rules = rubric_rules(HERE / cfg["rubric_path"])
    try:
        import logfire
        logfire.configure(service_name="swem2-calculix-rebuild", send_to_logfire="if-token-present", console=False)
        logfire.instrument_pydantic_ai()
        span = logfire.span(TRACE)
    except Exception:  # noqa: BLE001 - tracing is optional at run time
        from contextlib import nullcontext
        span = nullcontext()
    try:
        os.environ.setdefault("ANTHROPIC_API_KEY", os.environ.get("CALCULIX_CUA_API_KEY", ""))
        if not os.environ.get("CALCULIX_CUA_API_KEY"):
            raise RuntimeError("CALCULIX_CUA_API_KEY is not set")
        # The criteria run in batches, each a separate agent session with its own turn budget
        # (cua_config.json "batches"). Each criterion is then judged on its own, from its block of
        # its session's report, that session's action log and the shots saved for it.
        batches = cfg.get("batches") or [[c.id for c in criteria]]
        byid = {c.id: c for c in criteria}
        items, reports = [], []
        with span:
            if src:
                items, reports = items_from_run(src, criteria, batches)
            def session(k: int, ids: list[str], name: str) -> list[dict]:
                """One agent session over these criteria; returns their judge inputs."""
                part = [byid[i] for i in ids]
                bdir = out / name
                bdir.mkdir(parents=True, exist_ok=True)
                collect_shots(bdir)          # nothing left over from before this session
                shutil.rmtree(bdir / "shots", ignore_errors=True)
                turns = batch_turns(cfg, ids)
                instruction = ((HERE / cfg["instruction_path"]).read_text()
                               .replace("{turns}", str(turns))
                               .replace("{criteria}", criteria_text(part))
                               .replace("{report_template}", report_template(part)))
                r, err = "", None
                for attempt in range(2):   # one retry when the model API fails or no report comes back
                    stop_programs()        # each session starts with no program of an earlier one
                    try:
                        r = asyncio.run(run_agent(cfg, instruction, bdir, turns))
                        err = None if r else RuntimeError(f"Computer1 produced no report for {name}")
                    except Exception as e:  # noqa: BLE001
                        err = e
                    if err is None:
                        break
                    print(f"[cua] {name} attempt {attempt + 1} failed: {type(err).__name__}: {err}", file=sys.stderr)
                    if attempt == 0:
                        keep = bdir.parent / f"{bdir.name}-failed"
                        shutil.rmtree(keep, ignore_errors=True)
                        shutil.move(str(bdir), keep)   # kept for the record, not judged
                        bdir.mkdir(parents=True)
                        collect_shots(bdir)
                        shutil.rmtree(bdir / "shots", ignore_errors=True)
                if err is not None:
                    raise err
                shot_dir = collect_shots(bdir)
                reports.append(r)
                log = f"[{name}: criteria {', '.join(ids)}]\n" + action_log(bdir)
                return [{"criterion": c, "report": r, "log": log, "shot_dir": shot_dir} for c in part]

            for k, ids in enumerate([] if src else batches, 1):
                items += session(k, ids, f"batch{k}")
            verdicts, judge_resolved = judge_all(cfg["judge_model"], judge_template, rules, items)
            # Second chance for the agent, not for the submission: a criterion that is not PASS only
            # because evidence is missing (a step not done, a shot missing, an agent slip) gets one new
            # session; its new verdict replaces the first. A shown difference is never rerun.
            first = {k: v.model_dump() for k, v in verdicts.items()}
            redo = [c.id for c in criteria if verdicts[c.id].verdict != "PASS" and verdicts[c.id].cause == "evidence_missing"]
            if redo and not src and cfg.get("rerun_missing_evidence", True):
                for k, ids in enumerate(batches, 1):
                    again = [i for i in ids if i in redo]
                    if again:
                        print(f"[cua] rerun batch {k} for missing evidence: {', '.join(again)}", file=sys.stderr)
                        new_items = session(k, again, f"batch{k}-rerun")
                        items = [it for it in items if it["criterion"].id not in again] + new_items
                        v2, _ = judge_all(cfg["judge_model"], judge_template, rules, new_items)
                        verdicts.update(v2)
        reward = aggregate(criteria, verdicts)
        report = "\n\n".join(reports)
        shots = {it["criterion"].id: [p.name for p in criterion_shots(it["shot_dir"], it["criterion"].id)] for it in items}
        (out / "cua_judge_report.json").write_text(json.dumps({
            "reward": reward, "agent_model": cfg["model"],
            "agent_model_resolved": None if src else agent_model_resolved(out / "batch1"),
            "agent_settings": {k: cfg[k] for k in ("provider", "max_turns", "batches", "extra_tools", "desktop_width",
                                                   "desktop_height") if k in cfg},
            "judge_model": cfg["judge_model"],
            "judge_model_resolved": judge_resolved, "judge_settings": JUDGE_SETTINGS,
            "judge_instructions": JUDGE_INSTRUCTIONS, "config": cfg, "params": params,
            "cua_instruction_sha256": hashlib.sha256((HERE / cfg["instruction_path"]).read_bytes()).hexdigest(),
            "judge_prompt_sha256": hashlib.sha256(judge_template.encode()).hexdigest(),
            "rubric_sha256": hashlib.sha256((HERE / cfg["rubric_path"]).read_bytes()).hexdigest(),
            "schema_sha256": hashlib.sha256(json.dumps(Judgment.model_json_schema(), sort_keys=True).encode()).hexdigest(),
            "shots_judged": shots,
            "first_verdicts": first if not src else None,
            "rerun_for_missing_evidence": redo if not src else [],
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
