"""Build the actual release verifier and exercise an oracle in a fresh offline sandbox."""

import argparse
import json
import tarfile
import time
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "experiment/dist/swe-m2_game-development_nine-floors"


def run(mode: str, output: Path, artifact: Path, image_id: str | None) -> None:
    """Validate the release Dockerfile through the same Modal image builder as Harbor.

    Args:
        mode: Build, or run the original game through the offline published verifier.
        output: Local directory for private trial evidence.
        artifact: Compressed contents of /app/game exported by a fresh development solve.
        image_id: Exact previously built image for an identical release, or None to build it.
    """
    output.mkdir(parents=True, exist_ok=True)
    context = DIST / "tests"
    app = modal.App.lookup("nine-floors-release-validation", create_if_missing=True)
    if image_id:
        image = modal.Image.from_id(image_id)
    else:
        image = modal.Image.from_dockerfile(context / "Dockerfile", context_dir=context)
        image.build(app)
    print("Built verifier image", image.object_id, flush=True)
    if mode == "build":
        return
    sandbox = modal.Sandbox.create(
        "sleep",
        "7200",
        app=app,
        image=image,
        gpu="H100",
        cpu=12,
        memory=131072,
        timeout=7400,
        block_network=True,
    )
    try:
        started = time.monotonic()
        sandbox.filesystem.copy_from_local(artifact, "/tmp/solver-game.tar.gz")
        proc = sandbox.exec(
            "sh",
            "-ec",
            "tar -xzf /tmp/solver-game.tar.gz -C /app/game && rm /tmp/solver-game.tar.gz && /tests/test.sh",
        )
        print("Sandbox", sandbox.object_id, flush=True)
        for line in proc.stdout:
            print(line, end="", flush=True)
        proc.wait()
        (output / "stderr.log").write_text(proc.stderr.read())
        pack = sandbox.exec(
            "tar", "-czf", "/tmp/evidence.tar.gz", "-C", "/logs/verifier", "."
        )
        pack.wait()
        bundle = output / "evidence.tar.gz"
        sandbox.filesystem.copy_to_local("/tmp/evidence.tar.gz", bundle)
        with tarfile.open(bundle) as archive:
            archive.extractall(output, filter="data")
        (output / "receipt.json").write_text(
            json.dumps(
                {
                    "image": image.object_id,
                    "sandbox": sandbox.object_id,
                    "exit": proc.returncode,
                    "elapsed_seconds": round(time.monotonic() - started, 2),
                }
            )
        )
        if proc.returncode:
            raise RuntimeError("verifier failed; inspect the retrieved private logs")
        result = json.loads((output / "results.json").read_text())
        reward = float((output / "reward.txt").read_text())
        if (
            reward != 1.0
            or result["metrics"]["reward"] != reward
            or not result["passed"]
        ):
            raise RuntimeError(
                f"Upstream oracle scored {reward} in the release verifier"
            )
    finally:
        sandbox.terminate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("build", "oracle"))
    parser.add_argument("--out", type=Path, default=ROOT / "experiment/live-oracle")
    parser.add_argument(
        "--artifact", type=Path, default=ROOT / "experiment/oracle-artifact.tar.gz"
    )
    parser.add_argument(
        "--image-id", help="Reuse a previously built identical release image"
    )
    args = parser.parse_args()
    with modal.enable_output():
        run(args.mode, args.out, args.artifact, args.image_id)
