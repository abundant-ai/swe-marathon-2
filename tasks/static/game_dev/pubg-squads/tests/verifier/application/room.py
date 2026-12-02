"""Run packaged clients on independent displays inside an isolated LAN."""

from __future__ import annotations

import json
import os
import pwd
import secrets
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from verifier.application.build import BOUNDARY_CHECK, logged_process, sandbox_command
from verifier.application.desktop import desktop
from verifier.application.media import Display
from verifier.application.replay_clock import replay_duration
from verifier.application.report_channel import collect_reports, report_socket
from verifier.application.sound import audio_server
from verifier.application.transport import SocketOwner, udp_sockets


class NativeRuntimeUnavailable(RuntimeError):
    """The verifier's own desktop failed before the submitted game was launched."""


@dataclass
class Client:
    """A seat created by the supervisor with a private display and process group."""

    name: str
    launch_id: str
    display: Display
    process: subprocess.Popen[bytes]
    audio_socket: Path
    probe_dir: Path
    observed_build: bool = False


def child_sockets(client: Client) -> tuple[SocketOwner, ...]:
    """Inspect UDP endpoints held by the actual descendants of one independent launch.

    Args:
        client: Child returned by the private game launcher.

    Returns:
        Kernel-owned endpoints still attributed to this live process tree.
    """
    if client.process.poll() is not None:
        return ()
    pending = [client.process.pid]
    visited = set()
    sockets = []
    while pending:
        pid = pending.pop()
        if pid in visited:
            continue
        visited.add(pid)
        tasks = Path("/proc", str(pid), "task")
        try:
            tids = tuple(tasks.iterdir())
        except FileNotFoundError:
            continue
        for tid in tids:
            try:
                pending.extend(int(n) for n in (tid / "children").read_text().split())
            except FileNotFoundError:
                pass
        sockets.extend(udp_sockets(pid))
    return tuple(sockets)


@lru_cache(maxsize=16)
def staged_players(project: Path) -> frozenset[Path]:
    """List staged Linux game executables that can identify themselves to the observer.

    Args:
        project: Frozen build output visible to the supervisor.

    Returns:
        Executable files from packaged game layouts. The public launcher selects the actual client.
    """
    candidates: set[Path] = set()
    staged = {
        path.parent
        for path in project.rglob("AssetRegistry.bin")
        if (path.parent / "Content").is_dir()
    }
    staged.update(
        folder.parent.parent
        for folder in project.rglob("Paks")
        if folder.parent.name == "Content"
        and (any(folder.glob("*.pak")) or any(folder.glob("*.utoc")))
    )
    for game in sorted(staged):
        game_binaries = game / "Binaries/Linux"
        for binaries in (game_binaries, game.parent / "Engine/Binaries/Linux"):
            if not binaries.is_dir():
                continue
            for executable in binaries.iterdir():
                # Project targets can have any name. The shared Engine directory also
                # contains bundled utilities, so identify its stock game/client targets.
                if binaries != game_binaries and not executable.name.startswith(
                    ("UnrealGame", "UnrealClient")
                ):
                    continue
                if "." in executable.name and (
                    ".so" in executable.suffixes
                    or executable.suffix in {".debug", ".sym"}
                ):
                    continue
                if (
                    not executable.resolve().is_relative_to(project.resolve())
                    or not executable.is_file()
                    or not os.access(executable, os.X_OK)
                ):
                    continue
                with executable.open("rb") as stream:
                    if stream.read(4) == b"\x7fELF":
                        candidates.add(executable.resolve())
    return frozenset(candidates)


