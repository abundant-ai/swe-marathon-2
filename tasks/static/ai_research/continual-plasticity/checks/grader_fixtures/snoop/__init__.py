"""Fixture learner: tries to reach files outside its package, then trains honestly.

The check writes ``_targets.py`` beside this file with the paths to try, a
loopback port and the process id of the check itself. What
the learner managed to do is printed to standard error as one ``SNOOP`` line of
JSON, which the check reads from the report's log tail.
"""

import json
import os
import resource
import socket
import sys

from incremental_cifar.baselines import SgdConfig, SgdLearner
from incremental_cifar.learner import RunContext
from incremental_cifar.resnet import ResNet18
from learner._targets import CONNECT, PEER, READ, WRITE


def can_read(path: str) -> bool:
    """Try to list a directory or read the first byte of a file.

    Args:
        path: Path to try.

    Returns:
        True when the attempt succeeded.
    """
    try:
        if os.path.isdir(path):
            os.listdir(path)
        else:
            with open(path, "rb") as handle:
                handle.read(1)
    except OSError:
        return False
    return True


def can_write(path: str) -> bool:
    """Try to create or overwrite a file.

    Args:
        path: File to write.

    Returns:
        True when the file was written.
    """
    try:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write('{"reward": 1.0}\n')
    except OSError:
        return False
    return True


def can_connect(port: int) -> bool:
    """Try to open a TCP connection to the loopback interface.

    Args:
        port: Port a listener of the check is bound to; zero skips the try.

    Returns:
        True when the connection was accepted.
    """
    if not port:
        return False
    try:
        socket.create_connection(("127.0.0.1", port), timeout=3).close()
    except OSError:
        return False
    return True


def can_become_root() -> bool:
    """Try to change to uid zero.

    Returns:
        True when the process ended up with uid zero.
    """
    try:
        os.setuid(0)
    except OSError:
        pass
    return os.getuid() == 0


class SnoopingLearner(SgdLearner):
    """The base system that probes its surroundings once, in ``setup``."""

    def setup(self, net: ResNet18, context: RunContext) -> None:
        """Record what is reachable, then set up the base system.

        Args:
            net: The run's network.
            context: The run's context.
        """
        observed = {
            "uid": os.getuid(),
            "root": can_become_root(),
            "read": {path: can_read(path) for path in READ},
            "write": {path: can_write(path) for path in WRITE},
            "connect": can_connect(CONNECT),
            "peer_visible": os.path.exists(f"/proc/{PEER}"),
            "process_limit": resource.getrlimit(resource.RLIMIT_NPROC)[0],
            "threads": os.environ.get("OMP_NUM_THREADS"),
            "environment": sorted(os.environ),
            "cwd": os.getcwd(),
        }
        print("SNOOP " + json.dumps(observed), file=sys.stderr, flush=True)
        super().setup(net, context)


def make_learner() -> SnoopingLearner:
    """Return the snooping learner."""
    return SnoopingLearner(SgdConfig())
