"""Operate and record real Linux game windows while a pair of players follows a demo route."""

from __future__ import annotations

import csv
import ctypes.util
import io
import math
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import BinaryIO

GLYPHS = str.maketrans(
    {"O": "0", "o": "0", "l": "1", "I": "1", "i": "1", "L": "1", "|": "1", "−": "-"}
)
DIGITS = r"[0-9OoIl|]"
COORDINATE = rf"[-−+]?(?:{DIGITS}{{1,3}}[.,]{DIGITS}|{DIGITS}{{2,4}})"
GRID = re.compile(
    rf"X\s*({COORDINATE})\s+[Y¥￥]\s*({COORDINATE})\s+H(?:eading)?\s*({DIGITS}{{1,3}})\b",
    re.IGNORECASE,
)


def grid_position(text: str) -> tuple[float, float, float] | None:
    """Read the reference map's two decimal coordinates and whole-degree heading.

    Args:
        text: One line of OCR from the native map. Numeric fields may contain
            glyphs that the displayed font renders like a zero or one.

    Returns:
        A position and heading if all three values are legible and inside the reference arena.
    """
    match = GRID.search(re.sub(r"[¥￥]\s*(?=Y)", "", text, flags=re.IGNORECASE))
    if match is None:
        return None
    east, north, bearing = (group.translate(GLYPHS) for group in match.groups())
    # The reference always prints one fractional digit. An omitted decimal mark
    # leaves the same signed number of decimetres, including near the origin.
    x, y = (int(re.sub(r"[.,]", "", value)) / 10 for value in (east, north))
    heading = float(bearing)
    return (
        (x, y, heading) if max(abs(x), abs(y)) <= 550 and 0 <= heading <= 360 else None
    )


OCR_SCALE = 3
Region = tuple[int, int, int, int]
ROOM_TITLE: Region = (25, 17, 285, 65)
HOST_BUTTON: Region = (457, 423, 157, 32)
JOIN_BUTTON: Region = (655, 423, 163, 32)
SQUAD_BUTTONS: Region = (45, 148, 470, 44)
READY_BUTTON: Region = (47, 543, 222, 67)
REMATCH_LABEL: Region = (970, 629, 140, 32)
GRID_READOUT: Region = (513, 642, 455, 44)
INTERACTION: Region = (496, 558, 293, 40)
BAG_TITLE: Region = (244, 146, 370, 61)
BAG_ITEMS: Region = (249, 214, 374, 320)
FIRST_STACK: Region = (252, 219, 375, 54)
CARRIED: Region = (677, 256, 358, 176)
ROCKET_RESERVE: Region = (681, 387, 116, 27)
CLOSE_BAG: Region = (812, 478, 203, 66)
ELIMINATION: Region = (386, 236, 510, 206)


def hud_text(words: list[str]) -> str:
    """Resolve visually identical glyphs in the game's known numbered labels.

    Args:
        words: OCR tokens from one line, in reading order.

    Returns:
        The original wording with numeric suffixes normalized only after known HUD labels.
    """
    return re.sub(
        r"\b(Ridge|Squad\s+|HP\s+|Replace\s+|Rockets\s+|M)([0-9OlIo|]{1,3})(?=\b)",
        lambda m: m[1] + m[2].translate(GLYPHS),
        re.sub(
            r"\b(M16|SCAR|AK-47|RPG)\.(?=\s)", r"\1", " ".join(words).lstrip(" |¦│")
        ),
    )


@dataclass(frozen=True)
class Line:
    """A line visible in the current game window and its centre in screen pixels."""

    text: str
    x: int
    y: int


