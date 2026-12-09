#!/usr/bin/env python3
"""CUA stage: Harbor's Computer1 operates the submission and the reference CalculiX GraphiX (cgx) side by side,
then a Pydantic AI judge rates its report against rubric.json.

cua_verifier.py --config cua_config.json --out-dir /logs/verifier/ux

Writes reward.json ({"reward": weighted mean of PASS=1, PARTIAL=0.5, FAIL=0 over the measured
criteria}), the judge's verdicts and the agent's report. A criterion that is not PASS only because
evidence is missing is run again in a new session, up to twice; one still missing evidence after
that is unmeasured: left out of the score and listed in the report. A grader failure (model or
API error, no report, invalid judge output after retries, the submission's display not starting,
any criterion still unmeasured) writes no reward and exits non-zero, so the
trial errors instead of scoring 0.

The agent's Computer1 environment (LocalEnvironment) runs Computer1's own desktop commands as root
and the agent's bash tool as the unprivileged observer user (cua_stage.sh creates it), with no
credentials.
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
import time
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


OBSERVER = "cuaobs"          # Computer1's bash_user: the agent's shell commands
OBSERVER_UID = 10002         # created by cua_stage.sh; no credentials, none of the grader's files
OBSERVER_ENV = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/cua/home-obs", "USER": OBSERVER,
                "DISPLAY": ":1", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}


def observer_argv(command: str, env: dict[str, str] | None = None) -> list[str]:
    """The agent's shell command, run as the observer with only OBSERVER_ENV (plus the caller's
    non-secret variables)."""
    extra = {k: v for k, v in (env or {}).items() if not _SECRET.search(k)}
    pairs = [f"{k}={v}" for k, v in {**OBSERVER_ENV, **extra}.items()]
    return ["setpriv", f"--reuid={OBSERVER_UID}", f"--regid={OBSERVER_UID}", "--clear-groups", "--no-new-privs",
            "env", "-i", *pairs, "/bin/sh", "-c", command]


class LocalEnvironment:
    """Runs Computer1's commands as local subprocesses: its own (desktop, screenshots, input,
    final answer) as this process (root); the agent's bash tool, which Computer1 runs with
    user=bash_user (set to OBSERVER in run_agent), as the observer."""

    def __init__(self) -> None:
        self.default_user = None
        self.capabilities = _Caps()

    async def exec(self, command: str, timeout_sec: float | None = None, user: Any = None,
                   cwd: str | None = None, env: dict[str, str] | None = None, **_: Any) -> _ExecResult:
        if "/app/rebuild" in command or "rebuild/bin" in command:
            # the submission starts only through /cua/bin/run-submission (its own user, clean env)
            return _ExecResult("", "refused: start the submission with /cua/bin/run-submission\n", 126)
        if user == OBSERVER:
            proc = await asyncio.create_subprocess_exec(
                *observer_argv(command, env), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                stdin=asyncio.subprocess.DEVNULL, cwd=cwd or "/")
        elif user is not None or cwd is not None:
            # Computer1's own commands pass neither; only its bash tool passes a cwd. Anything else
            # would run with the grader's identity: refuse it.
            return _ExecResult("", f"refused: command for user {user!r} in {cwd!r}\n", 126)
        else:
            proc = await asyncio.create_subprocess_shell(
                command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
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


ARG_CAP = 4000        # characters of one action's arguments shown to the judge
RESULT_CAP = 14000    # of one result: above Computer1's own bash output cap (8192 + 4096), so whole
LOG_LIMIT = 300000    # of the whole log; past it every entry is shortened evenly, none dropped


def _content_text(content: Any) -> str:
    """An observation's text; screenshots (image parts) become [screenshot]."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                out.append(part.get("text") or "")
            elif isinstance(part, dict) and part.get("type") == "image":
                out.append("[screenshot]")
            else:
                out.append(part if isinstance(part, str) else json.dumps(part))
        return "\n".join(x for x in out if x)
    return json.dumps(content)


