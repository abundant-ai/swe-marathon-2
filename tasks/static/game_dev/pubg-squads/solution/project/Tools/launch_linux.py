"""Start the packaged Unreal client on the Vulkan device available to this desktop."""

from __future__ import annotations

import os
import re
import selectors
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import FrameType

READY = re.compile(
    rb"Game Engine Initialized|Bringing World .* up for play", re.IGNORECASE
)
UNSUPPORTED = re.compile(
    rb"Vulkan failed to (?:find|select|create|initialize)|cannot find a compatible Vulkan"
    rb"|unable to find a compatible Vulkan|required Vulkan feature level"
    rb"|does not support the required feature level|no compatible Vulkan"
    rb"|Failed to find all required Vulkan|VK_ERROR_FEATURE_NOT_PRESENT"
    rb"|Vulkan device creation failed|Vulkan device could not be created"
    rb"|could not find a compatible Vulkan device|No device for the rendering GPU found"
    rb"|EnumeratePhysicalDevices returned .VK_ERROR_INITIALIZATION_FAILED",
    re.IGNORECASE,
)


def profiles(
    arguments: list[str], environment: dict[str, str]
) -> Iterator[tuple[str, list[str], dict[str, str]]]:
    """Choose actual rendered profiles in order, respecting explicit user settings.

    Args:
        arguments: Original Unreal arguments, including any user-selected graphics profile.
        environment: The native client's existing device and display configuration.

    Yields:
        A descriptive name, additional Unreal options and the environment for one attempt.
    """
    yield "desktop Vulkan", [], environment
    explicit = {
        "-sm5",
        "-sm6",
        "-es31",
        "-featureleveles31",
        "-featurelevelsm5",
        "-featurelevelsm6",
    }
    if explicit.intersection(value.lower() for value in arguments):
        return
    yield "desktop Vulkan ES3.1", ["-FeatureLevelES31"], environment
    if "VK_DRIVER_FILES" in environment or "VK_ICD_FILENAMES" in environment:
        return
    if not (
        driver := next(
            iter(sorted(Path("/usr/share/vulkan/icd.d").glob("lvp_icd*.json"))), None
        )
    ):
        return
    software = environment.copy()
    for key in ("ENABLE_PRIMUS_LAYER", "PRIMUS_VK_RENDERID", "PRIMUS_VK_DISPLAYID"):
        software.pop(key, None)
    software.update(VK_ICD_FILENAMES=str(driver), VK_DRIVER_FILES=str(driver))
    software.setdefault("LP_NUM_THREADS", "2")
    yield "Mesa Vulkan ES3.1", ["-FeatureLevelES31"], software


def attempt(command: list[str], environment: dict[str, str]) -> tuple[int, bool]:
    """Forward the game's output and retry only an explicit graphics failure during startup.

    Args:
        command: Packaged game's ordinary entry point and its full argument list.
        environment: X11 desktop and Vulkan settings for this attempt.

    Returns:
        The game's exit code and whether its renderer rejected the selected profile.
    """
    with subprocess.Popen(
        command,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    ) as game:

        def forward(signum: int, frame: FrameType | None) -> None:
            """Stop the game and helpers when the caller closes this client.

            Args:
                signum: Signal delivered by the terminal or desktop supervisor.
                frame: Interrupted Python frame supplied by the signal module.
            """
            try:
                os.killpg(game.pid, signum)
            except ProcessLookupError:
                pass
            try:
                game.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            raise SystemExit(128 + signum)

        previous = {
            sig: signal.signal(sig, forward)
            for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
        }
        assert game.stdout is not None
        rejected = False
        rejected_device = False
        initializing = True
        tail = b""
        inspect_after = time.monotonic() + 1
        inspect_until = inspect_after + 90
        desktop = shutil.which("xdotool") if environment.get("DISPLAY") else None
        try:
            with selectors.DefaultSelector() as poll:
                poll.register(game.stdout, selectors.EVENT_READ)
                while True:
                    if poll.select(0.5):
                        block = os.read(game.stdout.fileno(), 65536)
                        if not block:
                            break
                        sys.stdout.buffer.write(block)
                        sys.stdout.buffer.flush()
                        if initializing:
                            sample = tail + block
                            rejected_device |= (
                                b"devices meet all the criteria" in sample
                            )
                            ready = READY.search(sample)
                            error = UNSUPPORTED.search(sample)
                            rejected = bool(
                                error and (not ready or error.start() < ready.start())
                            )
                            initializing = not ready
                            tail = sample[-512:]
                    now = time.monotonic()
                    if (
                        initializing
                        and desktop
                        and inspect_after <= now < inspect_until
                    ):
                        dialog = subprocess.run(
                            [
                                desktop,
                                "search",
                                "--onlyvisible",
                                "--name",
                                "^(Vulkan( |$)|Message$)"
                                if rejected_device
                                else "^(Vulkan( |$)|No Vulkan driver found!?$)",
                            ],
                            env=environment,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=3,
                            check=False,
                        )
                        rejected = rejected or dialog.returncode == 0
                        inspect_after = now + 1
                    if rejected:
                        break
            if rejected:
                print(
                    "The client reported an unsupported Vulkan profile before loading the world.",
                    flush=True,
                )
                try:
                    os.killpg(game.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            return game.wait(), rejected
        finally:
            if game.poll() is None:
                try:
                    os.killpg(game.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def launch(package: str, arguments: list[str]) -> int:
    """Launch one interactive game on the first accepted profile.

    Args:
        package: Normal shell launcher included by Unreal's Linux packager.
        arguments: User or desktop arguments passed to every genuine launch.

    Returns:
        The final process exit status, normalized for Unix shell callers.
    """
    code = 1
    for label, options, environment in profiles(arguments, dict(os.environ)):
        print(f"Starting BattleRoyale using {label}.", flush=True)
        code, rejected = attempt(
            [
                package,
                *arguments,
                "-vulkan",
                "-AllowCPUDevices",
                "-stdout",
                "-FullStdOutLogOutput",
                *options,
            ],
            environment,
        )
        if not rejected:
            return code if code >= 0 else 128 - code
    return code if code > 0 else 1


if __name__ == "__main__":
    sys.exit(launch(sys.argv[1], sys.argv[2:]))
