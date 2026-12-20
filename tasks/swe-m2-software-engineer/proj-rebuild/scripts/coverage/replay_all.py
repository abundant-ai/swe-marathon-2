"""Replays every kept record of a dataset with the installed PROJ (here the coverage build), with
the grid CDN served for the network records, so the build's .gcda counters record what the tests
execute. Prints how many records ran.

    python3 replay_all.py DATASET TESTS_DIR
"""
import json
import os
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import record  # noqa: E402


def one(rid, dataset, work):
    record.replay(rid, dataset, work, "/usr/local/bin", None)
    return rid


def main():
    dataset, tests = sys.argv[1], os.path.abspath(sys.argv[2])
    record.setup(tests)
    from verifier.cdn import Server
    rids = [os.path.basename(json.loads(l)["record"])[:-len(".json.gz")]
            for l in open(os.path.join(dataset, "tests.jsonl"))]
    work = tempfile.mkdtemp(prefix="cov-")
    with Server(os.path.join(dataset, "cdn")), \
            ProcessPoolExecutor(os.cpu_count(), initializer=record.setup, initargs=(tests,)) as pool:
        n = sum(1 for _ in pool.map(one, rids, [dataset] * len(rids), [work] * len(rids), chunksize=8))
    print(f"replayed {n} records")


if __name__ == "__main__":
    main()
