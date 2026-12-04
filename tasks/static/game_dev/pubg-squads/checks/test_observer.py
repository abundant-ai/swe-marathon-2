"""Author controls for transferring a private read-only observer and consuming its measures."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from verifier.application.observer import add_observer, measurement


def test_content_only_observer_uses_the_new_package(tmp_path: Path) -> None:
    """Exercise the plugin, archive and launch handoff without requiring a licensed editor.

    Args:
        tmp_path: Disposable engine command fixture and project with spaces in its path.
    """
    project = tmp_path / "content only"
    project.mkdir()
    (project / "BattleRoyale.uproject").write_text('{"FileVersion":3}')
    add_observer(project)
    wrapper = 'cd -- "$(dirname -- "$0")"\nexport GAME_PROFILE=client-local\nexec bash "build/seat/Game.sh" "$@"\n'
    (project / "play.sh").write_text(wrapper)
    (project / "build.sh").write_text(
        "set -eu\ntest -f Plugins/SquadPlayObserve/Binaries/Linux/editor-module\n"
        "mkdir -p build/seat\ncp .observed-game-*/archive/Linux/*.sh build/seat/Game.sh\n"
    )
    engine = tmp_path / "engine"
    uat = engine / "Engine/Build/BatchFiles/RunUAT.sh"
    uat.parent.mkdir(parents=True)
    uat.write_text(
        "#!/bin/bash\nset -eu\n"
        'case "$1" in\n'
        'BuildPlugin) for p in "$@"; do case "$p" in -Package=*) dest="${p#*=}";; esac; done\n'
        '  mkdir -p "$dest/Binaries/Linux"; touch "$dest/Binaries/Linux/editor-module";;\n'
        "BuildCookRun) test -f Plugins/SquadPlayObserve/Binaries/Linux/editor-module\n"
        '  for p in "$@"; do case "$p" in -archivedirectory=*) dest="${p#*=}";; esac; done\n'
        '  mkdir -p "$dest/Linux"; echo \'printf "%s\\n" "$@"\' > "$dest/Linux/My Custom Game.sh";;\n'
        "*) exit 2;;\nesac\n"
    )
    uat.chmod(0o755)
    script = (
        Path(__file__).resolve().parents[1]
        / "tests/verifier/application/build_blueprint.sh"
    )
    subprocess.run(
        ["bash", str(script)],
        cwd=project,
        env={**os.environ, "UE_ROOT": str(engine)},
        check=True,
    )
    assert (project / "play.sh").read_text() == wrapper
    result = subprocess.run(
        ["bash", str(project / "play.sh"), "-windowed", "-Name=Blue Team"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.splitlines() == ["-windowed", "-Name=Blue Team"]


def test_install_and_measurement(tmp_path: Path) -> None:
    """Keep project plugin choices and skip invalid or missing process measurements.

    Args:
        tmp_path: Fresh throwaway descriptor and private probe directory.
    """
    descriptor = tmp_path / "BattleRoyale.uproject"
    descriptor.write_text(
        json.dumps(
            {"FileVersion": 3, "Plugins": [{"Name": "Original", "Enabled": True}]}
        )
    )
    add_observer(tmp_path)
    assert [p["Name"] for p in json.loads(descriptor.read_text())["Plugins"]] == [
        "Original",
        "SquadPlayObserve",
    ]
    assert (tmp_path / "Plugins/SquadPlayObserve/SquadPlayObserve.uplugin").is_file()
    assert measurement(tmp_path) is None
    sample = tmp_path / "sample.json"
    sample.write_text("[]")
    assert measurement(tmp_path) is None
    datum = {"seq": 1, "roster": [], "pawns": []}
    sample.write_text(json.dumps(datum))
    assert measurement(tmp_path) == datum
    sample.unlink()
    sample.symlink_to(descriptor)
    assert measurement(tmp_path) is None


@pytest.mark.skipif(
    sys.platform != "linux", reason="Linux build-cache ownership and copy semantics"
)
def test_build_caches_are_independent(tmp_path: Path) -> None:
    """Each build receives the original engine input and a separate home.

    Args:
        tmp_path: Temporary author-side fixture, independent of the installed Unreal Engine.
    """
    from verifier.application.build import private_build_files

    engine = tmp_path / "stock-engine"
    rel = Path("Engine/Programs/UnrealBuildTool/settings")
    (engine / rel).parent.mkdir(parents=True)
    (engine / rel).write_text("original")
    staging = Path("Engine/Programs/AutomationTool/Saved")
    (engine / staging).mkdir(parents=True)
    first = private_build_files(tmp_path / "first", engine, os.getuid(), os.getgid())
    (first / rel).write_text("first build")
    (first / "home/session").touch()
    (first / staging / "ResponseFiles").mkdir()
    (first / staging / "ResponseFiles/PakListIoStore_BattleRoyale-Linux.txt").touch()
    second = private_build_files(tmp_path / "second", engine, os.getuid(), os.getgid())
    assert (second / rel).read_text() == (engine / rel).read_text() == "original"
    assert not (second / "home/session").exists()
    assert not (second / staging / "ResponseFiles").exists()
    assert not (engine / staging / "ResponseFiles").exists()


@pytest.mark.skipif(
    sys.platform != "linux", reason="Uses Linux socket peer credentials"
)
def test_reports_are_bound_to_a_live_seat(tmp_path: Path) -> None:
    """Keep the last fresh report from the designated seat across duplicate and unrelated input.

    Args:
        tmp_path: Supervisor-only storage for the seat's last measurement.
    """
    import tempfile
    import time

    from verifier.application.report_channel import collect_reports, report_socket

    publisher = (
        "import socket, sys\n"
        "for line in sys.stdin:\n"
        " with socket.socket(socket.AF_UNIX) as conn:\n"
        "  conn.connect(sys.argv[1]); conn.sendall(line.encode())\n"
        ' print("sent", flush=True)\n'
    )
    with tempfile.TemporaryDirectory(prefix="sqd-channel-") as td:
        endpoint = Path(td) / "native.sock"
        with (
            report_socket(endpoint) as listener,
            subprocess.Popen(
                [sys.executable, "-u", "-c", publisher, str(endpoint)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            ) as seat,
        ):
            try:
                # Docker Desktop runs the x86 control under Rosetta. Use the executable
                # that this kernel actually assigned to the trusted test process.
                expected_executable = Path(f"/proc/{seat.pid}/exe")
                with collect_reports(
                    listener, tmp_path, seat.pid, os.getuid(), expected_executable
                ):
                    assert seat.stdin is not None and seat.stdout is not None
                    first = {"seq": 2, "roster": [], "pawns": []}
                    seat.stdin.write(json.dumps(first) + "\n")
                    seat.stdin.flush()
                    assert seat.stdout.readline().strip() == "sent"
                    deadline = time.monotonic() + 2
                    while measurement(tmp_path) is None and time.monotonic() < deadline:
                        time.sleep(0.02)
                    received = measurement(tmp_path)
                    assert received is not None and received["host_received_ns"] > 0
                    assert {k: received[k] for k in first} == first
                    seat.stdin.write(json.dumps({**first, "seq": 1}) + "\n")
                    seat.stdin.flush()
                    assert seat.stdout.readline().strip() == "sent"
                    other = subprocess.run(
                        [sys.executable, "-c", publisher, str(endpoint)],
                        input=json.dumps({**first, "seq": 3}) + "\n",
                        text=True,
                        capture_output=True,
                        check=False,
                        timeout=3,
                    )
                    assert other.returncode == 0 or any(
                        message in other.stderr
                        for message in ("BrokenPipeError", "ConnectionResetError")
                    )
                    time.sleep(0.12)
                    assert measurement(tmp_path) == received
                    past = time.time() - 4
                    os.utime(tmp_path / "sample.json", (past, past))
                    assert measurement(tmp_path) is None
            finally:
                seat.terminate()


def test_instrumented_launcher_resolves_native_staged_player(tmp_path: Path) -> None:
    """Identify the game executable beside Unreal's cooked content in an ordinary Linux package.

    Args:
        tmp_path: Disposable staging directory with a real host executable or an ELF fixture.
    """
    from verifier.application.room import staged_players

    stage = tmp_path / "out/Linux/BattleRoyale"
    paks = stage / "Content/Paks"
    paks.mkdir(parents=True)
    (paks / "game.utoc").write_bytes(b"fixture")
    player = stage / "Binaries/Linux/BattleRoyale-Linux-Shipping"
    player.parent.mkdir(parents=True)
    player.write_bytes(b"\x7fELF" + bytes(128))
    player.chmod(0o755)
    (player.parent / "CrashReportClient").write_bytes(b"other asset")
    client = player.with_name("IslandMatchClient-Linux-Shipping")
    client.write_bytes(player.read_bytes())
    client.chmod(0o755)
    assert staged_players(tmp_path) == {player.resolve(), client.resolve()}