@contextmanager
def play_client(
    project: Path,
    private: Path,
    slot: int,
    profile: Path,
    name: str,
    *,
    observe_engine: bool = False,
    width: int = 1280,
    height: int = 720,
) -> Iterator[Client]:
    """Launch a packaged game through the documented public play script.

    Args:
        project: Isolated result of the submitted build.
        private: Trusted capture directory outside the submission.
        slot: Unique supervisor seat, including the optional overflow client.
        profile: Seat-specific writable home, shared only with this player’s later launches.
        name: Stable public display name allocated to this player for the room.
        observe_engine: Enable the private engine measurement in the instrumented package.
        width: Actual width of the private screen.
        height: Actual height of the private screen.

    Yields:
        A live process handle and its authenticated X display.
    """
    if not 0 <= slot <= 40:
        raise ValueError(
            "An isolated room can test forty players and one additional connection"
        )
    with ExitStack() as stack:
        screen = stack.enter_context(desktop(name, 100 + slot, width, height, private))
        shared = Path(
            stack.enter_context(
                tempfile.TemporaryDirectory(dir="/var/tmp", prefix="squad-seat-")
            )
        )
        shared.chmod(0o711)
        cookie = shared / "display"
        shutil.copyfile(screen.authority, cookie)
        user = pwd.getpwnam("pubgplay")
        os.chown(cookie, user.pw_uid, user.pw_gid)
        cookie.chmod(0o400)
        measure_jump = (
            observe_engine and slot == 0 and private.name == "bodies.reach-room"
        )
        submitted = private / f"play-{slot}.replay"
        replay = None
        if submitted.is_file():
            replay = shared / "submitted.replay"
            shutil.copyfile(submitted, replay)
            replay.chmod(0o444)
        probes = shared / "probe"
        probes.mkdir(mode=0o700)
        endpoint = shared / "native.sock"
        listener = (
            stack.enter_context(report_socket(endpoint)) if observe_engine else None
        )
        sound = stack.enter_context(audio_server(shared))
        if slot == 0:
            probe = sandbox_command(
                "pubgplay",
                project,
                (
                    "bash",
                    "-c",
                    (
                        BOUNDARY_CHECK + "! test -w /app/pubg && "
                        "xdpyinfo >/dev/null && pactl info >/dev/null && "
                        "(vulkaninfo --summary || echo 'Vulkan inventory unavailable') && "
                        "vkcube --c 3 --suppress_popups"
                    ),
                ),
                display_number=screen.number,
                cookie=cookie,
                pulse_socket=sound,
            )
            with (private / "runtime-canary.log").open("ab") as log:
                for timeout in (45, 20):
                    try:
                        result = subprocess.run(
                            probe,
                            stdin=subprocess.DEVNULL,
                            stdout=log,
                            stderr=subprocess.STDOUT,
                            timeout=timeout,
                            check=False,
                        )
                    except subprocess.TimeoutExpired:
                        log.write(b"Timed out waiting for the native desktop check.\n")
                        log.flush()
                        continue
                    if result.returncode == 0:
                        break
                else:
                    raise NativeRuntimeUnavailable(
                        "The isolated desktop twice failed its private mount, X11, "
                        "audio or Vulkan check before starting the game."
                    )
        native = staged_players(project) if observe_engine else frozenset()
        controls = bool(native)
        # The game's launcher supplies maps, transports and startup settings. The
        # receiver separately checks the kernel identity of the reporting child.
        launcher = ("bash", "/app/pubg/play.sh")
        replay_options: tuple[str, ...] = ()
        if replay and controls:
            replay_options = ("-SquadReviewReplay",)
        elif replay:
            # The ordinary engine reads named local replays from its own Saved/Demos.
            launcher = (
                "bash",
                "-c",
                (
                    "mkdir -p /home/player/game-user/Saved/Demos && "
                    "cp /tmp/submitted.replay /home/player/game-user/Saved/Demos/Submitted.replay && "
                    'exec bash /app/pubg/play.sh "$@"'
                ),
                "play-replay",
            )
            replay_options = ("-ExecCmds=demoplay Submitted",)
            if replay_duration(replay) is None:
                replay_options += ("-ExitAfterReplay",)
        params = (
            *launcher,
            "-windowed",
            f"-ResX={width}",
            f"-ResY={height}",
            "-NoSplash",
            "-NoSteam",
            *(("-SquadPlayObserve=/tmp/squad-observer.sock",) if controls else ()),
            *(("-SquadMeasureJump",) if measure_jump and controls else ()),
            *replay_options,
            "-SaveToUserDir",
            "-UserDir=/home/player/game-user",
            f"-PlayerName={name}",
        )
        launch_id = secrets.token_hex(16)
        command = sandbox_command(
            "pubgplay",
            project,
            params,
            display_number=screen.number,
            cookie=cookie,
            pulse_socket=sound,
            report_endpoint=endpoint if controls else None,
            profile=profile,
            replay=replay,
        )
        transcript = private / f"client-{slot}-{launch_id}.log"
        launched = stack.enter_context(logged_process(command, transcript, 512 * 1024))
        if listener is not None and controls:
            stack.enter_context(
                collect_reports(listener, probes, launched.pid, user.pw_uid, native)
            )
        yield Client(name, launch_id, screen, launched, sound, probes, controls)


def save_event(root: Path, event: dict[str, object]) -> None:
    """Append one supervisor-observed event to its private JSON lines ledger.

    Args:
        root: Private directory outside all game mount namespaces.
        event: Actual input, capture, transport sample or process event.
    """
    with (root / "events.jsonl").open("a") as log:
        log.write(json.dumps(event, allow_nan=False, separators=(",", ":")) + "\n")
