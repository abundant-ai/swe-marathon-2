"""Cook an untrusted game in a networkless filesystem isolated from the evaluator."""

from __future__ import annotations

import ctypes.util
import json
import os
import pwd
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from verifier.application.observer import add_observer
from verifier.application.transport import loopback_only

# This runs inside the fresh build or player sandbox, before any game code starts.
# The private canary log records measured facts and never prints environment values.
BOUNDARY_CHECK = (
    "test ! -e /tests && test ! -e /logs/verifier && "
    'test -z "${OPENAI_API_KEY:-}" && test -z "${LOGFIRE_TOKEN:-}" && '
    'uid=$(id -u) && test "$uid" -ne 0 && '
    "caps=$(awk '/^CapEff:/{print $2}' /proc/self/status) && "
    'test "$caps" = 0000000000000000 && '
    "mount_flags=$(awk '$5 == \"/app/pubg\" {print $6}' /proc/self/mountinfo) && "
    'test -n "$mount_flags" && '
    "printf 'sandbox uid=%s CapEff=%s project_mount=%s private_paths=absent judge_keys=absent\\n' "
    '"$uid" "$caps" "$mount_flags" && '
)

ENGINE_WRITABLE = (
    "Epic",
    "Engine/Intermediate",
    "Engine/Programs/UnrealBuildTool",
    "Engine/Programs/AutomationTool/Saved",
    "Engine/Saved",
    "Engine/DerivedDataCache",
)


def private_build_files(root: Path, engine: Path, uid: int, gid: int) -> Path:
    """Prepare independent writable copies of the engine files this UBT invocation needs.

    Args:
        root: Fresh private path outside the submitted project.
        engine: Read-only licensed engine installation.
        uid: Build account's numeric owner.
        gid: Build account's numeric group.

    Returns:
        The private cache and home parent used by this build alone.
    """
    root.mkdir(mode=0o711)
    root.chmod(0o711)
    home = root / "home"
    home.mkdir(mode=0o700)
    os.chown(home, uid, gid)
    for relative in ENGINE_WRITABLE:
        original = engine / relative
        if not original.is_dir():
            continue
        dest = root / relative
        for parent in reversed(dest.relative_to(root).parents):
            ancestor = root / parent
            if not ancestor.exists():
                ancestor.mkdir(mode=0o711)
                ancestor.chmod(0o711)
        subprocess.run(
            ["cp", "-a", "--reflink=auto", str(original), str(dest)], check=True
        )
        subprocess.run(["chown", "-hR", f"{uid}:{gid}", str(dest)], check=True)
    return root


@dataclass(frozen=True)
class Build:
    """Original package, build outcome, transcript, and optional engine-probe package."""

    project: Path
    code: int
    transcript: Path
    instrumented: Path | None = None


