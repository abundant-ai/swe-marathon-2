"""Target application description, multi-endpoint health checks, and clean-state resets."""

from __future__ import annotations

import asyncio
import time
from typing import Literal

import httpx
from pydantic import BaseModel, Field, model_validator


class TargetResetError(RuntimeError):
    """Raised when resetting the app or waiting for its health endpoints fails."""


class AppTarget(BaseModel):
    """Describes the running web or desktop application under verification."""

    kind: Literal["web", "desktop"] = "web"
    url: str | None = None
    display: str | None = None
    width: int = Field(default=1280, ge=320)
    height: int = Field(default=800, ge=240)
    health_url: str | None = None
    health_urls: list[str] = Field(default_factory=list)
    reset_cmd: str | list[str] | None = None
    health_timeout_s: float = Field(default=30.0, gt=0)

    @model_validator(mode="after")
    def _validate_target(self) -> AppTarget:
        if self.kind == "web" and not self.url:
            raise ValueError("Web AppTarget requires 'url'")
        if self.kind == "desktop" and not self.display:
            raise ValueError("Desktop AppTarget requires 'display' (e.g. ':1')")
        return self

    def all_health_urls(self) -> list[str]:
        urls = list(self.health_urls)
        if self.health_url and self.health_url not in urls:
            urls.insert(0, self.health_url)
        if not urls and self.kind == "web" and self.url:
            urls.append(self.url)
        return urls

    async def reset(self) -> None:
        """Run reset_cmd (if configured) and wait until all health URLs respond HTTP < 500."""
        if self.reset_cmd:
            if isinstance(self.reset_cmd, list):
                proc = await asyncio.create_subprocess_exec(
                    *self.reset_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            else:
                proc = await asyncio.create_subprocess_shell(
                    self.reset_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            stdout, stderr = await proc.communicate()
            if proc.returncode != 0:
                detail = (stderr or stdout).decode("utf-8", errors="replace").strip()
                raise TargetResetError(f"reset_cmd exited {proc.returncode}: {detail}")

        urls = self.all_health_urls()
        if urls:
            await self.wait_healthy(urls)

    async def wait_healthy(self, urls: list[str]) -> None:
        deadline = time.monotonic() + self.health_timeout_s
        pending = list(urls)
        last_err: str = "no response"

        async with httpx.AsyncClient(timeout=2.0, follow_redirects=True) as client:
            while pending and time.monotonic() < deadline:
                still_pending: list[str] = []
                for url in pending:
                    try:
                        resp = await client.get(url)
                        if resp.status_code >= 500:
                            last_err = f"{url} -> HTTP {resp.status_code}"
                            still_pending.append(url)
                    except httpx.HTTPError as exc:
                        last_err = f"{url} -> {exc}"
                        still_pending.append(url)
                pending = still_pending
                if pending:
                    await asyncio.sleep(0.25)

        if pending:
            raise TargetResetError(
                f"Target health check timed out after {self.health_timeout_s}s "
                f"for {pending} (last error: {last_err})"
            )
