"""Grade reference controls through the packaged verifier image.

Run after scripts/package_task.py. Builds both images from the package, checks the
sealed service in the development image, then grades the oracle, the untouched
starter, an empty delivery and single-change mutants with the real tests/test.sh,
each in a fresh container. Results go to experiment/local-baselines.json.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "experiment/dist/swe-m2_game-development_nine-floors"
DEV, TESTS = "nine-floors-v2-dev", "nine-floors-v2-tests"
MUTANTS = {
    "chase-probability": (
        "logic.py",
        r"close_to_player, dice\.uniform\(_rng\) < 0\.7\)",
        "close_to_player, dice.uniform(_rng) < 0.75)",
    ),
    "armour-defence": (
        "util/game_logic_utils.py",
        r"state\.inventory\.armour \* 0\.08",
        "state.inventory.armour * 0.1",
    ),
    "spawn-roll-cells": ("dice.py", r"^SPAWN = 5 ", "SPAWN = 44 "),
    "hunger-threshold": ("logic.py", r"new_hunger > 30", "new_hunger > 25"),
    "night-blend": (
        "render.py",
        r"night = night_pixels \* 0\.5 \+ 0\.5 \* night",
        "night = night_pixels * 0.4 + 0.6 * night",
    ),
}
SEALED_PROBE = """
set -u
for i in $(seq 1 120); do python -c 'import sys, ninefloors; sys.exit(0 if ninefloors.ping() else 1)' 2>/dev/null && break; sleep 1; done
python -c 'import sys, ninefloors; sys.exit(0 if ninefloors.ping() else 1)' || { echo SERVICE-DOWN; exit 1; }
if ls /opt/reference >/dev/null 2>&1 || cat /opt/reference/app/refgame/logic.pyc >/dev/null 2>&1; then echo READABLE; exit 1; fi
pid=$(pgrep -u keeper -f refgame.serve | head -1)
test -n "$pid" || { echo SERVICE-NOT-KEEPER; exit 1; }
if cat /proc/$pid/environ >/dev/null 2>&1 || head -c 1 /proc/$pid/mem >/dev/null 2>&1; then echo PROC-READABLE; exit 1; fi
test "$(stat -c %U /app/game)" = root || { echo GAME-DIR-NOT-ROOT; exit 1; }
echo SEALED
"""


def sh(*command: str, check: bool = True) -> subprocess.CompletedProcess:
    """Run a command and capture its output.

    Args:
        *command: Program and arguments.
        check: Raise when the command fails.

    Returns:
        The completed process.
    """
    return subprocess.run(command, capture_output=True, text=True, check=check)


def grade(name: str, game: Path | None) -> dict:
    """Run the packaged verifier on one delivery in a fresh container.

    Args:
        name: Label for the control.
        game: Directory to deliver as /app/game, or None to deliver nothing.

    Returns:
        The verifier's exit code, metrics and a summary of failed sessions.
    """
    container = f"nf-grade-{name}"
    sh("docker", "rm", "-f", container, check=False)
    sh(
        "docker",
        "create",
        "--name",
        container,
        "--network",
        "none",
        TESTS,
        "bash",
        "/tests/test.sh",
    )
    if game is not None:
        sh("docker", "cp", f"{game}/.", f"{container}:/app/game/")
    run = sh("docker", "start", "-a", container, check=False)
    with tempfile.TemporaryDirectory() as work:
        sh("docker", "cp", f"{container}:/logs/verifier/.", work, check=False)
        out = Path(work)
        metrics = (
            json.loads((out / "metrics.json").read_text())
            if (out / "metrics.json").exists()
            else {}
        )
        sessions = (
            json.loads((out / "sessions.json").read_text())
            if (out / "sessions.json").exists()
            else []
        )
        reward_file = (
            (out / "reward.txt").read_text() if (out / "reward.txt").exists() else None
        )
    sh("docker", "rm", "-f", container, check=False)
    failed = [s for s in sessions if not s["passed"]]
    return {
        "exit": run.returncode,
        "reward_file": reward_file,
        "metrics": metrics,
        "failed_by_family": dict(Counter(s["family"] for s in failed)),
        "first_failures": [f"{s['name']}: {s['reason']}" for s in failed[:3]],
    }


def controls(work: Path) -> dict[str, Path | None]:
    """Build the delivery directories for every control.

    Args:
        work: Scratch directory.

    Returns:
        Control names mapped to the directory delivered for each.

    Raises:
        RuntimeError: A mutant's pattern no longer matches the reference source.
    """
    oracle = work / "oracle"
    sh(sys.executable, str(PACKAGE / "solution/oracle.py"), str(oracle))
    starter = work / "starter"
    starter.mkdir()
    shutil.copy(PACKAGE / "environment/game.py", starter / "game.py")
    out: dict[str, Path | None] = {
        "oracle": oracle,
        "starter": starter,
        "nothing-delivered": None,
    }
    for name, (file, pattern, replacement) in MUTANTS.items():
        target = work / f"mutant-{name}"
        shutil.copytree(oracle, target)
        source = target / "refgame" / file
        text, count = re.subn(
            pattern, replacement, source.read_text(), flags=re.MULTILINE
        )
        if not count:
            raise RuntimeError(f"mutant {name} no longer applies")
        source.write_text(text)
        out[f"mutant-{name}"] = target
    return out


def main() -> int:
    """Build, probe and grade; write the results file.

    Returns:
        Zero when the oracle scores 1, the starter and the empty delivery score 0,
        and the sealed service holds; one otherwise.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-build", action="store_true")
    args = parser.parse_args()
    if not args.skip_build:
        for tag, context in ((DEV, "environment"), (TESTS, "tests")):
            subprocess.run(
                ["docker", "build", "-q", "-t", tag, str(PACKAGE / context)], check=True
            )
    sh("docker", "rm", "-f", "nf-dev-probe", check=False)
    sh("docker", "run", "-d", "--name", "nf-dev-probe", "--network", "none", DEV)
    probe = sh(
        "docker",
        "exec",
        "-u",
        "dev",
        "nf-dev-probe",
        "sh",
        "-c",
        SEALED_PROBE,
        check=False,
    )
    sh("docker", "rm", "-f", "nf-dev-probe", check=False)
    results: dict = {
        "sealed_service": probe.stdout.strip().splitlines()[-1]
        if probe.stdout.strip()
        else "NO-OUTPUT"
    }
    with tempfile.TemporaryDirectory() as work:
        for name, game in controls(Path(work)).items():
            results[name] = grade(name, game)
            print(name, json.dumps(results[name]["metrics"]), flush=True)
    (ROOT / "experiment/local-baselines.json").write_text(
        json.dumps(results, indent=1) + "\n"
    )
    good = (
        results["sealed_service"] == "SEALED"
        and results["oracle"]["metrics"].get("reward") == 1.0
        and results["starter"]["metrics"].get("reward") == 0.0
        and results["nothing-delivered"]["metrics"].get("reward") == 0.0
    )
    print("sealed service:", results["sealed_service"], "| controls ok:", good)
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