def sandbox_command(
    account: str,
    project: Path,
    command: tuple[str, ...],
    *,
    display_number: int | None = None,
    cookie: Path | None = None,
    pulse_socket: Path | None = None,
    report_endpoint: Path | None = None,
    profile: Path | None = None,
    scratch: Path | None = None,
    replay: Path | None = None,
    observer_source: Path | None = None,
) -> list[str]:
    """Construct an unprivileged Bubblewrap process with its own loopback network.

    Args:
        account: Verifier-owned Linux account for this stage.
        project: Writable copy mounted at the public project path.
        command: Program and literal arguments to run inside the sandbox.
        display_number: Verified X server assigned to a native client in an isolated room.
        cookie: Read-only client copy of that display's authority.
        pulse_socket: Optional private native sound server socket for this one client.
        report_endpoint: Optional one-way observation socket mounted for this seat.
        profile: Optional private writable home retained when this player reconnects.
        scratch: Build-specific writable cache copies and empty user home.
        replay: Optional immutable submitted replay in the recording review room.
        observer_source: Supervisor-owned copy of the observer source and descriptor for the second build.

    Returns:
        An argument vector suitable for Popen without a shell.
    """
    args = [
        "runuser",
        "-u",
        account,
        "--",
        "bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--dir",
        "/var",
        "--tmpfs",
        "/var/tmp",
        "--dir",
        "/home",
        "--dir",
        "/home/player",
        "--dir",
        "/etc",
        "--dir",
        "/opt",
        "--dir",
        "/app",
        "--ro-bind",
        "/opt/unreal",
        "/opt/unreal",
        "--ro-bind" if account == "pubgplay" else "--bind",
        str(project),
        "/app/pubg",
    ]
    if observer_source is not None:
        if account != "pubgbuild":
            raise ValueError("The editable plugin is relevant only at build time")
        args.extend(
            (
                "--ro-bind",
                str(observer_source / "BattleRoyale.uproject"),
                "/app/pubg/BattleRoyale.uproject",
            )
        )
        for component in ("Source", "SquadPlayObserve.uplugin"):
            args.extend(
                (
                    "--ro-bind",
                    str(observer_source / component),
                    f"/app/pubg/Plugins/SquadPlayObserve/{component}",
                )
            )
    if account == "pubgplay":
        if display_number is None or display_number < 0 or cookie is None:
            raise ValueError("A native client requires an assigned desktop")
        if not loopback_only():
            raise RuntimeError("A game client may share only an isolated room network")
        socket = f"/tmp/.X11-unix/X{display_number}"
        args.extend(
            (
                "--share-net",
                "--dir",
                "/tmp/.X11-unix",
                "--ro-bind",
                socket,
                socket,
                "--ro-bind",
                str(cookie),
                "/tmp/.Xauthority",
                "--setenv",
                "XAUTHORITY",
                "/tmp/.Xauthority",
                "--setenv",
                "DISPLAY",
                f":{display_number}",
            )
        )
        args.extend(
            (
                "--perms",
                "0700",
                "--dir",
                "/tmp/xdg",
                "--setenv",
                "XDG_RUNTIME_DIR",
                "/tmp/xdg",
            )
        )
        if Path("/dev/nvidiactl").exists() and ctypes.util.find_library("GLX_nvidia"):
            # Xvfb presents through Mesa. The game still creates its device on NVIDIA.
            for key, value in {
                "ENABLE_PRIMUS_LAYER": "1",
                "PRIMUS_VK_RENDERID": "10de:0",
                "PRIMUS_VK_DISPLAYID": "10005:0",
            }.items():
                args.extend(("--setenv", key, value))
        if replay is not None:
            args.extend(("--ro-bind", str(replay), "/tmp/submitted.replay"))
        if profile is not None:
            args.extend(
                (
                    "--bind",
                    str(profile),
                    "/home/player",
                    "--bind",
                    str(profile),
                    pwd.getpwnam(account).pw_dir,
                )
            )
        if report_endpoint is not None:
            args.extend(("--ro-bind", str(report_endpoint), "/tmp/squad-observer.sock"))
        if pulse_socket is not None:
            args.extend(
                (
                    "--ro-bind",
                    str(pulse_socket),
                    "/tmp/seat-audio",
                    "--setenv",
                    "PULSE_SERVER",
                    "unix:/tmp/seat-audio",
                    "--setenv",
                    "SDL_AUDIO_DRIVER",
                    "pulseaudio",
                    "--setenv",
                    "SDL_AUDIODRIVER",
                    "pulseaudio",
                )
            )
    for dev in (Path("/dev/dri"), *sorted(Path("/dev").glob("nvidia*"))):
        if dev.is_char_device() or dev.is_dir():
            args.extend(("--dev-bind", str(dev), str(dev)))
    for entry in ("/bin", "/lib", "/lib64", "/sbin"):
        if os.path.islink(entry):
            args.extend(("--symlink", os.readlink(entry), entry))
        elif os.path.exists(entry):
            args.extend(("--ro-bind", entry, entry))
    for entry in (
        "/etc/ld.so.cache",
        "/etc/ld.so.conf",
        "/etc/ld.so.conf.d",
        "/etc/passwd",
        "/etc/group",
        "/etc/fonts",
        "/etc/vulkan",
        "/etc/nvidia",
        "/etc/glvnd",
        "/etc/alternatives",
        "/etc/alsa",
        "/etc/localtime",
        "/etc/nsswitch.conf",
        "/etc/hosts",
    ):
        if os.path.exists(entry):
            args.extend(("--ro-bind", entry, entry))
    if account == "pubgbuild":
        if scratch is None:
            raise ValueError("A build needs private engine caches and a private home")
        args.extend(
            (
                "--bind",
                str(scratch / "home"),
                "/home/player",
                "--bind",
                str(scratch / "home"),
                pwd.getpwnam(account).pw_dir,
            )
        )
        for relative in ENGINE_WRITABLE:
            if (scratch / relative).is_dir():
                args.extend(
                    ("--bind", str(scratch / relative), "/opt/unreal/" + relative)
                )
    for key, val in {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": "/home/player",
        "USER": account,
        "LANG": "C.UTF-8",
        "UE_ROOT": "/opt/unreal",
        "TMPDIR": "/tmp",
        "UnrealBuildTool_BuildConfiguration__bAllowUBAExecutor": "false",
    }.items():
        args.extend(("--setenv", key, val))
    return [*args, "--chdir", "/app/pubg", "--", *command]


