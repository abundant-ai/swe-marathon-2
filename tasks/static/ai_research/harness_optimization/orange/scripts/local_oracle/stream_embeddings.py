"""Stream native embedding timings while the author-side verifier is alive."""

from __future__ import annotations

import argparse
import json
import os
import signal
import time
from pathlib import Path

import logfire


def alive(pid: int) -> bool:
    """Check the recorded local verifier process without sending a signal.

    Args:
        pid: Process created by this profiling run.

    Returns:
        Whether the process still exists.
    """
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def main() -> None:
    """Export each completed embedding request and cumulative throughput.

    The credential stays in this trusted observer. At verifier exit, terminate
    only this run's explicitly supplied embedding process group and flush traces.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--embedding-log", type=Path, required=True)
    parser.add_argument("--verifier-pid", type=int, required=True)
    parser.add_argument("--embedding-pid", type=int, required=True)
    args = parser.parse_args()
    logger = logfire.configure(
        send_to_logfire=True,
        console=False,
        metrics=False,
        service_name="swem2-orange-local-embedding",
        inspect_arguments=False,
        resource_attributes={"profile_run_id": args.output.name},
    )
    requests = texts = 0
    seconds = 0.0
    with args.embedding_log.open() as source:
        while True:
            line = source.readline()
            if line:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if "texts" not in row or "seconds" not in row:
                    continue
                requests += 1
                texts += row["texts"]
                seconds += row["seconds"]
                logger.info(
                    "embedding.request.completed",
                    **row,
                    requests_completed=requests,
                    total_texts=texts,
                    total_inference_seconds=seconds,
                )
                (args.output / "embedding-progress.json").write_text(
                    json.dumps(
                        {
                            "requests": requests,
                            "texts": texts,
                            "inference_seconds": seconds,
                            "texts_per_inference_second": texts / seconds,
                        },
                        indent=2,
                    )
                )
            elif alive(args.verifier_pid):
                time.sleep(1)
            else:
                break
    logfire.force_flush(timeout_millis=30000)
    if alive(args.embedding_pid):
        os.killpg(args.embedding_pid, signal.SIGTERM)


if __name__ == "__main__":
    main()