def _clip(text: str, cap: int, what: str) -> str:
    """text, or its head and tail with the number of characters left out named in between."""
    if len(text) <= cap:
        return text
    head, tail = cap * 2 // 3, cap // 3
    return (text[:head] + f" [... {len(text) - head - tail} characters of this {what} omitted ...] "
            + text[len(text) - tail:])


def log_entries(out_dir: Path) -> list[tuple[int, str, str]]:
    """(step, kind, text) for each action (kind "action") and its result (kind "result")."""
    tj = out_dir / "trajectory.json"
    if not tj.is_file():
        return []
    try:
        steps = json.loads(tj.read_text(errors="replace")).get("steps", [])
    except (ValueError, AttributeError):
        return []
    entries = []
    for i, st in enumerate(steps, 1):
        if not isinstance(st, dict):
            continue
        calls = st.get("tool_calls") or st.get("actions") or []
        for c in calls if isinstance(calls, list) else [calls]:
            if not isinstance(c, dict):
                continue
            name = c.get("function_name") or c.get("name") or c.get("tool") or "action"
            args = c.get("arguments") or c.get("args") or c.get("input") or {}
            if isinstance(args, dict):   # Computer1 lists every field of an action, mostly null
                args = {k: v for k, v in args.items() if v is not None}
            entries.append((i, "action", f"{name} {json.dumps(args)}"))
        obs = st.get("observation") or {}
        res = obs.get("results") if isinstance(obs, dict) else None
        if res:
            txt = "\n".join(_content_text(r.get("content")) if isinstance(r, dict) else str(r)
                            for r in (res if isinstance(res, list) else [res]))
            if txt.strip():
                entries.append((i, "result", txt))
    return entries


def render_log(entries: list[tuple[int, str, str]], arg_cap: int, result_cap: int) -> str:
    return "\n".join(f"step {i}: " + (_clip(t, arg_cap, "action") if kind == "action"
                                      else "result " + _clip(t, result_cap, "result"))
                     for i, kind, t in entries)


def action_log(out_dir: Path, limit: int = LOG_LIMIT) -> str:
    """What the agent actually did, step by step, from Computer1's trajectory: every action and its
    result (the bash tool's output in full, up to Computer1's own cap). Over `limit`, every entry is
    shortened evenly (head and tail kept, the omission named) rather than any step dropped; only if
    that is not enough are the earliest steps left out, and the log says so. Empty if absent."""
    entries = log_entries(out_dir)
    if not entries:
        return ""
    out = render_log(entries, ARG_CAP, RESULT_CAP)
    if len(out) > limit:
        lo, hi = 200, RESULT_CAP
        while lo < hi:                 # the largest cap that fits
            mid = (lo + hi + 1) // 2
            if len(render_log(entries, min(ARG_CAP, mid), mid)) <= limit:
                lo = mid
            else:
                hi = mid - 1
        out = render_log(entries, min(ARG_CAP, lo), lo)
        out = (f"[every action and result longer than {lo} characters is shortened below to fit the "
               f"judge's input; each cut says how many characters it omits]\n" + out)
    if len(out) > limit:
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
                    "figures show the submission behaving differently from the reference (or not starting, "
                    "crashing, hanging, showing nothing or a wrong picture, or failing a step the reference "
                    "completes); evidence_missing when no such difference is shown "
                    "and the verdict is not PASS only because a step was not done, a shot is missing or unreadable, "
                    "the agent slipped, or the reference itself was not brought to the compared state.")


class Judgment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdicts: list[CriterionVerdict] = Field(description="Exactly one verdict per rubric criterion.")


