"""Playwright Chromium session implementing ComputerSession for web targets."""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

if TYPE_CHECKING:
    from playwright.async_api import (
        Browser,
        BrowserContext,
        ConsoleMessage,
        Dialog,
        Page,
        Playwright,
        Response,
    )

try:
    from playwright.async_api import Error as PlaywrightError
except ImportError:  # pragma: no cover - desktop-only installs

    class PlaywrightError(Exception):  # type: ignore[no-redef]
        """Fallback when playwright is not installed."""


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
    crop_zoom,
    format_action_entries,
    sanitize_slug,
)

_KEY_MAP: dict[str, str] = {
    "ctrl": "Control",
    "shift": "Shift",
    "alt": "Alt",
    "super": "Meta",
    "enter": "Enter",
    "escape": "Escape",
    "tab": "Tab",
    "backspace": "Backspace",
    "delete": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "pagedown": "PageDown",
    "up": "ArrowUp",
    "down": "ArrowDown",
    "left": "ArrowLeft",
    "right": "ArrowRight",
    "space": " ",
    "capslock": "CapsLock",
    "numlock": "NumLock",
    "scrolllock": "ScrollLock",
    "pause": "Pause",
    "printscreen": "PrintScreen",
    "menu": "ContextMenu",
}
for _fn in range(1, 13):
    _KEY_MAP[f"f{_fn}"] = f"F{_fn}"


def _playwright_key(key: str) -> str:
    return _KEY_MAP.get(key.lower(), key)