@dataclass
class Player:
    """One independent Linux game process with its own keyboard, mouse, screen and home."""

    seat: int
    display: str
    env: dict[str, str]

    launch: Callable[[], None] | None = None

    def start(self) -> None:
        """Launch this independent game once, when its desktop is first needed."""
        if self.launch is not None:
            self.launch()
            self.launch = None

    def input(self, *args: str) -> None:
        """Send ordinary desktop input to this player's X server.

        Args:
            args: Literal xdotool keyboard or pointer operations.
        """
        self.start()
        if len(args) == 2 and args[0] == "key":
            # Let a 24 Hz game window observe both parts of a tap on separate frames.
            key = args[1]
            args = ("keydown", key, "sleep", ".12", "keyup", key)
        if len(args) == 2 and args[0] == "click":
            args = ("mousedown", args[1], "sleep", ".12", "mouseup", args[1])
        if len(args) == 5 and args[0] == "mousemove" and args[3] == "click":
            pointer = subprocess.run(
                ["xdotool", *args[:3], "getmouselocation", "--shell"],
                env=self.env,
                capture_output=True,
                text=True,
                check=True,
                timeout=4,
            )
            target = re.search(r"^WINDOW=([1-9][0-9]*)$", pointer.stdout, re.MULTILINE)
            button = args[-1]
            focus = ("windowfocus", target[1]) if target else ()
            args = (
                *focus,
                "sleep",
                ".08",
                "mousedown",
                button,
                "sleep",
                ".12",
                "mouseup",
                button,
            )
        subprocess.run(["xdotool", *args], env=self.env, check=True, timeout=15)

    def screenshot(self, destination: Path) -> None:
        """Save a full-resolution image of this player's current game window.

        Args:
            destination: PNG path for the unedited desktop capture.
        """
        self.start()
        destination.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "x11grab",
                "-draw_mouse",
                "0",
                "-video_size",
                "1280x720",
                "-i",
                self.display,
                "-frames:v",
                "1",
                "-threads",
                "1",
                str(destination),
            ],
            env=self.env,
            check=True,
            timeout=12,
        )

    def lines(
        self, *, enlarge: bool = False, region: Region | None = None
    ) -> list[Line]:
        """Read the current game view from its framebuffer.

        Args:
            enlarge: Magnify light text for a second reading when native OCR is unclear.
            region: Native screen rectangle (left, top, width, height) containing the visible label.

        Returns:
            The text and clickable locations which the player can see on screen.
        """
        self.start()
        origin_x, origin_y, width, height = region or (0, 0, 1280, 720)
        scale = (5 if region == ROCKET_RESERVE else OCR_SCALE) if enlarge else 1
        filters = (
            [
                "-filter_threads",
                "1",
                "-vf",
                f"scale=iw*{scale}:ih*{scale}:flags=lanczos,format=gray,negate",
            ]
            if enlarge
            else []
        )
        snap = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-f",
                "x11grab",
                "-draw_mouse",
                "0",
                "-video_size",
                f"{width}x{height}",
                "-i",
                f"{self.display}+{origin_x},{origin_y}",
                "-frames:v",
                "1",
                *filters,
                "-threads",
                "1",
                "-c:v",
                "png",
                "-f",
                "image2pipe",
                "-",
            ],
            env=self.env,
            stdout=subprocess.PIPE,
            check=True,
            timeout=12,
        )
        out = subprocess.run(
            [
                "tesseract",
                "stdin",
                "stdout",
                "--psm",
                "7"
                if region in (FIRST_STACK, INTERACTION, ROCKET_RESERVE, REMATCH_LABEL)
                or (region == GRID_READOUT and enlarge)
                else "11",
                "-l",
                "eng",
                "tsv",
            ],
            env=self.env,
            input=snap.stdout,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=15,
        )
        groups = defaultdict(list)
        for row in csv.DictReader(
            io.StringIO(out.stdout.decode()), delimiter="\t", quoting=csv.QUOTE_NONE
        ):
            if row["level"] == "5" and row["text"].strip():
                groups[(row["block_num"], row["par_num"], row["line_num"])].append(row)
        bands = list(groups.values())
        if region in (BAG_ITEMS, CARRIED, GRID_READOUT):
            # Tesseract often returns "RPG" and "loaded 0" as separate blocks on the same button.
            ordered = sorted(
                bands,
                key=lambda words: int(words[0]["top"]) + int(words[0]["height"]) / 2,
            )
            bands = []
            previous_y = float("-inf")
            for words in ordered:
                middle = int(words[0]["top"]) + int(words[0]["height"]) / 2
                if middle - previous_y > 6 * scale:
                    bands.append([])
                    previous_y = middle
                bands[-1].extend(words)
            for band in bands:
                band.sort(key=lambda word: int(word["left"]))
        result = []
        for words in bands:
            left = min(int(w["left"]) for w in words)
            right = max(int(w["left"]) + int(w["width"]) for w in words)
            top = min(int(w["top"]) for w in words)
            bottom = max(int(w["top"]) + int(w["height"]) for w in words)
            result.append(
                Line(
                    hud_text([w["text"] for w in words]),
                    origin_x + (left + right) // (2 * scale),
                    origin_y + (top + bottom) // (2 * scale),
                )
            )
        return result

    def find(
        self,
        label: str,
        timeout: float = 12,
        click: bool = False,
        *,
        region: Region | None = None,
    ) -> Line:
        """Wait for one specified piece of visible game text.

        Args:
            label: Case-insensitive regular expression for a menu control or HUD label.
            timeout: Maximum observation time in seconds.
            click: Whether to click the matched label.
            region: Optional screen rectangle for the current HUD panel.

        Returns:
            The text from the framebuffer, including the centre of its bounding box.
        """
        end = time.monotonic() + timeout
        rows: list[Line] = []
        last_timeout = ""
        while True:
            for enlarge in (False, True):
                try:
                    rows = self.lines(enlarge=enlarge, region=region)
                except subprocess.TimeoutExpired as error:
                    last_timeout = f" ({error.cmd[0]} timed out)"
                    if time.monotonic() >= end:
                        break
                    continue
                for row in rows:
                    if re.search(label, row.text, re.IGNORECASE):
                        if click:
                            self.input(
                                "mousemove", str(row.x), str(row.y), "click", "1"
                            )
                        return row
            if time.monotonic() >= end:
                raise RuntimeError(
                    f"Seat {self.seat} could not see {label!r}; last screen: {[r.text for r in rows]}{last_timeout}"
                )
            time.sleep(0.15)

    def map_position(self) -> tuple[float, float, float]:
        """Read all three grid fields from the visible map before moving the player.

        Returns:
            Map X, map Y and the heading shown to this native player.

        Raises:
            RuntimeError: Three native and enlarged readings did not resolve the fields.
        """
        last = []
        for enlarge in (False, True) * 3:
            try:
                last = self.lines(enlarge=enlarge, region=GRID_READOUT)
            except subprocess.TimeoutExpired:
                continue
            for row in last:
                position = grid_position(row.text)
                if position is not None:
                    return position
        raise RuntimeError(
            f"Seat {self.seat} could not read its map coordinates and heading: {[row.text for row in last]}"
        )

    def face_heading(self, wanted: float) -> None:
        """Turn the game camera to a map heading using the visible heading readout.

        Args:
            wanted: Heading in the coordinates reported by this game's map.
        Raises:
            RuntimeError: Successive mouse turns did not reach the requested view.
        """
        sensitivity = 0.18
        previous: tuple[float, int] | None = None
        for _ in range(25):
            self.input("key", "m")
            try:
                _, _, heading = self.map_position()
            finally:
                self.input("key", "m")
            gap = (wanted - heading + 180) % 360 - 180
            if abs(gap) < 0.8:
                return
            if previous is not None:
                old, pixels = previous
                observed = ((heading - old + 180) % 360 - 180) / pixels
                if 0.01 < abs(observed) < 2.0:
                    sensitivity = observed
            pixels = max(-320, min(320, round(gap / sensitivity)))
            self.input("mousemove_relative", "--", str(pixels), "0")
            time.sleep(0.20)
            previous = heading, pixels
        raise RuntimeError(
            f"Seat {self.seat} could not reach the requested map heading"
        )

    def walk_to(
        self, x: float, y: float, tolerance: float = 0.55
    ) -> tuple[float, float, float]:
        """Walk to a map coordinate by reading the public grid and operating movement keys.

        Args:
            x: Target grid X in metres.
            y: Target grid Y in metres.
            tolerance: Acceptable horizontal position error in metres.

        Returns:
            Last visible position and heading before closing the map.
        """
        self.input("key", "m")
        try:
            deadline = time.monotonic() + 140
            print(f"Seat {self.seat} walking to ({x}, {y})", flush=True)
            stalled = 0
            report_at = time.monotonic()
            prior: tuple[float, float] | None = None
            while time.monotonic() < deadline:
                try:
                    cx, cy, heading = self.map_position()
                except RuntimeError:
                    folder = Path(__file__).resolve().parents[1] / "Demos/Diagnostics"
                    self.screenshot(folder / f"navigation-seat-{self.seat}.png")
                    # If the window missed the map tap, the ordinary HUD still shows HP.
                    # An unreadable open map or a completed round cannot supply a position.
                    if not any(
                        "HP" in row.text
                        for row in self.lines(region=(415, 633, 165, 42))
                    ):
                        raise
                    self.input("key", "m")
                    cx, cy, heading = self.map_position()
                if time.monotonic() >= report_at:
                    print(
                        f"Seat {self.seat} at ({cx:.1f}, {cy:.1f}) on the public map",
                        flush=True,
                    )
                    report_at = time.monotonic() + 8
                dx, dy = x - cx, y - cy
                if math.hypot(dx, dy) <= tolerance:
                    return cx, cy, heading
                yaw = math.radians(heading)
                fwd, side = (
                    math.cos(yaw) * dx + math.sin(yaw) * dy,
                    -math.sin(yaw) * dx + math.cos(yaw) * dy,
                )
                if prior is not None and math.dist((cx, cy), prior) < 0.15:
                    stalled += 1
                    if stalled >= 3 and math.hypot(dx, dy) > 2.5:
                        self.input(
                            "keydown",
                            "d",
                            "key",
                            "space",
                            "sleep",
                            "0.55",
                            "keyup",
                            "d",
                        )
                        stalled = 0
                else:
                    stalled = 0
                prior = (cx, cy)
                key, delta = (
                    (("w" if fwd > 0 else "s"), abs(fwd))
                    if abs(fwd) > abs(side)
                    else (("d" if side > 0 else "a"), abs(side))
                )
                sprint = delta > 7
                if delta < 2.5:
                    # Each short press starts from rest. A cruise-speed division can
                    # release the key before even one rendered frame on the remote seat.
                    duration = min(
                        0.48,
                        max(0.11, math.sqrt(delta / 12.0) + min(stalled, 3) * 0.025),
                    )
                else:
                    speed = 6.4 if sprint else 4.35
                    duration = min(7.0, delta / speed - 0.07)
                press = ("keydown", "Shift_L") if sprint else ()
                release = ("keyup", "Shift_L") if sprint else ()
                self.input(
                    *press,
                    "keydown",
                    key,
                    "sleep",
                    f"{duration:.3f}",
                    "keyup",
                    key,
                    *release,
                )
                time.sleep(0.42 if delta < 2.5 else 0.23)
            raise RuntimeError(f"Seat {self.seat} could not walk to {x}, {y}")
        finally:
            self.input("key", "m")

    def open_item(self, label: str, *, single_stack: bool = False) -> None:
        """Cycle the visible interaction prompt and open the requested nearby item or body.

        Args:
            label: Visible item or body name, expressed as a case-insensitive pattern.
            single_stack: A solitary loose pickup confirmed by its world prompt has a single item button.
        """
        seen: set[str] = set()
        # A narrow gap in a rendered prompt can join two words in the OCR output.
        words = label.replace(" ", r"\s*")
        pattern = re.compile(
            r"(?<![A-Za-z0-9])" + words + r"(?![A-Za-z0-9])", re.IGNORECASE
        )
        for _ in range(16):
            for enlarge in (True, False):
                rows = self.lines(enlarge=enlarge, region=INTERACTION)
                text = " ".join(row.text for row in sorted(rows, key=lambda row: row.x))
                seen.add(text)
                if pattern.search(text) and not (
                    label == "RPG" and "rocket" in text.casefold()
                ):
                    self.input("key", "e")
                    if label == "Search body":
                        self.find(r"Body\s*inventory", region=BAG_TITLE)
                        return
                    self.find(r"Nearby\s*loot", region=BAG_TITLE)
                    if single_stack and "next" not in text.casefold():
                        return
                    # Confirm the contents on the newly opened screen before claiming a stack.
                    try:
                        self.find(
                            words + r"\s+(?:loaded|[xX])",
                            timeout=1.2,
                            region=FIRST_STACK,
                        )
                    except RuntimeError:
                        self.find(r"^Close$", click=True, region=CLOSE_BAG)
                        break
                    return
            self.input("keydown", "q", "sleep", ".095", "keyup", "q")
            time.sleep(0.12)
        self.screenshot(
            Path(__file__).resolve().parents[1]
            / "Demos/Diagnostics"
            / f"interaction-seat-{self.seat}.png"
        )
        raise RuntimeError(
            f"Seat {self.seat} could not see {label}; prompts read: {sorted(seen)}"
        )


