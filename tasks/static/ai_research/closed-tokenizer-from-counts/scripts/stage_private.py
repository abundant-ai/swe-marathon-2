"""Stage the private, generated material into the task's git-ignored paths.

Usage: python3.12 stage_private.py PRIVATE_DIR

PRIVATE_DIR is the task's private checkout (seeds, v2 rules, generator and their outputs). This
copies:
- PRIVATE_DIR/work/kit_out/                  -> environment/kit/   (the team's files under /app)
- the vendor service, compiled to bytecode, and the v2 tables -> environment/vendor-service/
- PRIVATE_DIR/work/hidden/{requests,gold}.jsonl -> tests/private/
- the v2 counter, an independent implementation (twin_v2.py, with its own tables), the
  hand-worked rule cases, the fuzzer and the agreement check
                                             -> tests/private/oracle/
- the v2 counter and its tables              -> solution/counter/

The bytecode is compiled by the running interpreter, which must be Python 3.12 (the images run
Python 3.12), with unchecked-hash invalidation so the bytes do not depend on file times.
"""

from __future__ import annotations

import py_compile
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent


def fresh(path: Path) -> Path:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    return path


def main(private: str) -> int:
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("run this with Python 3.12: the images run 3.12 bytecode")
    priv = Path(private).resolve()
    tok = priv / "tok"
    work = priv / "work"
    tables = work / "v2" / "v2.tables"
    kit = TASK / "environment" / "kit"
    if kit.exists():
        shutil.rmtree(kit)
    shutil.copytree(work / "kit_out", kit)
    service = fresh(TASK / "environment" / "vendor-service")
    for name, src in (
        ("countd", priv / "vendor" / "countd.py"),
        ("counter_v2", tok / "counter_v2.py"),
    ):
        py_compile.compile(
            str(src),
            cfile=str(service / f"{name}.pyc"),
            dfile=f"{name}.py",
            doraise=True,
            invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
        )
    shutil.copy(tables, service / "v2.tables")
    private_tests = fresh(TASK / "tests" / "private")
    for name in ("requests.jsonl", "gold.jsonl"):
        shutil.copy(work / "hidden" / name, private_tests / name)
    oracle = fresh(private_tests / "oracle")
    for name in (
        "counter_v2.py",
        "agree.py",
        "twin_v2.py",
        "check_rules.py",
        "fuzz_agree.py",
    ):
        shutil.copy(tok / name, oracle / name)
    shutil.copy(tables, oracle / "v2.tables")
    shutil.copy(work / "v2" / "twin.tables", oracle / "twin.tables")
    counter = TASK / "solution" / "counter"
    counter.mkdir(parents=True, exist_ok=True)
    shutil.copy(tok / "counter_v2.py", counter / "counter_v2.py")
    shutil.copy(tables, counter / "v2.tables")
    print("staged", kit, service, private_tests, counter)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