def render_judge_prompt(template: str, criteria: list[Criterion], report: str, rules: str = "",
                        log: str = "", shots: list[str] | None = None, omitted: list[str] | None = None) -> str:
    # Inputs are JSON-escaped so the report and the log cannot open new prompt sections.
    crit = json.dumps([{"id": c.id, "label": c.label, "procedure": c.procedure,
                        "passing_definition": c.passing_definition} for c in criteria], indent=1)
    shot_text = ("\n".join(f"{i}. {n}" for i, n in enumerate(shots, 1)) if shots
                 else "(no shots were saved for this criterion)")
    if omitted:
        shot_text += (f"\n\nNot attached: the agent saved {len(omitted)} more shot(s) for this criterion, left out "
                      f"to keep within {MAX_SHOTS} images (the attached ones are spread evenly over the session, "
                      f"first and last included). Do not treat a state as unshown only because its shot is among "
                      f"these: " + ", ".join(omitted))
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
# claude-opus-5-5 takes no sampling parameters (temperature is refused).
JUDGE_SETTINGS = {"max_tokens": 8192}
MAX_SHOTS = 80          # per criterion; more are thinned evenly, keeping the first and last, and the
                        # judge is told the names of those left out
SHOT_WIDTH = 1600       # the desktop's own width: the judge sees what the agent saw


def thin(items: list, k: int) -> tuple[list, list]:
    """At most k of items, evenly spread with the first and last kept, and the ones left out (both in
    order)."""
    n = len(items)
    if n <= k:
        return list(items), []
    if k <= 1:
        return items[:k], items[k:]
    keep = sorted({round(i * (n - 1) / (k - 1)) for i in range(k)})
    ks = set(keep)
    return [items[i] for i in keep], [items[i] for i in range(n) if i not in ks]


def all_criterion_shots(shot_dir: Path | None, cid: str) -> list[Path]:
    """Every shot the agent saved for this criterion (`<id>-<label>.png`), in the order taken."""
    if not shot_dir or not shot_dir.is_dir():
        return []
    return sorted((p for p in shot_dir.glob(f"{cid}-*.png") if p.is_file() and not p.is_symlink()),
                  key=lambda p: (p.stat().st_mtime, p.name))


def criterion_shots(shot_dir: Path | None, cid: str) -> list[Path]:
    """The shots the judge sees for this criterion (at most MAX_SHOTS, see thin)."""
    return thin(all_criterion_shots(shot_dir, cid), MAX_SHOTS)[0]


def shot_bytes(p: Path) -> bytes:
    """JPEG of a shot (the API limits image size); the PNG itself if conversion fails."""
    r = subprocess.run(["convert", str(p), "-resize", f"{SHOT_WIDTH}x>", "-quality", "85", "jpeg:-"],
                       capture_output=True, timeout=60)
    return r.stdout if r.returncode == 0 and r.stdout else p.read_bytes()


RATE_LIMIT_WAITS = (60, 120, 240, 300, 300, 300)   # seconds; the model API's rate limit or overload


def rate_limited(err: BaseException) -> bool:
    """The model API refused for load (rate limit, overload): worth waiting for, never a verdict."""
    t = f"{type(err).__name__} {err}".lower()
    return any(k in t for k in ("ratelimit", "rate_limit", "rate limit", "overloaded", "status_code: 529", " 529"))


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
        for wait in (*RATE_LIMIT_WAITS, None):
            try:
                res = await agent.run(content)
                break
            except Exception as e:  # noqa: BLE001
                if wait is None or not rate_limited(e):
                    raise
                print(f"[cua] judge {criterion.id}: model API busy, waiting {wait} s", file=sys.stderr)
                await asyncio.sleep(wait)
        try:
            resolved = next((m.model_name for m in reversed(res.all_messages())
                             if getattr(m, "model_name", None)), None)   # None: the API named no model
            return validate(res.output, [criterion])[criterion.id], resolved
        except ValueError as e:
            last = e
    raise RuntimeError(f"judge output invalid after retries ({criterion.id}): {last}")