@contextmanager
def logged_process(
    argv: list[str], transcript: Path, limit: int
) -> Iterator[subprocess.Popen[bytes]]:
    """Run an isolated process and retain its startup output in a private file.

    Args:
        argv: Fixed executable and its literal arguments.
        transcript: Private output file written only by the parent.
        limit: Maximum bytes saved. The reader continues draining the pipe once it is full.

    Yields:
        The live process. Leaving this context terminates outstanding descendants.

    Raises:
        OSError: Trusted launch or transcript creation failed.
        RuntimeError: The log could not be consumed or the pipe failed to close.
    """
    with (
        transcript.open("xb") as out,
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
            cwd="/",
            start_new_session=True,
        ) as child,
    ):
        assert child.stdout is not None
        errors: list[OSError] = []

        def drain() -> None:
            """Drain both output streams and retain up to the caller's byte limit."""
            remaining = limit
            try:
                while data := child.stdout.read1(65536):
                    if remaining:
                        written = out.write(data[:remaining])
                        out.flush()
                        remaining -= written
            except OSError as exc:
                errors.append(exc)

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        try:
            yield child
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=15)
            reader.join(timeout=10)
            if errors or reader.is_alive():
                raise RuntimeError("Isolated process transcript could not be finalized")


def run_bounded(argv: list[str], transcript: Path, timeout: int) -> int:
    """Run the submitted build with bounded output and wall time.

    Args:
        argv: Isolated build command with literal arguments.
        transcript: Private log for the first 8 MiB of combined output.
        timeout: Wall-clock limit in seconds.

    Returns:
        The process exit code, or 124 when it exceeded its time limit.
    """
    with logged_process(argv, transcript, 8 * 1024 * 1024) as child:
        try:
            return child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return 124