def launch_game(
    project: Path,
    home: Path,
    seat: int,
    env: dict[str, str],
    log: BinaryIO,
    stack: ExitStack,
) -> None:
    """Start the real packaged client on an already prepared desktop.

    Args:
        project: Packaged game with the public launcher.
        home: Private directory for the player's profile.
        seat: Zero-based desktop index.
        env: Display, sound and home environment belonging to the seat.
        log: Open sink for the native process diagnostics.
        stack: Recorder lifetime that owns this game process.
    """
    client = subprocess.Popen(
        [
            "bash",
            str(project / "play.sh"),
            "-windowed",
            "-ResX=1280",
            "-ResY=720",
            "-NoSplash",
            "-NoSteam",
            f"-UserDir={home}/profile",
            f"-PlayerName=Ridge{seat + 1:02d}",
            "-ExecCmds=t.MaxFPS 24",
        ],
        env=env,
        cwd=project,
        stdout=log,
        stderr=log,
        start_new_session=True,
    )
    stack.callback(stop, client)


@contextmanager
def native_players(project: Path, work: Path) -> Iterator[list[Player]]:
    """Run eight autonomous input stations with a different packaged game behind every screen.

    Args:
        project: Editable reference project with its actual Linux package already built.
        work: Temporary directory for player homes, local authentication and diagnostic logs.

    Yields:
        Eight ordinary windows using the project's public host/join interface.
    """
    work.mkdir(parents=True, exist_ok=True)
    auth = work / "screens"
    auth.touch(mode=0o600)
    with ExitStack() as stack:
        players = []
        for i in range(8):
            display = f":{220 + i}"
            home = work / f"home-{i}"
            home.mkdir(mode=0o700)
            env = {
                **os.environ,
                "HOME": str(home),
                "XDG_RUNTIME_DIR": str(home),
                "XAUTHORITY": str(auth),
                "DISPLAY": display,
                "OMP_THREAD_LIMIT": "1",
            }
            if Path("/dev/nvidiactl").exists() and ctypes.util.find_library(
                "GLX_nvidia"
            ):
                env.update(
                    ENABLE_PRIMUS_LAYER="1",
                    PRIMUS_VK_RENDERID="10de:0",
                    PRIMUS_VK_DISPLAYID="10005:0",
                )
            cookie = secrets.token_hex(16)
            subprocess.run(
                ["xauth", "-f", str(auth), "source", "-"],
                input=f"add {display} MIT-MAGIC-COOKIE-1 {cookie}\n",
                text=True,
                check=True,
                env=env,
            )
            log = stack.enter_context((work / f"client-{i}.log").open("wb"))
            audio_socket = home / "pulse-native"
            config = home / "pulse.pa"
            config.write_text(
                f"load-module module-native-protocol-unix socket={audio_socket} auth-anonymous=1\n"
                "load-module module-null-sink sink_name=game\nset-default-sink game\n"
            )
            env.update(
                PULSE_SERVER=f"unix:{audio_socket}",
                PULSE_STATE_PATH=str(home),
                PULSE_RUNTIME_PATH=str(home),
                SDL_AUDIO_DRIVER="pulseaudio",
                SDL_AUDIODRIVER="pulseaudio",
            )
            audio = subprocess.Popen(
                [
                    "pulseaudio",
                    "-n",
                    "-F",
                    str(config),
                    "--daemonize=no",
                    "--use-pid-file=no",
                    "--exit-idle-time=-1",
                    "--log-target=stderr",
                ],
                env=env,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
            stack.callback(stop, audio)
            server = subprocess.Popen(
                [
                    "Xvfb",
                    display,
                    "-screen",
                    "0",
                    "1280x720x24",
                    "-nolisten",
                    "tcp",
                    "-auth",
                    str(auth),
                ],
                env=env,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
            stack.callback(stop, server)
            for _ in range(60):
                if (
                    subprocess.run(
                        ["xdpyinfo"],
                        check=False,
                        env=env,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    ).returncode
                    == 0
                    and audio_socket.is_socket()
                ):
                    break
                time.sleep(0.1)
            players.append(
                Player(
                    i,
                    display,
                    env,
                    partial(launch_game, project, home, i, env, log, stack),
                )
            )
        try:
            yield players
        except Exception:
            for player in players:
                if player.launch is not None:
                    continue
                report_client_failure(
                    player, work / f"client-{player.seat}.log", project
                )
            raise


def report_client_failure(player: Player, log: Path, project: Path) -> None:
    """Keep the failure frame and native log for each player whose client started.

    Args:
        player: Operating-system desktop on which the packaged client ran.
        log: Combined output of that seat's X server and Unreal process.
        project: Reference submission containing the ordinary Demos directory.
    """
    pattern = re.compile(
        r"Vulkan|LogRHI|Primus|SDL|Fatal|Error:|Bringing World|Game Engine Initialized|LogNet:|LogLoad: LoadMap|Room menu activated",
        re.IGNORECASE,
    )
    try:
        with log.open("rb") as stream:
            first = stream.read(2 * 1024 * 1024)
            stream.seek(max(len(first), log.stat().st_size - 131072))
            last = stream.read(131072)
        selected = [
            row[:800]
            for row in (first + last).decode(errors="replace").splitlines()
            if pattern.search(row)
        ]
        print(f"Desktop {player.seat} renderer output", file=sys.stderr)
        print("\n".join(selected[:25] + selected[25:][-100:]), file=sys.stderr)
        destination = project / "Demos/Diagnostics"
        destination.mkdir(parents=True, exist_ok=True)
        (destination / f"client-{player.seat}-events.log").write_text(
            "\n".join(selected)[-90000:] + "\n"
        )
        filename = (
            "first-desktop.png" if player.seat == 0 else f"seat-{player.seat}.png"
        )
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "x11grab",
                "-draw_mouse",
                "0",
                "-video_size",
                "1280x720",
                "-i",
                player.display,
                "-frames:v",
                "1",
                "-threads",
                "1",
                str(destination / filename),
            ],
            env=player.env,
            check=False,
            timeout=12,
        )
        if player.seat == 0:
            for args in (
                ["xwininfo", "-root", "-tree"],
                ["xdotool", "getwindowfocus", "-f", "getwindowname"],
                ["vulkaninfo", "--summary"],
                [
                    "nvidia-smi",
                    "--query-gpu=name,driver_version",
                    "--format=csv,noheader",
                ],
            ):
                result = subprocess.run(
                    args,
                    env=player.env,
                    text=True,
                    errors="replace",
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    check=False,
                    timeout=10,
                )
                print(result.stdout[-4500:], file=sys.stderr)
    except (OSError, subprocess.SubprocessError) as error:
        print(
            f"Desktop diagnostics unavailable: {type(error).__name__}", file=sys.stderr
        )