def judge_detailed(model: str, template: str, rules: str, items: list[dict], parallel: int = 4
                   ) -> dict[str, tuple[CriterionVerdict, str]]:
    """Judge each criterion on its own (items hold criterion, report, log and shot_dir): its verdict
    and the model the API reports for that call."""
    async def run() -> list[tuple[CriterionVerdict, str]]:
        sem = asyncio.Semaphore(parallel)

        async def one(it: dict) -> tuple[CriterionVerdict, str]:
            c = it["criterion"]
            shots, omitted = thin(all_criterion_shots(it.get("shot_dir"), c.id), MAX_SHOTS)
            prompt = render_judge_prompt(template, [c], report_block(it["report"], c.id), rules, it.get("log", ""),
                                         [p.stem for p in shots], [p.stem for p in omitted])
            async with sem:
                return await judge_one(model, prompt, c, shots)
        return await asyncio.gather(*(one(it) for it in items))
    return {v.id: (v, r) for v, r in asyncio.run(run())}


def judge_all(model: str, template: str, rules: str, items: list[dict], parallel: int = 4
              ) -> tuple[dict[str, CriterionVerdict], str]:
    """judge_detailed's verdicts, and the model the API reported for the first criterion."""
    res = judge_detailed(model, template, rules, items, parallel)
    return {k: v for k, (v, _) in res.items()}, next((r for _, r in res.values()), model)


def aggregate(criteria: list[Criterion], verdicts: dict[str, CriterionVerdict],
              unmeasured: set[str] | frozenset[str] = frozenset()) -> float:
    """Weighted mean score over the measured criteria (unmeasured ones are left out of both sums)."""
    measured = [c for c in criteria if c.id not in unmeasured]
    total = sum(c.weight for c in measured)
    if total <= 0:
        raise RuntimeError("no criterion was measured")
    return sum(c.weight * SCORE[verdicts[c.id].verdict] for c in measured) / total


def missing_evidence(v: CriterionVerdict) -> bool:
    """Not PASS only because evidence is missing (rerun; unmeasured if it stays so)."""
    return v.verdict != "PASS" and v.cause == "evidence_missing"


MAX_UNMEASURED = 0            # criteria; more, or more than MAX_UNMEASURED_SHARE of the weight, and
MAX_UNMEASURED_SHARE = 0.0    # the stage fails (grader failure: the grade would be incomplete) instead of scoring


def too_many_unmeasured(criteria: list[Criterion], unmeasured: set[str]) -> str | None:
    """Why the unmeasured criteria are too many for a score, or None."""
    total = sum(c.weight for c in criteria)
    share = sum(c.weight for c in criteria if c.id in unmeasured) / total if total else 1.0
    if len(unmeasured) > MAX_UNMEASURED or share > MAX_UNMEASURED_SHARE:
        return (f"{len(unmeasured)} criteria ({share:.0%} of the weight) unmeasured after reruns: "
                f"{', '.join(sorted(unmeasured))}")
    return None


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
    use_observer(agent)
    await agent.run(instruction=instruction, environment=env, context=AgentContext())
    fa = out_dir / "final_answer.txt"
    return fa.read_text(errors="replace").strip() if fa.is_file() else ""


def use_observer(agent: Any) -> None:
    """The agent's bash tool runs as the observer: Computer1's session passes its bash_user to
    every bash command (and nothing else). Fails if this Computer1 has no such setting, rather than
    letting the agent's commands run as root."""
    session = getattr(agent, "_session", None)
    if session is None or not hasattr(session, "_bash_user"):
        raise RuntimeError("Computer1 session has no bash_user: cannot confine the agent's shell")
    session._bash_user = OBSERVER


SHOTS = Path("/cua/shots")      # written by the broker (root only) on /cua/bin/shot
MODELS = Path("/cua/models")    # params.json from make_models.py
INFRA_ERROR = "infra_error.txt"  # written by cua_broker.py when the submission's display fails


def check_infra(out: Path) -> None:
    """A failure of the stage's own machinery (the broker could not start the submission's display)
    is the grader's: stop with an error, never score it."""
    f = out / INFRA_ERROR
    if f.is_file() and f.read_text(errors="replace").strip():
        raise RuntimeError("grader infrastructure failure: " + f.read_text(errors="replace").strip().splitlines()[-1])