class BrowserSession:
    """Isolated Playwright Chromium session at a fixed viewport with dialog and error capture."""

    def __init__(
        self,
        url: str,
        artifacts_dir: Path,
        *,
        width: int = 1280,
        height: int = 800,
        headless: bool = True,
        action_timeout_ms: int = 20_000,
    ) -> None:
        self.url = url
        self.artifacts_dir = artifacts_dir
        self.width = width
        self.height = height
        self.headless = headless
        self.action_timeout_ms = action_timeout_ms

        self._lock = asyncio.Lock()
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._step: int = 0
        self._cursor: tuple[int, int] = (width // 2, height // 2)
        self._screenshot_paths: list[Path] = []
        self._named_shots: dict[str, list[Path]] = {}
        self._action_entries: list[dict[str, Any]] = []
        self._pending_events: list[str] = []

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

    async def _settle_page(self, page: Page) -> None:
        try:
            await page.wait_for_load_state("networkidle", timeout=2000)
        except PlaywrightError:
            pass

    async def __aenter__(self) -> Self:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Web targets require Playwright: install 'cua-verifier[web]' "
                "and run 'playwright install chromium'."
            ) from exc
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._pw = await async_playwright().start()
            launch_args = (
                ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"]
                if sys.platform.startswith("linux")
                else []
            )
            self._browser = await self._pw.chromium.launch(
                headless=self.headless, args=launch_args
            )
            self._context = await self._browser.new_context(
                viewport={"width": self.width, "height": self.height}
            )
            self._context.on("page", self._on_new_page)
            self._page = await self._context.new_page()
            self._page.set_default_timeout(self.action_timeout_ms)
            self._attach_listeners(self._page)
            await self._page.goto(self.url, wait_until="load")
            await self._settle_page(self._page)
            return self
        except BaseException:
            await self.__aexit__()
            raise

    async def __aexit__(self, *_: object) -> None:
        for attr, method in (
            ("_context", "close"),
            ("_browser", "close"),
            ("_pw", "stop"),
        ):
            obj = getattr(self, attr)
            setattr(self, attr, None)
            if obj is not None:
                with suppress(Exception):
                    await getattr(obj, method)()
        self._page = None

    def _on_new_page(self, page: Page) -> None:
        page.set_default_timeout(self.action_timeout_ms)
        self._attach_listeners(page)
        self._page = page
        self._pending_events.append(f"new_tab: {page.url or '(loading)'}")

    def _attach_listeners(self, page: Page) -> None:
        async def _on_dialog(dialog: Dialog) -> None:
            self._pending_events.append(f"dialog({dialog.type}): {dialog.message}")
            try:
                await dialog.accept()
            except PlaywrightError:
                pass

        def _on_console(msg: ConsoleMessage) -> None:
            if msg.type == "error":
                self._pending_events.append(f"console.error: {msg.text[:300]}")

        def _on_pageerror(exc: Exception) -> None:
            self._pending_events.append(f"pageerror: {str(exc)[:300]}")

        def _on_response(resp: Response) -> None:
            if resp.status >= 500:
                self._pending_events.append(f"http_{resp.status}: {resp.url}")

        page.on("dialog", lambda d: asyncio.create_task(_on_dialog(d)))
        page.on("console", _on_console)
        page.on("pageerror", _on_pageerror)
        page.on("response", _on_response)

    def _drain_events(self) -> list[str]:
        events = self._pending_events
        self._pending_events = []
        return events

    def _require_page(self) -> Page:
        if self._page is not None and not self._page.is_closed():
            return self._page
        if self._context is not None:
            open_pages = [p for p in self._context.pages if not p.is_closed()]
            if open_pages:
                self._page = open_pages[-1]
                return self._page
        raise SessionDeadError("BrowserSession page is closed or not started")

    def _record_entry(self, entry: dict[str, Any]) -> None:
        self._action_entries.append(entry)
        log_path = self.artifacts_dir / "actions.jsonl"
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    async def _capture(
        self, action_label: str, meta: dict[str, Any] | None = None
    ) -> tuple[bytes, Path]:
        page = self._require_page()
        self._step += 1
        slug = sanitize_slug(action_label)
        shot_path = self.artifacts_dir / f"step_{self._step:02d}_{slug}.png"
        try:
            png = await page.screenshot(type="png", animations="disabled")
        except PlaywrightError as exc:
            raise SessionDeadError(f"Browser screenshot failed: {exc}") from exc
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
            page = self._require_page()
            shots_dir = self.artifacts_dir / "shots"
            shots_dir.mkdir(parents=True, exist_ok=True)
            base = f"{sanitize_slug(criterion_id)}-{sanitize_slug(label)}"
            shot_path = shots_dir / f"{base}.png"
            idx = 2
            while shot_path.exists():
                shot_path = shots_dir / f"{base}-{idx}.png"
                idx += 1
            try:
                png = await page.screenshot(type="png", animations="disabled")
            except PlaywrightError as exc:
                raise SessionDeadError(f"Browser screenshot failed: {exc}") from exc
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

    async def navigate(self, url: str) -> tuple[bytes, Path, list[str]]:
        async with self._lock:
            page = self._require_page()
            await page.goto(url, wait_until="load")
            await self._settle_page(page)
            events = self._drain_events()
            png, path = await self._capture("navigate", {"url": url, "events": events})
            return png, path, events

    async def reload(self) -> tuple[bytes, Path, list[str]]:
        async with self._lock:
            page = self._require_page()
            await page.reload(wait_until="load")
            await self._settle_page(page)
            events = self._drain_events()
            png, path = await self._capture("reload", {"events": events})
            return png, path, events

    async def upload_file(
        self, selector: str, file_path: str
    ) -> tuple[bytes, Path, list[str]]:
        async with self._lock:
            page = self._require_page()
            await page.set_input_files(selector, file_path)
            await page.wait_for_timeout(150)
            events = self._drain_events()
            png, path = await self._capture(
                "upload_file",
                {"selector": selector, "file_path": file_path, "events": events},
            )
            return png, path, events

    async def _with_modifiers(self, modifiers: tuple[str, ...], coro: Any) -> None:
        page = self._require_page()
        pressed = [_playwright_key(m) for m in modifiers]
        for key in pressed:
            await page.keyboard.down(key)
        try:
            await coro
        finally:
            for key in reversed(pressed):
                await page.keyboard.up(key)

    async def _run_single(
        self,
        action: ComputerToolAction,
        notes: list[str],
        extra_images: list[tuple[str, bytes]],
    ) -> None:
        page = self._require_page()

        if isinstance(action, Click):
            x = self._cursor[0] if action.x is None else action.x
            y = self._cursor[1] if action.y is None else action.y
            self._cursor = (x, y)
            await self._with_modifiers(
                action.modifiers,
                page.mouse.click(x, y, button=action.button, click_count=action.count),
            )
            await page.wait_for_timeout(120)
            notes.append(
                f"click({x}, {y}, button={action.button}, count={action.count})"
            )

        elif isinstance(action, MouseMove):
            self._cursor = (action.x, action.y)
            await page.mouse.move(action.x, action.y)
            notes.append(f"mouse_move({action.x}, {action.y})")

        elif isinstance(action, Drag):
            start = action.path[0]
            self._cursor = (start.x, start.y)

            async def _do_drag() -> None:
                await page.mouse.move(start.x, start.y)
                await page.mouse.down(button="left")
                for pt in action.path[1:]:
                    await page.mouse.move(pt.x, pt.y, steps=8)
                    self._cursor = (pt.x, pt.y)
                await page.mouse.up(button="left")

            await self._with_modifiers(action.modifiers, _do_drag())
            await page.wait_for_timeout(120)
            notes.append(f"drag({len(action.path)} points -> {self._cursor})")

        elif isinstance(action, MouseDown):
            await page.mouse.down(button=action.button)
            notes.append(f"mouse_down({action.button})")

        elif isinstance(action, MouseUp):
            await page.mouse.up(button=action.button)
            notes.append(f"mouse_up({action.button})")

        elif isinstance(action, Scroll):
            if action.x is not None and action.y is not None:
                self._cursor = (action.x, action.y)
                await page.mouse.move(action.x, action.y)
            step_px = action.amount * 100
            dx = (
                step_px
                if action.direction == "right"
                else (-step_px if action.direction == "left" else 0)
            )
            dy = (
                step_px
                if action.direction == "down"
                else (-step_px if action.direction == "up" else 0)
            )
            await self._with_modifiers(action.modifiers, page.mouse.wheel(dx, dy))
            await page.wait_for_timeout(120)
            notes.append(f"scroll({action.direction}, amount={action.amount})")

        elif isinstance(action, TypeText):
            await page.keyboard.type(action.text, delay=15)
            await page.wait_for_timeout(80)
            notes.append(f"type_text({action.text!r})")

        elif isinstance(action, PressKeys):
            combo = "+".join(_playwright_key(k) for k in action.keys)
            for _ in range(action.repeat):
                await page.keyboard.press(combo)
            await page.wait_for_timeout(100)
            notes.append(f"press_keys({list(action.keys)}, repeat={action.repeat})")

        elif isinstance(action, HoldKeys):
            keys = [_playwright_key(k) for k in action.keys]
            for k in keys:
                await page.keyboard.down(k)
            try:
                await asyncio.sleep(min(action.seconds, 10.0))
            finally:
                for k in reversed(keys):
                    await page.keyboard.up(k)
            notes.append(f"hold_keys({list(action.keys)}, {action.seconds}s)")

        elif isinstance(action, Wait):
            await asyncio.sleep(min(action.seconds, 30.0))
            notes.append(f"wait({action.seconds}s)")

        elif isinstance(action, Screenshot):
            notes.append("screenshot()")

        elif isinstance(action, Zoom):
            raw_png = await page.screenshot(type="png", animations="disabled")
            zoomed = crop_zoom(raw_png, action.region, fit_size=self.size)
            extra_images.append(
                (
                    f"Zoomed region ({action.region.left},{action.region.top})-({action.region.right},{action.region.bottom})",
                    zoomed,
                )
            )
            notes.append(f"zoom({action.region})")

        elif isinstance(action, CursorPosition):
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
                except PlaywrightError as exc:
                    error = f"{action.type} failed: {exc}"
                    notes.append(f"ERROR: {error}")
                    break

            events = self._drain_events()
            if events:
                notes.append("Browser events: " + "; ".join(events))

            label = actions[0].type if len(actions) == 1 else f"batch_{len(actions)}"
            png, path = await self._capture(
                label,
                {
                    "actions": [a.type for a in actions],
                    "performed": performed,
                    "error": error,
                    "events": events,
                },
            )
            return BatchActionResult(
                summary="; ".join(notes) or "OK",
                screenshot_png=png,
                screenshot_path=path,
                performed=performed,
                error=error,
                events=events,
                extra_images=extra_images,
            )

    def format_action_log(self, max_chars: int = 120_000) -> str:
        return format_action_entries(self._action_entries, max_chars=max_chars)
