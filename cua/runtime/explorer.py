"""Stage-1 UI explorer using Pydantic AI's native ComputerTool over web or X11 sessions."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from playwright.async_api import Error as PlaywrightError
from pydantic_ai import Agent, BinaryContent, BinaryImage, Tool, ToolReturn, UsageLimits
from pydantic_ai.capabilities import (
    Caching,
    NativeTool,
    ProcessHistory,
    RetryOnModelErrors,
)
from pydantic_ai.computer_use import COMPUTER_KIND, ComputerResult, ComputerToolAction
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import Model
from pydantic_ai.native_tools import ComputerTool

from runtime.browser import BrowserSession
from runtime.desktop import DesktopSession
from runtime.schema import Criterion, SessionEvidence, StepRecord, TokenUsage
from runtime.session import BashPolicy, ComputerSession, run_guarded_bash
from runtime.target import AppTarget
from runtime.trajectory import write_atif_trajectory

DEFAULT_EXPLORER_PROMPT = Path(__file__).resolve().parent / "prompts" / "explorer.md"
_PRUNED_IMAGE_PLACEHOLDER = "(earlier screenshot removed to save context)"


@runtime_checkable
class CuaExplorer(Protocol):
    """Stage-1 explorer that drives the UI for one session of criteria and records evidence."""

    name: str
    model: str
    system_prompt_sha256: str

    async def explore_session(
        self,
        target: AppTarget,
        session_id: str,
        criteria: list[Criterion],
        *,
        max_turns: int,
        artifacts_dir: Path,
        rubric_description: str = "",
        instruction_override: str | None = None,
    ) -> SessionEvidence: ...


def _is_image_item(item: Any) -> bool:
    return isinstance(item, (BinaryImage, BinaryContent)) and str(
        item.media_type
    ).startswith("image/")


def _strip_part_images(part: Any) -> tuple[Any, bool]:
    if isinstance(part, UserPromptPart) and isinstance(part.content, list):
        if not any(_is_image_item(item) for item in part.content):
            return part, False
        kept = [item for item in part.content if not _is_image_item(item)]
        kept.append(_PRUNED_IMAGE_PLACEHOLDER)
        return replace(part, content=kept), True

    if isinstance(part, ToolReturnPart) and isinstance(part.content, list):
        if not any(_is_image_item(item) for item in part.content):
            return part, False
        kept = [item for item in part.content if not _is_image_item(item)]
        if not kept:
            kept.append(_PRUNED_IMAGE_PLACEHOLDER)
        return replace(part, content=kept), True

    return part, False


def prune_screenshot_history(
    messages: list[ModelMessage],
    *,
    keep_last: int = 3,
) -> list[ModelMessage]:
    """Keep images only in the latest `keep_last` image-bearing requests to bound vision tokens."""
    image_indices: list[int] = []
    for idx, msg in enumerate(messages):
        if not isinstance(msg, ModelRequest):
            continue
        for part in msg.parts:
            content = getattr(part, "content", None)
            if isinstance(content, list) and any(
                _is_image_item(item) for item in content
            ):
                image_indices.append(idx)
                break

    if len(image_indices) <= keep_last:
        return messages

    drop_indices = set(image_indices[:-keep_last])
    pruned: list[ModelMessage] = []
    for idx, msg in enumerate(messages):
        if idx not in drop_indices or not isinstance(msg, ModelRequest):
            pruned.append(msg)
            continue
        new_parts = [_strip_part_images(part)[0] for part in msg.parts]
        pruned.append(replace(msg, parts=new_parts))
    return pruned


def format_session_instruction(
    criteria: list[Criterion],
    *,
    rubric_description: str = "",
    max_turns: int = 30,
) -> str:
    """Build the explorer user prompt for a session of criteria (without self-verdicts)."""
    lines: list[str] = []
    if rubric_description:
        lines.extend(["## General Rubric Context", rubric_description.strip(), ""])
    lines.append(f"## Criteria to Exercise (turn budget: {max_turns})")
    for idx, c in enumerate(criteria, 1):
        lines.append(f"{idx}. **`{c.id}`**: {c.description}")
        if c.type == "rubric" and c.levels:
            lines.append("   Rubric levels (worst -> best):")
            for lv_idx, lv_text in enumerate(c.levels):
                lines.append(f"   - Level {lv_idx}: {lv_text}")
    lines.extend(
        [
            "",
            "## Evidence Collection",
            "- Capture key visual states using `save_shot(criterion_id, label)` (before, after action, after reload/reopen).",
            "- Do NOT output PASS/FAIL verdicts; write a brief factual summary of actions performed and UI states observed.",
        ]
    )
    return "\n".join(lines).strip()


def _resolved_model_name(messages: list[ModelMessage], fallback: str) -> str:
    for msg in reversed(messages):
        if isinstance(msg, ModelResponse) and msg.model_name:
            return msg.model_name
    return fallback


class PydanticAiExplorer:
    """Drives web or native desktop apps via Pydantic AI's native ComputerTool."""

    name = "pydantic_ai"

    def __init__(
        self,
        model: str | Model,
        *,
        system_prompt_path: Path = DEFAULT_EXPLORER_PROMPT,
        bash_policy: BashPolicy | None = None,
        keep_last_screenshots: int = 3,
        headless: bool = True,
        model_retries: int = 4,
        session_factory: Callable[
            [AppTarget, Path], AbstractAsyncContextManager[ComputerSession]
        ]
        | None = None,
    ) -> None:
        self._model = model
        self.model = model if isinstance(model, str) else type(model).__name__
        self.system_prompt = system_prompt_path.read_text(encoding="utf-8")
        self.system_prompt_sha256 = hashlib.sha256(
            self.system_prompt.encode("utf-8")
        ).hexdigest()[:12]
        self.bash_policy = bash_policy or BashPolicy(enabled=False)
        self.keep_last_screenshots = keep_last_screenshots
        self.headless = headless
        self.model_retries = model_retries
        self._session_factory = session_factory

    def _open_session(
        self,
        target: AppTarget,
        artifacts_dir: Path,
    ) -> AbstractAsyncContextManager[ComputerSession]:
        if self._session_factory is not None:
            return self._session_factory(target, artifacts_dir)
        if target.kind == "web":
            assert target.url is not None
            return BrowserSession(
                target.url,
                artifacts_dir,
                width=target.width,
                height=target.height,
                headless=self.headless,
            )
        assert target.display is not None
        return DesktopSession(
            target.display,
            artifacts_dir,
            width=target.width,
            height=target.height,
        )

    async def explore_session(
        self,
        target: AppTarget,
        session_id: str,
        criteria: list[Criterion],
        *,
        max_turns: int,
        artifacts_dir: Path,
        rubric_description: str = "",
        instruction_override: str | None = None,
    ) -> SessionEvidence:
        started = time.monotonic()
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        known_ids = {c.id for c in criteria}

        async with self._open_session(target, artifacts_dir) as session:
            extra_log_lines: list[str] = []
            timeline: list[StepRecord] = []

            def _record(
                tool: str,
                summary: str,
                *,
                events: list[str] | None = None,
                screenshot_path: Path | None = None,
                criterion_id: str | None = None,
            ) -> None:
                timeline.append(
                    StepRecord(
                        step=len(timeline),
                        tool=tool,
                        summary=summary,
                        events=list(events or []),
                        screenshot_path=str(screenshot_path)
                        if screenshot_path
                        else None,
                        criterion_id=criterion_id,
                    )
                )

            async def computer(actions: list[ComputerToolAction]) -> ToolReturn:
                """Perform mouse, keyboard, wait, screenshot, or zoom actions on the screen."""
                outcome = await session.execute(actions)
                step_events = list(outcome.events)
                if outcome.error:
                    step_events.append(f"error: {outcome.error}")
                _record(
                    "computer",
                    outcome.summary,
                    events=step_events,
                    screenshot_path=outcome.screenshot_path,
                )
                content: list[str | BinaryImage] = [outcome.summary]
                for note, img_bytes in outcome.extra_images:
                    content.append(note)
                    content.append(BinaryImage(data=img_bytes, media_type="image/png"))
                content.append(
                    BinaryImage(data=outcome.screenshot_png, media_type="image/png")
                )
                meta: ComputerResult = {"performed": outcome.performed}
                if outcome.error is not None:
                    meta["error"] = outcome.error
                return ToolReturn(return_value=content, metadata=meta)

            async def save_shot(criterion_id: str, label: str) -> ToolReturn:
                """Save a named screenshot as visual evidence for a specific criterion."""
                if criterion_id in known_ids:
                    cid = criterion_id
                elif len(criteria) == 1:
                    cid = criteria[0].id
                else:
                    valid = ", ".join(sorted(known_ids))
                    return ToolReturn(
                        return_value=(
                            f"Unknown criterion_id {criterion_id!r}. "
                            f"Use one of: {valid}."
                        )
                    )
                png, path = await session.save_named_shot(cid, label)
                _record(
                    "save_shot",
                    f"saved named shot {path.name}",
                    screenshot_path=path,
                    criterion_id=cid,
                )
                return ToolReturn(
                    return_value=f"Saved evidence shot {path.name} for criterion {cid}.",
                    content=[BinaryImage(data=png, media_type="image/png")],
                )

            tools: list[Tool[Any]] = [
                Tool(
                    computer,
                    name="computer",
                    takes_ctx=False,
                    tool_kind=COMPUTER_KIND,
                    sequential=True,
                ),
                Tool(save_shot, name="save_shot", takes_ctx=False, sequential=True),
            ]

            if isinstance(session, BrowserSession):

                async def reload() -> ToolReturn:
                    """Perform a full browser reload to check backend persistence."""
                    try:
                        png, shot_path, events = await session.reload()
                        note = "Reloaded page."
                        if events:
                            note += " Events: " + "; ".join(events)
                        _record(
                            "reload",
                            "reloaded page",
                            events=events,
                            screenshot_path=shot_path,
                        )
                    except PlaywrightError as exc:
                        png, shot_path = await session.screenshot("reload_error")
                        note = f"Reload failed ({exc}). Inspect screenshot."
                        _record(
                            "reload",
                            "reload failed",
                            events=[f"playwright_error: {exc}"],
                            screenshot_path=shot_path,
                        )
                    return ToolReturn(
                        return_value=note,
                        content=[BinaryImage(data=png, media_type="image/png")],
                    )

                async def navigate(url: str) -> ToolReturn:
                    """Navigate the browser to a URL."""
                    try:
                        png, shot_path, events = await session.navigate(url)
                        note = f"Navigated to {url}."
                        if events:
                            note += " Events: " + "; ".join(events)
                        _record(
                            "navigate",
                            f"navigated to {url}",
                            events=events,
                            screenshot_path=shot_path,
                        )
                    except PlaywrightError as exc:
                        png, shot_path = await session.screenshot("navigate_error")
                        note = (
                            f"Navigate to {url!r} failed ({exc}). Inspect screenshot."
                        )
                        _record(
                            "navigate",
                            f"navigate to {url} failed",
                            events=[f"playwright_error: {exc}"],
                            screenshot_path=shot_path,
                        )
                    return ToolReturn(
                        return_value=note,
                        content=[BinaryImage(data=png, media_type="image/png")],
                    )

                async def upload_file(selector: str, file_path: str) -> ToolReturn:
                    """Attach a local file to a file input matching a CSS selector."""
                    try:
                        png, shot_path, events = await session.upload_file(
                            selector, file_path
                        )
                        note = f"Uploaded {file_path} to {selector}."
                        if events:
                            note += " Events: " + "; ".join(events)
                        _record(
                            "upload_file",
                            f"uploaded {file_path} to {selector}",
                            events=events,
                            screenshot_path=shot_path,
                        )
                    except PlaywrightError as exc:
                        png, shot_path = await session.screenshot("upload_error")
                        note = f"Upload failed ({exc}). Inspect screenshot."
                        _record(
                            "upload_file",
                            f"upload to {selector} failed",
                            events=[f"playwright_error: {exc}"],
                            screenshot_path=shot_path,
                        )
                    return ToolReturn(
                        return_value=note,
                        content=[BinaryImage(data=png, media_type="image/png")],
                    )

                tools.extend(
                    [
                        Tool(reload, name="reload", takes_ctx=False, sequential=True),
                        Tool(
                            navigate, name="navigate", takes_ctx=False, sequential=True
                        ),
                        Tool(
                            upload_file,
                            name="upload_file",
                            takes_ctx=False,
                            sequential=True,
                        ),
                    ]
                )

            if self.bash_policy.enabled:

                async def bash(command: str, timeout_s: float = 30.0) -> str:
                    """Run a shell command in the verification environment."""
                    res = await run_guarded_bash(
                        command, self.bash_policy, timeout_s=timeout_s
                    )
                    obs = res.format_observation()
                    extra_log_lines.append(
                        json.dumps(
                            {
                                "action": "bash",
                                "command": command[:400],
                                "rc": res.return_code,
                            }
                        )
                    )
                    _record(
                        "bash",
                        f"cmd={command[:200]!r} rc={res.return_code}",
                        events=["refused"] if res.refused else [],
                    )
                    return obs

                tools.append(Tool(bash, name="bash", takes_ctx=False, sequential=True))

            keep_n = self.keep_last_screenshots

            def _prune(messages: list[ModelMessage]) -> list[ModelMessage]:
                return prune_screenshot_history(messages, keep_last=keep_n)

            agent = Agent(
                model=self._model,
                system_prompt=self.system_prompt,
                tools=tools,
                capabilities=[
                    NativeTool(ComputerTool(display_size=session.size, optional=True)),
                    ProcessHistory(_prune),
                    RetryOnModelErrors(
                        max_attempts=self.model_retries,
                        initial_delay=2.0,
                        max_delay=60.0,
                    ),
                    Caching(),
                ],
            )

            initial_png, initial_path = await session.screenshot("initial")
            _record(
                "initial",
                "initial screen before explorer actions",
                screenshot_path=initial_path,
            )
            prompt_text = instruction_override or format_session_instruction(
                criteria,
                rubric_description=rubric_description,
                max_turns=max_turns,
            )

            hit_turn_limit = False
            report_text = ""
            all_messages: list[ModelMessage] = []
            token_usage: TokenUsage | None = None
            try:
                result = await agent.run(
                    [
                        prompt_text,
                        BinaryImage(data=initial_png, media_type="image/png"),
                    ],
                    usage_limits=UsageLimits(request_limit=max_turns),
                )
                report_text = str(result.output)
                all_messages = result.all_messages()
                run_usage = result.usage
                token_usage = TokenUsage(
                    input_tokens=run_usage.input_tokens or 0,
                    output_tokens=run_usage.output_tokens or 0,
                    cache_read_tokens=run_usage.cache_read_tokens or 0,
                )
            except UsageLimitExceeded:
                hit_turn_limit = True
                report_text = (
                    f"(explorer reached max_turns={max_turns} before finishing)"
                )

            resolved = _resolved_model_name(all_messages, self.model)
            traj_path: str | None = None
            if all_messages:
                tp = write_atif_trajectory(
                    all_messages,
                    artifacts_dir / "trajectory.json",
                    agent_name=f"cua-{self.name}",
                    model_name=resolved,
                    early_termination_reason="max_turns_reached"
                    if hit_turn_limit
                    else "task_complete",
                )
                traj_path = str(tp)

            action_log = session.format_action_log()
            if extra_log_lines:
                action_log = (action_log + "\n" + "\n".join(extra_log_lines)).strip()

            evidence = SessionEvidence(
                session_id=session_id,
                criterion_ids=[c.id for c in criteria],
                report=report_text,
                action_log=action_log,
                timeline=timeline,
                screenshots=[str(p) for p in session.screenshot_paths],
                named_shots={
                    cid: [str(p) for p in paths]
                    for cid, paths in session.named_shots.items()
                },
                steps=session.step_count,
                latency_s=round(time.monotonic() - started, 2),
                hit_turn_limit=hit_turn_limit,
                model_resolved=resolved,
                usage=token_usage,
                trajectory_path=traj_path,
                artifacts_dir=str(artifacts_dir),
            )
            (artifacts_dir / "evidence.json").write_text(
                evidence.model_dump_json(indent=2) + "\n",
                encoding="utf-8",
            )
            return evidence
