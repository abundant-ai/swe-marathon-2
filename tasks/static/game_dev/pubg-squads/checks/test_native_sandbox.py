"""Exercise the complete Linux room boundary with a small desktop application."""

import json
import os
import re
import shutil
import tempfile
from contextlib import nullcontext
from pathlib import Path

import pytest
from verifier.application.controller import private_room
from verifier.application.navigation import wait_control


def test_failed_native_canary_stops_before_capacity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Preserve the infrastructure failure without relaunching every scenario or issuing a score.

    Args:
        tmp_path: Private progress and transfer directory for this control.
        monkeypatch: Replaces the failing machine and external model services.
    """
    from unittest.mock import Mock

    from verifier.application import multiplayer
    from verifier.application.build import Build
    from verifier.application.room import NativeRuntimeUnavailable
    from verifier.scoring import load_rubric

    trace = Mock()
    for name in ("pilot_agent", "visual_agent"):
        monkeypatch.setattr(multiplayer, name, Mock())
    monkeypatch.setattr(multiplayer, "configure_judging", Mock(return_value=trace))
    room = Mock(return_value=nullcontext(object()))
    monkeypatch.setattr(multiplayer, "private_room", room)
    monkeypatch.setattr(
        multiplayer,
        "test_native_play",
        Mock(side_effect=NativeRuntimeUnavailable("Desktop unavailable")),
    )
    groups = load_rubric(Path(__file__).resolve().parents[1] / "tests/rubric.json")
    with pytest.raises(NativeRuntimeUnavailable, match="Desktop unavailable"):
        multiplayer.evaluate(
            Build(tmp_path, 0, tmp_path / "build.log"), tmp_path, tmp_path, groups
        )
    report = json.loads((tmp_path / "progress.json").read_text())
    assert report["unresolved"] == {"delivery.linux": "Desktop unavailable"}
    expected = {check for group in groups for check in group.checks} - {
        "delivery.linux"
    }
    assert len(report["unattempted"]) == 38 and set(report["unattempted"]) == expected
    assert report["observed"] == {}
    room.assert_called_once()
    trace.verify.assert_called_once()


@pytest.mark.skipif(
    os.environ.get("SQUAD_NATIVE_CONTROL") != "1",
    reason="Requires native namespaces, Vulkan, a display and dedicated play accounts",
)
def test_close_and_reopen_same_profile(tmp_path: Path) -> None:
    """Launch two isolated desktops and return one real player to their own writable profile.

    Args:
        tmp_path: Author-side evidence directory for this run.
    """
    with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
        project = Path(tmp)
        project.chmod(0o755)
        (project / "play.sh").write_text(
            '#!/bin/bash\nset -eu\ntest "$(id -un)" = pubgplay\n'
            'test -w /var/tmp && test -w "$(getent passwd pubgplay | cut -d: -f6)"\n'
            "test ! -e /tests && test ! -e /logs/verifier && test ! -w /app/pubg\n"
            "test ! -e /tmp/observations && test ! -e /tmp/range-fixture\n"
            'test -z "${OPENAI_API_KEY:-}${LOGFIRE_TOKEN:-}"\n'
            'n=1; if test -f "$HOME/visits"; then n=$(( $(cat "$HOME/visits") + 1 )); fi\n'
            'echo "$n" > "$HOME/visits"\n'
            'echo "Opened private profile on visit $n" >&2\n'
            'exec wish /app/pubg/scene.tcl "$n"\n'
        )
        (project / "scene.tcl").write_text(
            "wm geometry . 600x300+0+0\nwm overrideredirect . 1\n"
            'label .count -text "Visits [lindex $argv 0]" -font {{DejaVu Sans} 30}\n'
            "pack .count -fill both -expand 1\n"
        )
        with private_room(project, tmp_path / "native-control") as room:
            first, other = room.send(0, "launch"), room.send(1, "launch")
            for seat in (0, 1):
                assert wait_control(room, seat, re.compile("Visits 1"), 12)
            room.send(1, "close")
            again = room.send(1, "launch")
            assert again["name"] == other["name"]
            assert again["launch_id"] != other["launch_id"]
            assert room.names[0] == first["name"]
            assert wait_control(room, 1, re.compile("Visits 2"), 12)
            assert wait_control(room, 0, re.compile("Visits 1"), 12)
        for seat, record, visit in ((0, first, 1), (1, other, 1), (1, again, 2)):
            transcript = room.root / f"client-{seat}-{record['launch_id']}.log"
            assert f"Opened private profile on visit {visit}" in transcript.read_text()
        retained = os.environ.get("SQUAD_NATIVE_EVIDENCE")
        if retained:
            shutil.copytree(
                tmp_path / "native-control",
                Path(retained) / "native-control",
                dirs_exist_ok=True,
            )


@pytest.mark.skipif(
    os.environ.get("SQUAD_NATIVE_CONTROL") != "1",
    reason="Requires the Linux build account and Bubblewrap",
)
def test_staging_caches_under_private_umask() -> None:
    """Write an AutomationTool response file in both build accounts' private cache copies."""
    import pwd
    import subprocess

    from verifier.application.build import private_build_files, sandbox_command

    user = pwd.getpwnam("pubgbuild")
    with tempfile.TemporaryDirectory(dir="/var/tmp") as temporary:
        work = Path(temporary)
        work.chmod(0o711)
        project = work / "project"
        project.mkdir()
        os.chown(project, user.pw_uid, user.pw_gid)
        engine = Path("/opt/unreal")
        relative = "Engine/Programs/AutomationTool/Saved"
        (engine / relative).mkdir(parents=True, exist_ok=True)
        previous = os.umask(0o077)
        try:
            for name in ("unmodified", "instrumented"):
                scratch = private_build_files(
                    work / name, engine, user.pw_uid, user.pw_gid
                )
                script = (
                    'set -eu; test -w "$HOME"; test ! -e /logs/verifier; '
                    'python3 -c \'import socket; assert socket.gethostbyname("localhost") == "127.0.0.1"\'; '
                    f"cd /opt/unreal/{relative}; test ! -e ResponseFiles; "
                    "mkdir ResponseFiles; echo staged > ResponseFiles/PakList.txt"
                )
                command = sandbox_command(
                    "pubgbuild", project, ("bash", "-c", script), scratch=scratch
                )
                subprocess.run(command, check=True, timeout=30)
                assert (
                    scratch / relative / "ResponseFiles/PakList.txt"
                ).read_text() == "staged\n"
        finally:
            os.umask(previous)


