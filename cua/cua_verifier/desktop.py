"""X11 desktop session implementing ComputerSession for native Linux GUI applications."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from typing import Any, Self

from pydantic_ai.computer_use import (
    Click,
    ComputerToolAction,
    CursorPosition,
    Drag,
    HoldKeys,
    MouseDown,
    MouseMove,
    MouseUp,
    PressKeys,
    Screenshot,
    Scroll,
    TypeText,
    Wait,
    Zoom,
)

from cua_verifier.session import (
    BatchActionResult,
    SessionDeadError,
    clean_subprocess_env,
    crop_zoom,
    format_action_entries,
    sanitize_slug,
)

CommandRunner = Callable[
    [list[str], dict[str, str], float], Awaitable[tuple[int, bytes, bytes]]
]

_X11_KEY_MAP: dict[str, str] = {
    "ctrl": "Control_L",
    "shift": "Shift_L",
    "alt": "Alt_L",
    "super": "Super_L",
    "enter": "Return",
    "escape": "Escape",
    "tab": "Tab",
    "backspace": "BackSpace",
    "delete": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pagedown": "Next",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "space": "space",
    " ": "space",
    "capslock": "Caps_Lock",
    "numlock": "Num_Lock",
    "scrolllock": "Scroll_Lock",
    "pause": "Pause",
    "printscreen": "Print",
    "menu": "Menu",
    "/": "slash",
    "\\": "backslash",
    "+": "plus",
    "-": "minus",
    "=": "equal",
    ".": "period",
    ",": "comma",
    ";": "semicolon",
    ":": "colon",
    "'": "apostrophe",
    '"': "quotedbl",
    "`": "grave",
    "~": "asciitilde",
    "[": "bracketleft",
    "]": "bracketright",
    "{": "braceleft",
    "}": "braceright",
    "|": "bar",
    "!": "exclam",
    "@": "at",
    "#": "numbersign",
    "$": "dollar",
    "%": "percent",
    "^": "asciicircum",
    "&": "ampersand",
    "*": "asterisk",
    "(": "parenleft",
    ")": "parenright",
    "_": "underscore",
    "<": "less",
    ">": "greater",
    "?": "question",
}
for _fn in range(1, 13):
    _X11_KEY_MAP[f"f{_fn}"] = f"F{_fn}"

_MOUSE_BUTTON_NUM: dict[str, str] = {"left": "1", "middle": "2", "right": "3"}
_SCROLL_BUTTON_NUM: dict[str, str] = {"up": "4", "down": "5", "left": "6", "right": "7"}


def _x11_key(key: str) -> str:
    return _X11_KEY_MAP.get(key, _X11_KEY_MAP.get(key.lower(), key))


async def _default_runner(
    args: list[str],
    env: dict[str, str],
    timeout_s: float,
) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode if proc.returncode is not None else -1, stdout, stderr


class DesktopActionError(RuntimeError):
    """Recoverable xdotool/input error surfaced back to the model."""


class DesktopSession:
    """Drives any native Linux GUI on an X11 DISPLAY via xdotool + ImageMagick/scrot."""

    def __init__(
        self,
        display: str,
        artifacts_dir: Path,
        *,
        width: int = 1280,
        height: int = 800,
        action_timeout_s: float = 15.0,
        screenshot_tool: str | None = None,
        runner: CommandRunner | None = None,
        check_socket: bool = True,
    ) -> None:
        self.display = display
        self.artifacts_dir = artifacts_dir
        self.width = width
        self.height = height
        self.action_timeout_s = action_timeout_s
        self._screenshot_tool = screenshot_tool
        self._runner: CommandRunner = runner or _default_runner
        self._check_socket = check_socket and runner is None

        self._lock = asyncio.Lock()
        self._step: int = 0
        self._cursor: tuple[int, int] = (width // 2, height // 2)
        self._screenshot_paths: list[Path] = []
        self._named_shots: dict[str, list[Path]] = {}
        self._action_entries: list[dict[str, Any]] = []
        self._env: dict[str, str] = {}

    @property
    def size(self) -> tuple[int, int]:
        return (self.width, self.height)

    @property
    def step_count(self) -> int:
        return self._step

    @property
    def screenshot_paths(self) -> list[Path]:
        return list(self._screenshot_paths)

    @property
    def named_shots(self) -> dict[str, list[Path]]:
        return {k: list(v) for k, v in self._named_shots.items()}

    async def __aenter__(self) -> Self:
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self._env = clean_subprocess_env({"DISPLAY": self.display})
        if self._screenshot_tool is None:
            if shutil.which("import"):
                self._screenshot_tool = "import"
            elif shutil.which("scrot"):
                self._screenshot_tool = "scrot"
            else:
                self._screenshot_tool = "import"
        self._ensure_display_alive()
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def _ensure_display_alive(self) -> None:
        if not self._check_socket:
            return
        num = self.display.lstrip(":").split(".")[0]
        sock = Path(f"/tmp/.X11-unix/X{num}")
        if not sock.exists():
            raise SessionDeadError(
                f"X11 display {self.display} is not alive ({sock} missing)"
            )

    async def _xdo(self, *args: str, extra_timeout_s: float = 0.0) -> str:
        """Run one xdotool command. `extra_timeout_s` is added to the action timeout for input
        whose duration grows with its size (typed text, repeated keys, clicks and scrolls)."""
        self._ensure_display_alive()
        limit = self.action_timeout_s + max(0.0, extra_timeout_s)
        try:
            rc, stdout, stderr = await self._runner(
                ["xdotool", *args], self._env, limit
            )
        except TimeoutError as exc:
            # One stalled input command is the model's to see and work around, like any other
            # failed action; it must not end the session.
            raise DesktopActionError(
                f"xdotool {' '.join(args)[:200]} timed out after {limit:.0f}s"
            ) from exc
        if rc != 0:
            err = (stderr or stdout).decode("utf-8", errors="replace").strip()
            raise DesktopActionError(f"xdotool {' '.join(args)} exited {rc}: {err}")
        return stdout.decode("utf-8", errors="replace").strip()

    async def _move_pointer(self, x: int, y: int) -> None:
        # No `--sync`: it waits for the pointer to leave its old position, so a move to where the
        # pointer already is blocks for about 15 s (xdotool polls 500 times). Each xdotool call
        # closes its connection before returning, so the next command still arrives after the move.
        await self._xdo("mousemove", str(x), str(y))

    async def _grab_screen_png(self) -> bytes:
        self._ensure_display_alive()
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            if self._screenshot_tool == "scrot":
                cmd = ["scrot", "-o", str(tmp_path)]
            else:
                cmd = ["import", "-window", "root", str(tmp_path)]
            rc, stdout, stderr = await self._runner(
                cmd, self._env, self.action_timeout_s
            )
            if rc != 0 or not tmp_path.is_file() or tmp_path.stat().st_size == 0:
                detail = (stderr or stdout).decode("utf-8", errors="replace").strip()
                raise SessionDeadError(
                    f"Desktop screenshot ({cmd[0]}) failed (rc={rc}): {detail}"
                )
            return tmp_path.read_bytes()
        finally:
            tmp_path.unlink(missing_ok=True)

    def _record_entry(self, entry: dict[str, Any]) -> None:
        self._action_entries.append(entry)
        log_path = self.artifacts_dir / "actions.jsonl"
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    async def _capture(
        self, action_label: str, meta: dict[str, Any] | None = None
    ) -> tuple[bytes, Path]:
        self._step += 1
        slug = sanitize_slug(action_label)
        shot_path = self.artifacts_dir / f"step_{self._step:02d}_{slug}.png"
        png = await self._grab_screen_png()
        shot_path.write_bytes(png)
        self._screenshot_paths.append(shot_path)
        self._record_entry(
            {
                "step": self._step,
                "action": action_label,
                "screenshot": shot_path.name,
                **(meta or {}),
            }
        )
        return png, shot_path

    async def screenshot(self, label: str = "screenshot") -> tuple[bytes, Path]:
        async with self._lock:
            return await self._capture(label)

    async def save_named_shot(
        self, criterion_id: str, label: str
    ) -> tuple[bytes, Path]:
        async with self._lock:
            shots_dir = self.artifacts_dir / "shots"
            shots_dir.mkdir(parents=True, exist_ok=True)
            base = f"{sanitize_slug(criterion_id)}-{sanitize_slug(label)}"
            shot_path = shots_dir / f"{base}.png"
            idx = 2
            while shot_path.exists():
                shot_path = shots_dir / f"{base}-{idx}.png"
                idx += 1
            png = await self._grab_screen_png()
            shot_path.write_bytes(png)
            self._named_shots.setdefault(criterion_id, []).append(shot_path)
            self._record_entry(
                {
                    "step": self._step,
                    "action": "save_shot",
                    "criterion_id": criterion_id,
                    "label": label,
                    "screenshot": str(shot_path.relative_to(self.artifacts_dir)),
                }
            )
            return png, shot_path

    @staticmethod
    def _wrap_modifiers(modifiers: tuple[str, ...], inner: list[str]) -> list[str]:
        if not modifiers:
            return inner
        keys = [_x11_key(m) for m in modifiers]
        argv: list[str] = []
        for k in keys:
            argv.extend(("keydown", k))
        argv.extend(inner)
        for k in reversed(keys):
            argv.extend(("keyup", k))
        return argv

    async def _run_single(
        self,
        action: ComputerToolAction,
        notes: list[str],
        extra_images: list[tuple[str, bytes]],
    ) -> None:
        if isinstance(action, Click):
            btn = _MOUSE_BUTTON_NUM[action.button]
            argv: list[str] = []
            if action.x is not None and action.y is not None:
                self._cursor = (action.x, action.y)
                argv.extend(("mousemove", str(action.x), str(action.y)))
            argv.extend(
                self._wrap_modifiers(
                    action.modifiers,
                    ["click", "--repeat", str(action.count), "--delay", "50", btn],
                )
            )
            await self._xdo(*argv, extra_timeout_s=action.count * 0.1)
            notes.append(
                f"click({self._cursor[0]}, {self._cursor[1]}, button={action.button}, count={action.count})"
            )

        elif isinstance(action, MouseMove):
            self._cursor = (action.x, action.y)
            await self._move_pointer(action.x, action.y)
            notes.append(f"mouse_move({action.x}, {action.y})")

        elif isinstance(action, Drag):
            start = action.path[0]
            inner: list[str] = ["mousedown", "1"]
            for pt in action.path[1:]:
                inner.extend(("mousemove", str(pt.x), str(pt.y)))
            inner.extend(("mouseup", "1"))
            argv = [
                "mousemove",
                str(start.x),
                str(start.y),
                *self._wrap_modifiers(action.modifiers, inner),
            ]
            await self._xdo(*argv)
            self._cursor = (action.path[-1].x, action.path[-1].y)
            notes.append(f"drag({len(action.path)} points -> {self._cursor})")

        elif isinstance(action, MouseDown):
            await self._xdo("mousedown", _MOUSE_BUTTON_NUM[action.button])
            notes.append(f"mouse_down({action.button})")

        elif isinstance(action, MouseUp):
            await self._xdo("mouseup", _MOUSE_BUTTON_NUM[action.button])
            notes.append(f"mouse_up({action.button})")

        elif isinstance(action, Scroll):
            btn = _SCROLL_BUTTON_NUM[action.direction]
            argv = []
            if action.x is not None and action.y is not None:
                self._cursor = (action.x, action.y)
                argv.extend(("mousemove", str(action.x), str(action.y)))
            argv.extend(
                self._wrap_modifiers(
                    action.modifiers,
                    ["click", "--repeat", str(action.amount), "--delay", "40", btn],
                )
            )
            await self._xdo(*argv, extra_timeout_s=action.amount * 0.08)
            notes.append(f"scroll({action.direction}, amount={action.amount})")

        elif isinstance(action, TypeText):
            await self._xdo(
                "type",
                "--clearmodifiers",
                "--delay",
                "20",
                "--",
                action.text,
                extra_timeout_s=len(action.text) * 0.05,
            )
            notes.append(f"type_text({action.text!r})")

        elif isinstance(action, PressKeys):
            combo = "+".join(_x11_key(k) for k in action.keys)
            await self._xdo(
                "key",
                "--clearmodifiers",
                "--repeat",
                str(action.repeat),
                "--delay",
                "50",
                combo,
                extra_timeout_s=action.repeat * 0.1,
            )
            notes.append(f"press_keys({list(action.keys)}, repeat={action.repeat})")

        elif isinstance(action, HoldKeys):
            keys = [_x11_key(k) for k in action.keys]
            pressed: list[str] = []
            try:
                for k in keys:
                    await self._xdo("keydown", k)
                    pressed.append(k)
                await asyncio.sleep(min(action.seconds, 10.0))
            finally:
                for k in reversed(pressed):
                    with suppress(DesktopActionError):
                        await self._xdo("keyup", k)
            notes.append(f"hold_keys({list(action.keys)}, {action.seconds}s)")

        elif isinstance(action, Wait):
            await asyncio.sleep(min(action.seconds, 30.0))
            notes.append(f"wait({action.seconds}s)")

        elif isinstance(action, Screenshot):
            notes.append("screenshot()")

        elif isinstance(action, Zoom):
            raw_png = await self._grab_screen_png()
            zoomed = crop_zoom(raw_png, action.region, fit_size=self.size)
            extra_images.append(
                (
                    f"Zoomed region ({action.region.left},{action.region.top})-({action.region.right},{action.region.bottom})",
                    zoomed,
                )
            )
            notes.append(f"zoom({action.region})")

        elif isinstance(action, CursorPosition):
            out = await self._xdo("getmouselocation", "--shell")
            parsed = dict(
                line.split("=", 1) for line in out.splitlines() if "=" in line
            )
            if "X" in parsed and "Y" in parsed:
                self._cursor = (int(parsed["X"]), int(parsed["Y"]))
            notes.append(f"cursor_position=({self._cursor[0]}, {self._cursor[1]})")

        else:
            raise TypeError(f"Unsupported computer action: {action!r}")

    async def execute(self, actions: list[ComputerToolAction]) -> BatchActionResult:
        async with self._lock:
            notes: list[str] = []
            extra_images: list[tuple[str, bytes]] = []
            performed = 0
            error: str | None = None

            for action in actions:
                try:
                    await self._run_single(action, notes, extra_images)
                    performed += 1
                except DesktopActionError as exc:
                    error = f"{action.type} failed: {exc}"
                    notes.append(f"ERROR: {error}")
                    break

            label = actions[0].type if len(actions) == 1 else f"batch_{len(actions)}"
            png, path = await self._capture(
                label,
                {
                    "actions": [a.type for a in actions],
                    "performed": performed,
                    "error": error,
                },
            )
            return BatchActionResult(
                summary="; ".join(notes) or "OK",
                screenshot_png=png,
                screenshot_path=path,
                performed=performed,
                error=error,
                extra_images=extra_images,
            )

    def format_action_log(self, max_chars: int = 120_000) -> str:
        return format_action_entries(self._action_entries, max_chars=max_chars)