def stop_programs() -> None:
    """Ends the cgx and ccx instances an earlier session left running (both programs, and anything
    else the observer started)."""
    subprocess.run(["pkill", "-KILL", "-u", "10001"], capture_output=True)
    subprocess.run(["pkill", "-KILL", "-u", str(OBSERVER_UID)], capture_output=True)
    subprocess.run(["pkill", "-KILL", "-f", "/cua/gold/bin/"], capture_output=True)
    subprocess.run(["pkill", "-f", "xterm -geometry"], capture_output=True)


SUB_UID = 10001
MAX_SUB_BYTES = 1024 * 2**20   # all files the submission writes in one session (instruction: per run)


def reset_folders() -> None:
    """Every session (and every rerun) starts from the same folders cua_stage.sh made: the models
    alone in /cua/sub and /cua/ref, and empty homes. No file of an earlier session can stand in for
    one this session's commands should write."""
    for d, owner, mode in (("/cua/sub", OBSERVER_UID, 0o1777), ("/cua/ref", OBSERVER_UID, 0o700),
                           ("/cua/home-sub", SUB_UID, 0o700), ("/cua/home-ref", OBSERVER_UID, 0o700),
                           ("/cua/home-obs", OBSERVER_UID, 0o700)):
        p = Path(d)
        if p.is_symlink() or p.is_file():
            p.unlink()
        elif p.exists():
            shutil.rmtree(p)
        p.mkdir()
        if d in ("/cua/sub", "/cua/ref"):
            for m in sorted(MODELS.iterdir()):
                if m.is_file() and not m.is_symlink():
                    shutil.copy(m, p / m.name)
                    os.chown(p / m.name, OBSERVER_UID, OBSERVER_UID)
                    os.chmod(p / m.name, 0o644)
        os.chown(p, owner, owner)
        os.chmod(p, mode)


def submission_bytes() -> int:
    """Bytes in regular files the submission's user owns under /cua (links not followed)."""
    total = 0
    for dirpath, dirs, files in os.walk("/cua", followlinks=False):
        for n in files:
            try:
                st = os.lstat(os.path.join(dirpath, n))
            except OSError:
                continue
            if st.st_uid == SUB_UID and (st.st_mode & 0o170000) == 0o100000:
                total += st.st_size
    return total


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


def session_name(k: int, attempt: int) -> str:
    """batchK, then batchK-rerun, batchK-rerun2, ..."""
    return f"batch{k}" if attempt == 0 else f"batch{k}-rerun" + (str(attempt) if attempt > 1 else "")


def session_items(sdir: Path, name: str, ids: list[str], byid: dict[str, Criterion], report: str) -> list[dict]:
    log = f"[{name}: criteria {', '.join(ids)}]\n" + action_log(sdir)
    return [{"criterion": byid[i], "report": report, "log": log, "shot_dir": sdir / "shots", "session": name}
            for i in ids]