@pytest.mark.skipif(
    os.environ.get("SQUAD_NATIVE_CONTROL") != "1",
    reason="Requires the restricted Linux build account",
)
def test_private_probe_source_mount(tmp_path: Path) -> None:
    """Check the real mount flags seen by the unprivileged build without touching system files.

    Args:
        tmp_path: Private author evidence workspace.
    """
    import pwd
    import subprocess

    from verifier.application.build import private_build_files, sandbox_command

    account = pwd.getpwnam("pubgbuild")
    with tempfile.TemporaryDirectory(dir="/var/tmp") as temporary:
        work = Path(temporary)
        work.chmod(0o711)
        project = work / "game"
        source = work / "trusted"
        plugin = project / "Plugins/SquadPlayObserve"
        (plugin / "Source").mkdir(parents=True)
        (source / "Source").mkdir(parents=True)
        (source / "Source/Interface.h").write_text("trusted input")
        (source / "SquadPlayObserve.uplugin").write_text("{}")
        (plugin / "SquadPlayObserve.uplugin").write_text("{}")
        (source / "BattleRoyale.uproject").write_text('{"FileVersion": 3}')
        (project / "BattleRoyale.uproject").write_text('{"FileVersion": 3}')
        for directory in (project, *project.rglob("*")):
            os.chown(directory, account.pw_uid, account.pw_gid)
        scratch = private_build_files(
            work / "scratch", Path("/opt/unreal"), account.pw_uid, account.pw_gid
        )
        script = (
            "set -eu; cd /app/pubg/Plugins/SquadPlayObserve; "
            "test -w .; test ! -w Source/Interface.h; test ! -w SquadPlayObserve.uplugin; "
            "test ! -w /app/pubg/BattleRoyale.uproject; "
            "findmnt -no OPTIONS --target Source; mkdir Intermediate; test -w Intermediate"
        )
        command = sandbox_command(
            "pubgbuild",
            project,
            ("bash", "-c", script),
            scratch=scratch,
            observer_source=source,
        )
        result = subprocess.run(
            command, check=True, capture_output=True, text=True, timeout=20
        )
        assert "ro" in result.stdout.splitlines()[0].split(",")
        (tmp_path / "observer-source-mount.txt").write_text(result.stdout)


@pytest.mark.skipif(
    os.environ.get("SQUAD_NATIVE_CONTROL") != "1",
    reason="Requires native Linux seat isolation",
)
def test_unidentified_public_launcher_runs_without_private_endpoints(
    tmp_path: Path,
) -> None:
    """Exercise ordinary launching when there is no staged ELF for private measurements.

    Args:
        tmp_path: Supervisor-owned storage for the observation and native process output.
    """
    import time

    with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
        project = Path(tmp)
        project.chmod(0o755)
        (project / "play.sh").write_text(
            "set -eu\ntest ! -e /tmp/squad-observer.sock && test ! -e /tmp/range-fixture\n"
            "echo 'Public launcher has only normal player inputs'\nexec sleep 15\n"
        )
        with private_room(
            project, tmp_path / "receipt-control", observe_engine=True
        ) as room:
            room.send(1, "launch")
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                if any(
                    "Public launcher has only normal player inputs" in log.read_text()
                    for log in room.root.rglob("client-1-*.log")
                ):
                    assert not room.send(1, "sample").get("engine")
                    return
                time.sleep(0.08)
            raise AssertionError(
                "The ordinary launcher did not finish its environment check"
            )


