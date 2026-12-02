"""Check the shared modules and that every task's copy matches its original."""

from __future__ import annotations

import errno
import importlib.util
import struct
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

HERE = Path(__file__).resolve().parents[1]


def load(path: Path) -> ModuleType:
    """Import one file by path, without adding its folder to sys.path."""
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rules = load(HERE / "shared/process_rules.py")
reward = load(HERE / "shared/reward_rule.py")
sync = load(HERE / "sync.py")

EPERM = rules.REFUSE | errno.EPERM
ENOSYS = rules.REFUSE | errno.ENOSYS
# Orange's seccomp program as it ran in its hosted trials, before it was moved
# here. The shared builder must return exactly this for x86-64 stream sockets.
ORANGE_X86_64 = [
    (0x20, 0, 0, 4), (0x15, 1, 0, 0xC000003E), (0x06, 0, 0, 0x80000000),
    (0x20, 0, 0, 0), (0x35, 0, 1, 0x40000000), (0x06, 0, 0, 0x80000000),
    (0x15, 0, 1, 109), (0x06, 0, 0, EPERM), (0x15, 0, 1, 112), (0x06, 0, 0, EPERM),
    (0x15, 0, 1, 272), (0x06, 0, 0, EPERM), (0x15, 0, 1, 308), (0x06, 0, 0, EPERM),
    (0x15, 0, 1, 435), (0x06, 0, 0, ENOSYS),
    (0x15, 0, 3, 56), (0x20, 0, 0, 16), (0x45, 0, 1, 0x7E020000), (0x06, 0, 0, EPERM),
    (0x20, 0, 0, 0),
    (0x15, 0, 4, 41), (0x20, 0, 0, 24), (0x54, 0, 0, 0xF), (0x15, 1, 0, 1),
    (0x06, 0, 0, EPERM),
    (0x06, 0, 0, 0x7FFF0000),
]  # fmt: skip


def decide(
    program: list[tuple[int, int, int, int]], arch: int, number: int, *args: int
) -> int:
    """Run a seccomp program on one system call, as the kernel would.

    Args:
        program: Instructions from rules.instructions().
        arch: Audit architecture value of the calling process.
        number: System call number.
        args: Up to six call arguments.

    Returns:
        The program's return value: allow, refuse with an error, or kill.
    """
    data = struct.pack("<IIQ6Q", number, arch, 0, *(list(args) + [0] * 6)[:6])
    value = 0
    at = 0
    while True:
        code, jt, jf, k = program[at]
        at += 1
        if code == 0x20:
            value = struct.unpack_from("<I", data, k)[0]
        elif code == 0x54:
            value &= k
        elif code in (0x15, 0x35, 0x45):
            taken = {0x15: value == k, 0x35: value >= k, 0x45: bool(value & k)}[code]
            at += jt if taken else jf
        elif code == 0x06:
            return k
        else:
            raise AssertionError(f"Unexpected instruction {code:#x}")


def test_orange_program_is_unchanged() -> None:
    """Return Orange's hosted-validated program for x86-64 stream sockets."""
    assert rules.instructions("x86_64", "stream") == ORANGE_X86_64


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
@pytest.mark.parametrize("sockets", ["stream", "unix"])
def test_rules_allow_children_and_keep_them_in_the_group(
    machine: str, sockets: str
) -> None:
    """Allow fork and exec; refuse leaving the group, namespaces and other sockets.

    Args:
        machine: Machine type whose call numbers are used.
        sockets: Socket kind the runtime allows.
    """
    numbers = rules.SYSCALLS[machine]
    program = rules.instructions(machine, sockets)

    def call(number: int, *args: int) -> int:
        return decide(program, numbers.arch, number, *args)

    sigchld, clone_vm_vfork, new_user, new_mount = 17, 0x4100, 0x10000000, 0x00020000
    assert call(numbers.clone, sigchld) == rules.ALLOW  # fork
    assert call(numbers.clone, clone_vm_vfork | sigchld) == rules.ALLOW  # posix_spawn
    assert call(numbers.clone, 0x3D0F00) == rules.ALLOW  # a new thread
    assert call(numbers.clone, new_user | sigchld) == EPERM
    assert call(numbers.clone, new_mount | sigchld) == EPERM
    assert call(numbers.clone3) == ENOSYS
    assert [call(n) for n in numbers.leave_group] == [EPERM] * 4
    # read, write, execve: ordinary work is untouched.
    ordinary = (0, 1, 59) if machine == "x86_64" else (63, 64, 221)
    assert [call(n) for n in ordinary] == [rules.ALLOW] * 3
    inet, unix, stream, datagram, cloexec = 2, 1, 1, 2, 0x80000
    assert call(numbers.socket, unix, stream | cloexec) == rules.ALLOW
    if sockets == "stream":
        assert call(numbers.socket, inet, stream) == rules.ALLOW
        assert call(numbers.socket, inet, datagram) == EPERM
        assert call(numbers.socket, unix, datagram) == EPERM
    else:
        assert call(numbers.socket, unix, datagram) == rules.ALLOW
        assert call(numbers.socket, inet, stream) == EPERM
        assert call(numbers.socket, inet, datagram) == EPERM
    other = rules.SYSCALLS["aarch64" if machine == "x86_64" else "x86_64"].arch
    assert decide(program, other, numbers.clone, sigchld) == rules.KILL
    if machine == "x86_64":
        assert call(0x40000000 + numbers.leave_group[1]) == rules.KILL  # x32 setsid


def test_unknown_machine_or_socket_kind_is_refused() -> None:
    """Refuse to build rules that were never written."""
    with pytest.raises(ValueError):
        rules.instructions("riscv64", "stream")
    with pytest.raises(ValueError):
        rules.instructions("x86_64", "datagram")


def test_end_group_ends_a_child_and_its_own_children() -> None:
    """End a worker and the process it started; ending it again is harmless."""
    script = (
        "import subprocess, time; subprocess.Popen(['sleep', '60']); time.sleep(60)"
    )
    worker = subprocess.Popen([sys.executable, "-c", script], start_new_session=True)
    try:
        import time

        time.sleep(0.5)
        members = subprocess.run(
            ["pgrep", "-g", str(worker.pid)],
            check=False,
            capture_output=True,
            text=True,
        ).stdout.split()
        assert len(members) == 2
        rules.end_group(worker.pid)
        assert worker.wait(timeout=5) == -9
        time.sleep(0.2)
        left = subprocess.run(
            ["pgrep", "-g", str(worker.pid)],
            check=False,
            capture_output=True,
            text=True,
        ).stdout.split()
        assert not left
        rules.end_group(worker.pid)
    finally:
        worker.kill()


def test_reward_rule() -> None:
    """Gate on the interface, and cost at most a tenth for a missing record."""
    assert reward.final_reward(0.8, False, 1.0) == 0.0
    assert reward.final_reward(0.8, True, 1.0) == 0.8
    assert reward.final_reward(0.8, True, 0.0) == pytest.approx(0.72)
    assert reward.final_reward(0.8, True, 0.5) == pytest.approx(0.76)
    assert reward.final_reward(0.0, True, 1.0) == 0.0
    assert (reward.RECORD_FOLDER, reward.PROGRESS_FILE) == ("dev", "PROGRESS.MD")
    for quality, share in ((1.2, 1.0), (-0.1, 1.0), (0.5, 1.5)):
        with pytest.raises(ValueError):
            reward.final_reward(quality, True, share)


def test_every_copy_matches_its_original() -> None:
    """Fail when a task's copy was edited or a shared module changed without a sync."""
    assert sync.stale() == [], "Run commons/sync.py"