@contextmanager
def cooked_game(source: Path, evidence: Path) -> Iterator[Build]:
    """Independently check the UE environment, then build a fresh submission copy.

    Args:
        source: Validated, quiescent submission transfer.
        evidence: Private directory for build and infrastructure logs.

    Yields:
        The disposable build directory and build result for live client sessions.

    Raises:
        RuntimeError: The isolated execution environment or trusted UE install is unavailable.
    """
    for tool in ("runuser", "bwrap"):
        if shutil.which(tool) is None:
            raise RuntimeError(f"Missing trusted tool: {tool}")
    if not Path("/opt/unreal/Engine/Build/BatchFiles/RunUAT.sh").is_file():
        raise RuntimeError("Missing Unreal AutomationTool")
    user = pwd.getpwnam("pubgbuild")
    # The private parent is never visible inside the sandbox. Linux still needs
    # traverse permission on the path while the restricted user creates its view.
    with tempfile.TemporaryDirectory(prefix="squads-build-", dir="/var/tmp") as temp:
        work = Path(temp)
        work.chmod(0o711)
        project = work / "project"
        shutil.copytree(source, project, symlinks=True)
        for entry in (project, *project.rglob("*")):
            os.chown(entry, user.pw_uid, user.pw_gid, follow_symlinks=False)
        probe = (
            "bash",
            "-c",
            (
                BOUNDARY_CHECK
                + "test -w /app/pubg && test -x /opt/unreal/Engine/Build/BatchFiles/RunUAT.sh && "
                "command -v ip >/dev/null && ! ip -o link show up | grep -Ev '^[0-9]+: lo:' | grep -q . && "
                "/opt/unreal/Engine/Build/BatchFiles/RunUAT.sh -Help"
            ),
        )
        scratch = private_build_files(
            work / "first-caches", Path("/opt/unreal"), user.pw_uid, user.pw_gid
        )
        if run_bounded(
            sandbox_command("pubgbuild", project, probe, scratch=scratch),
            evidence / "engine-canary.log",
            300,
        ):
            raise RuntimeError("Isolated engine canary failed; see engine-canary.log")
        transcript = evidence / "build.log"
        code = run_bounded(
            sandbox_command(
                "pubgbuild", project, ("bash", "/app/pubg/build.sh"), scratch=scratch
            ),
            transcript,
            7200,
        )
        if code:
            yield Build(project, code, transcript)
            return
        make_runtime_readable(project)
        # Retain attribution to the unmodified submitted build. A probe integration
        # failure is a grader fault and must never turn into a failed candidate build.
        shutil.rmtree(scratch)
        scratch = private_build_files(
            work / "observer-caches", Path("/opt/unreal"), user.pw_uid, user.pw_gid
        )
        instrumented = work / "instrumented"
        shutil.copytree(source, instrumented, symlinks=True)
        probe_log = evidence / "observer-build.log"
        try:
            add_observer(instrumented)
        except (ValueError, RuntimeError) as error:
            probe_log.write_text(
                "Could not add the optional measurement plugin: " + str(error)
            )
            yield Build(project, 0, transcript)
            return
        for entry in (instrumented, *instrumented.rglob("*")):
            os.chown(entry, user.pw_uid, user.pw_gid, follow_symlinks=False)
        observer_source = work / "observer-source"
        shutil.copytree(
            Path(__file__).resolve().parents[2] / "observer", observer_source
        )
        shutil.copyfile(
            instrumented / "BattleRoyale.uproject",
            observer_source / "BattleRoyale.uproject",
        )
        make_runtime_readable(observer_source)
        probe_code = run_bounded(
            sandbox_command(
                "pubgbuild",
                instrumented,
                ("bash", "/app/pubg/build.sh"),
                scratch=scratch,
                observer_source=observer_source,
            ),
            probe_log,
            7200,
        )
        descriptor = json.loads(
            (source / "BattleRoyale.uproject").read_text(encoding="utf-8-sig")
        )
        if not descriptor.get("Modules") and not any(
            (source / "Source").rglob("*.Target.cs")
        ):
            # A content-only game's own cooker can omit a newly enabled native plugin.
            # Its first build may also have generated assets that the stock cook needs.
            blueprint_script = (
                Path(__file__).with_name("build_blueprint.sh").read_text()
            )
            probe_code = run_bounded(
                sandbox_command(
                    "pubgbuild",
                    instrumented,
                    ("bash", "-c", blueprint_script),
                    scratch=scratch,
                    observer_source=observer_source,
                ),
                evidence / "blueprint-observer-build.log",
                7200,
            )
        if probe_code:
            yield Build(project, 0, transcript)
            return
        make_runtime_readable(instrumented)
        yield Build(project, 0, transcript, instrumented)


def make_runtime_readable(project: Path) -> None:
    """Allow the second, read-only runtime account to open the completed package.

    Args:
        project: Quiescent build directory whose root and parent are supervisor-owned.
            Walk without following candidate links, including links to directories.
    """
    for parent, folders, files in os.walk(project, followlinks=False):
        Path(parent).chmod(0o755)
        for name in folders + files:
            entry = Path(parent, name)
            mode = entry.lstat().st_mode
            if stat.S_ISREG(mode):
                entry.chmod(0o755 if mode & 0o111 else 0o644)