@pytest.mark.skipif(
    os.environ.get("SQUAD_NATIVE_CONTROL") != "1",
    reason="Requires the restricted Linux account and Bubblewrap",
)
def test_blueprint_inspector_reads_inputs_under_private_umask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Open the inspector inputs with the real sandbox credentials and production umask.

    Args:
        tmp_path: Author-owned input and receipt directory outside the restricted sandbox.
        monkeypatch: Substitute a file-access control for the licensed editor invocation.
    """
    from verifier.application import reach_source

    asset = tmp_path / "Sample.uasset"
    asset.write_bytes(b"fixture")
    widget = tmp_path / "EmptyWidget.uasset"
    widget.write_bytes(b"UbergraphPages")
    run = reach_source.run_bounded

    def check_access(args: list[str], log: Path, timeout: float) -> int:
        """Run the supplied sandbox through a regular read and write as the build account.

        Args:
            args: Production sandbox configuration followed by the stock editor command.
            log: Host-only destination for its transcript.
            timeout: Real execution timeout in seconds.

        Returns:
            Exit code of the isolated file access control.
        """
        start = args.index("/opt/unreal/Engine/Binaries/Linux/UnrealEditor-Cmd")
        assert "DiffCmd=/app/pubg/capture-export {1} {2}" in args[start:]
        probe = (
            "set -eu; cd /app/pubg; test -r Inspection.uproject; test -x capture-export; "
            "cmp Content/InspectA.uasset Content/InspectB.uasset; "
            "if /bin/grep -q UbergraphPages Content/InspectA.uasset; then echo EmptyGraph > first-export.txt; "
            "else echo K2Node_FileAccessControl > first-export.txt; fi; "
            "./capture-export first-export.txt Content/InspectB.uasset"
        )
        return run([*args[:start], "/bin/sh", "-c", probe], log, timeout)

    monkeypatch.setattr(reach_source, "run_bounded", check_access)
    previous = os.umask(0o077)
    try:
        exports = reach_source.graph_exports(tmp_path, [widget, asset], tmp_path)
    finally:
        os.umask(previous)
    assert exports["Sample.uasset"].strip() == "K2Node_FileAccessControl"
    assert widget.name not in exports
    inspections = json.loads((tmp_path / "blueprint-reach.json").read_text())
    assert "No connected Blueprint nodes" in inspections[widget.name]


@pytest.mark.skipif(
    os.environ.get("SQUAD_NATIVE_CONTROL") != "1",
    reason="Requires the real isolated native launcher and replay mount",
)
@pytest.mark.parametrize("with_observer", [True, False])
def test_staged_replay_uses_public_launcher_in_arbitrary_room(
    tmp_path: Path, with_observer: bool
) -> None:
    """Mount an authentic supervisor-selected file in a room with an arbitrary name.

    Args:
        tmp_path: Supervisor-owned room, file and process receipts for this test.
        with_observer: Exercise the measured build or the public engine playback command.
    """
    import time

    with tempfile.TemporaryDirectory(dir="/var/tmp") as temporary:
        project = Path(temporary)
        project.chmod(0o755)
        game = project / "out/Island"
        paks = game / "Content/Paks"
        paks.mkdir(parents=True)
        (paks / "Island.utoc").write_bytes(b"fixture")
        client = game / "Binaries/Linux/IslandMatchClient"
        client.parent.mkdir(parents=True)
        shutil.copy2("/bin/sleep", client)
        expected = (
            "-SquadReviewReplay" if with_observer else "-ExecCmds=demoplay Submitted"
        )
        path = (
            "/tmp/submitted.replay"
            if with_observer
            else "/home/player/game-user/Saved/Demos/Submitted.replay"
        )
        (project / "play.sh").write_text(
            f'set -eu\ntest "$(cat {path})" = original-recording\n'
            f'for arg; do if test "$arg" = "{expected}"; then '
            "echo 'Public replay startup verified'; exec /app/pubg/out/Island/Binaries/Linux/IslandMatchClient 15; fi; done\nexit 1\n"
        )
        with private_room(
            project,
            tmp_path / "playback-from-a-fresh-room",
            observe_engine=with_observer,
        ) as room:
            (room.root / "play-1.replay").write_bytes(b"original-recording")
            launch = room.send(1, "launch")
            assert launch["observed_build"] is with_observer
            log = room.root / f"client-1-{launch['launch_id']}.log"
            end = time.monotonic() + 7
            while time.monotonic() < end:
                if log.exists() and "Public replay startup verified" in log.read_text():
                    break
                time.sleep(0.1)
            else:
                pytest.fail(
                    "Public playback did not read the selected replay and receive its flag"
                )