def items_from_run(src: Path, criteria: list[Criterion], batches: list[list[str]]) -> tuple[list[dict], list[str]]:
    """Judge inputs from a finished run's folder (session folders with final_answer.txt,
    trajectory.json and shots). Each criterion is judged from the session that supplied its final
    verdict in the live run (cua_judge_report.json's "evidence"); batchK when the run has none."""
    byid = {c.id: c for c in criteria}
    rep = src / "cua_judge_report.json"
    try:
        evidence = (json.loads(rep.read_text()).get("evidence") or {}) if rep.is_file() else {}
    except ValueError:
        evidence = {}
    groups: dict[str, list[str]] = {}
    for k, ids in enumerate(batches, 1):
        for i in ids:
            if i not in byid:
                continue
            name = (evidence.get(i) or {}).get("session") or session_name(k, 0)
            if not re.fullmatch(r"batch\d+(-rerun\d*)?", name):
                raise RuntimeError(f"bad session name {name!r} for {i} in {rep}")
            groups.setdefault(name, []).append(i)
    items, reports = [], []
    for name, ids in groups.items():
        fa = src / name / "final_answer.txt"
        r = fa.read_text(errors="replace").strip() if fa.is_file() else ""
        if not r:
            raise RuntimeError(f"no report for {name} in {src}")
        reports.append(r)
        items += session_items(src / name, name, ids, byid, r)
    return items, reports


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "cua_config.json"))
    ap.add_argument("--out-dir", default="/logs/verifier/ux")
    ap.add_argument("--report", help="judge an existing run (a folder with the session folders' "
                                     "final_answer.txt, trajectory.json and shots, params.json and its "
                                     "cua_judge_report.json) instead of running the agent")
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
        reports: list[str] = []
        # attempts[cid]: every verdict the criterion got (initial session, each rerun), with the
        # session it came from and the models asked for and reported; evidence[cid]: which one is final.
        attempts: dict[str, list[dict]] = {c.id: [] for c in criteria}
        evidence: dict[str, dict] = {}
        verdicts: dict[str, CriterionVerdict] = {}

        def judge_round(items: list[dict], attempt: int) -> None:
            res = judge_detailed(cfg["judge_model"], judge_template, rules, items)
            for it in items:
                cid, name = it["criterion"].id, it["session"]
                v, resolved = res[cid]
                if it.get("over_limit"):
                    v = CriterionVerdict(id=cid, verdict="FAIL", cause="difference_shown",
                                         reason=f"The submission wrote {it['over_limit']} bytes of files in this "
                                                f"session (limit {MAX_SUB_BYTES}).")
                verdicts[cid] = v
                attempts[cid].append({
                    "attempt": attempt, "session": name, **v.model_dump(),
                    "agent_model_requested": None if src else cfg["model"],
                    "agent_model_resolved": agent_model_resolved((src or out) / name),
                    "judge_model_requested": cfg["judge_model"], "judge_model_resolved": resolved,
                    "shots_judged": [p.name for p in criterion_shots(it["shot_dir"], cid)],
                    "shots_not_attached": [p.name for p in thin(all_criterion_shots(it["shot_dir"], cid), MAX_SHOTS)[1]]})
                evidence[cid] = {"session": name, "attempt": attempt}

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
            failures, waits = 0, list(RATE_LIMIT_WAITS)
            while True:   # one retry when the model API fails or no report comes back; waits when it is busy
                stop_programs()        # each session starts with no program of an earlier one
                reset_folders()        # and with none of its files
                try:
                    r = asyncio.run(run_agent(cfg, instruction, bdir, turns))
                    err = None if r else RuntimeError(f"Computer1 produced no report for {name}")
                except Exception as e:  # noqa: BLE001
                    err = e
                check_infra(out)       # the submission's display failing is never retried or scored
                if err is None:
                    break
                busy = rate_limited(err) and waits
                if not busy:
                    failures += 1
                print(f"[cua] {name} attempt failed ({failures} failures): {type(err).__name__}: {err}", file=sys.stderr)
                if failures >= 2:
                    break
                if busy:
                    w = waits.pop(0)
                    print(f"[cua] {name}: model API busy, waiting {w} s", file=sys.stderr)
                    time.sleep(w)
                keep = bdir.parent / f"{bdir.name}-failed"
                shutil.rmtree(keep, ignore_errors=True)
                shutil.move(str(bdir), keep)   # kept for the record, not judged
                bdir.mkdir(parents=True)
                collect_shots(bdir)
                shutil.rmtree(bdir / "shots", ignore_errors=True)
            if err is not None:
                raise err
            collect_shots(bdir)
            stop_programs()
            written = submission_bytes()
            reports.append(r)
            items = session_items(bdir, name, ids, byid, r)
            if written > MAX_SUB_BYTES:   # the instruction's limit: the session's criteria fail
                for it in items:
                    it["over_limit"] = written
            return items

        reruns: list[list[str]] = []
        with span:
            if src:
                items, reports = items_from_run(src, criteria, batches)
                judge_round(items, 0)
            else:
                check_infra(out)
                items = []
                for k, ids in enumerate(batches, 1):
                    items += session(k, ids, session_name(k, 0))
                judge_round(items, 0)
                # Another chance for the agent, not for the submission: a criterion that is not PASS
                # only because evidence is missing (a step not done, a shot missing, an agent slip)
                # gets a new session, up to max_reruns times; its new verdict replaces the earlier
                # one. A shown difference is never rerun.
                max_reruns = int(cfg.get("max_reruns", 2)) if cfg.get("rerun_missing_evidence", True) else 0
                for attempt in range(1, max_reruns + 1):
                    redo = [c.id for c in criteria if missing_evidence(verdicts[c.id])]
                    if not redo:
                        break
                    reruns.append(redo)
                    for k, ids in enumerate(batches, 1):
                        again = [i for i in ids if i in redo]
                        if again:
                            name = session_name(k, attempt)
                            print(f"[cua] {name}: rerun for missing evidence: {', '.join(again)}", file=sys.stderr)
                            judge_round(session(k, again, name), attempt)
        # Still missing evidence after the reruns: unmeasured, left out of the score. Too many and
        # the stage has not measured the submission: a grader failure, not a score.
        unmeasured = {c.id for c in criteria if missing_evidence(verdicts[c.id])}
        too_many = too_many_unmeasured(criteria, unmeasured)
        reward = None if too_many else aggregate(criteria, verdicts, unmeasured)
        first = {cid: {k: a[0][k] for k in ("verdict", "reason", "cause")} for cid, a in attempts.items() if a}
        (out / "cua_judge_report.json").write_text(json.dumps({
            "reward": reward, "agent_model": cfg["model"],
            "agent_model_resolved": None if src else agent_model_resolved(out / "batch1"),
            "agent_settings": {k: cfg[k] for k in ("provider", "max_turns", "batches", "extra_tools", "desktop_width",
                                                   "desktop_height") if k in cfg},
            "judge_model": cfg["judge_model"],
            "judge_model_resolved": next((a[-1]["judge_model_resolved"] for a in attempts.values() if a), None),
            "judge_settings": JUDGE_SETTINGS,
            "judge_instructions": JUDGE_INSTRUCTIONS, "config": cfg, "params": params,
            "cua_instruction_sha256": hashlib.sha256((HERE / cfg["instruction_path"]).read_bytes()).hexdigest(),
            "judge_prompt_sha256": hashlib.sha256(judge_template.encode()).hexdigest(),
            "rubric_sha256": hashlib.sha256((HERE / cfg["rubric_path"]).read_bytes()).hexdigest(),
            "schema_sha256": hashlib.sha256(json.dumps(Judgment.model_json_schema(), sort_keys=True).encode()).hexdigest(),
            "replayed_from": str(src) if src else None,
            "shots_judged": {cid: a[-1]["shots_judged"] for cid, a in attempts.items() if a},
            "first_verdicts": first,
            "rerun_for_missing_evidence": reruns,
            "evidence": evidence,
            "attempts": attempts,
            "unmeasured": {cid: verdicts[cid].model_dump() for cid in sorted(unmeasured)},
            "measured_weight": sum(c.weight for c in criteria if c.id not in unmeasured),
            "total_weight": sum(c.weight for c in criteria),
            "report": "\n\n".join(reports),
            # measured criteria only: an unmeasured criterion has no verdict on the submission
            "verdicts": {cid: v.model_dump() for cid, v in verdicts.items() if cid not in unmeasured}}, indent=1))
        if too_many:
            raise RuntimeError(too_many)
        if unmeasured:
            print(f"[cua] unmeasured (left out of the score): {', '.join(sorted(unmeasured))}", file=sys.stderr)
        (out / "reward.json").write_text(json.dumps({"reward": reward}) + "\n")
        print(f"[cua] reward {reward:.4f}")
        return 0
    except Exception as e:  # noqa: BLE001
        (out / "cua_error.json").write_text(json.dumps({"error": f"{type(e).__name__}: {e}"}))
        print(f"[cua] grader failure: {type(e).__name__}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
