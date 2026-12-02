"""Turn a recorded session (Harbor ATIF trajectory.json) into the text the judge reads."""

import json
from pathlib import Path

CALL_LIMIT = 6000
RESULT_LIMIT = 1200
TOTAL_LIMIT = 260_000


def clip(text: str, limit: int) -> str:
    """Shorten text to a limit, marking what was dropped.

    Args:
        text: Any string.
        limit: Most characters to keep.

    Returns:
        The text unchanged if short enough, else its head and tail with a cut marker between.
    """
    if len(text) <= limit:
        return text
    head = limit * 3 // 4
    return f"{text[:head]}\n[... {len(text) - limit} characters cut ...]\n{text[-(limit - head) :]}"


def step_text(number: int, step: dict, call_limit: int, result_limit: int) -> str:
    """Render the tool calls of one agent step and the start of their results.

    Called by render_session. The agent's prose and reasoning are left out on purpose: the
    judge rules on what was executed and written, not on what was said.

    Args:
        number: Position of the step in the session, starting at 1.
        step: One ATIF step.
        call_limit: Most characters of each tool call's arguments.
        result_limit: Most characters of each result.

    Returns:
        A block of text, or an empty string for a step without tool calls.
    """
    calls = step.get("tool_calls") or []
    if not calls:
        return ""
    results = {
        r.get("source_call_id"): str(r.get("content", ""))
        for r in ((step.get("observation") or {}).get("results") or [])
    }
    parts = []
    for call in calls:
        args = call.get("arguments")
        shown = (
            args
            if isinstance(args, str)
            else json.dumps(args, ensure_ascii=False, indent=1)
        )
        shown = shown.replace("\\n", "\n")
        parts.append(
            f"tool: {call.get('function_name')}\ninput:\n{clip(shown, call_limit)}"
        )
        result = results.get(call.get("tool_call_id"), "")
        if result:
            parts.append(f"output (start):\n{clip(result, result_limit)}")
    return f"### Step {number}\n" + "\n".join(parts)


def render_session(trajectory: dict) -> str:
    """Render every executed step of a session, shrinking results first if it is too long.

    Called by the audit before the judge. Pure.

    Args:
        trajectory: Parsed ATIF trajectory with a `steps` list.

    Returns:
        The session listing, at most about TOTAL_LIMIT characters.

    Raises:
        ValueError: The trajectory has no executed tool call at all.
    """
    steps = [s for s in trajectory.get("steps", []) if s.get("source") == "agent"]
    for call_limit, result_limit in (
        (CALL_LIMIT, RESULT_LIMIT),
        (4000, 400),
        (2500, 150),
        (1200, 80),
    ):
        blocks = [
            step_text(i, s, call_limit, result_limit) for i, s in enumerate(steps, 1)
        ]
        text = "\n\n".join(b for b in blocks if b)
        if len(text) <= TOTAL_LIMIT:
            break
    if not text:
        raise ValueError("the session has no executed tool call")
    return clip(text, TOTAL_LIMIT)


def load_trajectory(agent_logs: Path) -> dict | None:
    """Read the recorded session from the agent log directory.

    Args:
        agent_logs: Directory that holds trajectory.json when a session was recorded.

    Returns:
        The parsed trajectory, or None when there is no readable recording.
    """
    path = agent_logs / "trajectory.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("steps") else None