def stop(process: subprocess.Popen[bytes]) -> None:
    """End only the process group created by this recorder.

    Args:
        process: Child started in its own session.
    """
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


@contextmanager
def record_pair(
    first: Player, second: Player, destination: Path
) -> Iterator[Callable[[str], None]]:
    """Record two actual client views on one clock in separate synchronized video tracks.

    Args:
        first: Player whose native screen supplies the first track.
        second: Independently launched player whose native screen supplies the second track.
        destination: New Matroska file published only after both streams finalize successfully.

    Yields:
        A function marking observed events on the shared recording timeline.
    """
    first.start()
    second.start()
    markers: list[tuple[int, str]] = []
    started = time.monotonic()

    def mark(title: str) -> None:
        """Mark a point on the shared clock for convenient playback navigation.

        Args:
            title: Author-supplied chapter name for the player reading the recording.
        """
        markers.append((round((time.monotonic() - started) * 1000), title))

    partial = destination.with_suffix(".partial.mkv")
    args = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    for player in (first, second):
        args.extend(
            (
                "-thread_queue_size",
                "32",
                "-use_wallclock_as_timestamps",
                "1",
                "-f",
                "x11grab",
                "-framerate",
                "12",
                "-video_size",
                "1280x720",
                "-i",
                player.display,
            )
        )
    args.extend(
        (
            "-map",
            "0:v",
            "-map",
            "1:v",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            # Put a seek point on both 12 Hz cameras every two seconds.
            "-g:v",
            "24",
            "-sc_threshold:v",
            "0",
            "-force_key_frames:v",
            "expr:gte(t,n_forced*2)",
            "-threads",
            "2",
            "-crf",
            "24",
            "-metadata:s:v:0",
            f"title=Ridge{first.seat + 1:02d}",
            "-metadata:s:v:1",
            f"title=Ridge{second.seat + 1:02d}",
            str(partial),
        )
    )
    with subprocess.Popen(
        args,
        env=first.env,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        start_new_session=True,
    ) as proc:
        try:
            time.sleep(1)
            if proc.poll() is not None:
                raise RuntimeError("Could not start both screen captures")
            yield mark
        finally:
            if proc.poll() is None:
                assert proc.stdin
                proc.stdin.write(b"q\n")
                proc.stdin.flush()
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    stop(proc)
        if proc.returncode != 0 or partial.stat().st_size == 0:
            raise RuntimeError("The paired recording did not finalize")
    if not markers:
        partial.replace(destination)
        return
    end = round((time.monotonic() - started) * 1000)
    metadata = destination.with_suffix(".chapters")
    with metadata.open("w") as doc:
        doc.write(";FFMETADATA1\n")
        for i, (ms, title) in enumerate(markers):
            next_ms = markers[i + 1][0] if i + 1 < len(markers) else end
            doc.write(
                f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={ms}\nEND={max(ms + 1, next_ms)}\ntitle={title}\n"
            )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(partial),
            "-f",
            "ffmetadata",
            "-i",
            str(metadata),
            "-map",
            "0",
            "-map_chapters",
            "1",
            "-c",
            "copy",
            str(destination),
        ],
        check=True,
        timeout=90,
    )
    metadata.unlink()
    partial.unlink()
