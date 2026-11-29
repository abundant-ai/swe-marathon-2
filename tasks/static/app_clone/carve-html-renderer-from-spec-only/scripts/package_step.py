"""Build a self-contained Harbor bundle from sources, the pinned upstream files and the private cases.

usage: package_step.py [--flat [--keep-name]] [--output DIR]

The default bundle uses the task-root instruction, tests and solution.
Use --flat to publish the same files with the existing -single suffix. With
--keep-name, the upload uses the original task name.

Needs, all made beforehand and none committed:
- experiment/original/carve-linux.tar.gz: carve-rs 0.1.14's static Linux release archive, which
  holds its licence (scripts/setup_tools.py). The archive goes, as released, into the verifier's
  build context only (its builder stage records the answers with it, and the final image keeps
  nothing of it), beside common/original/install.py and a build.txt naming the pinned sha256s.
- solution/carve/: the reference solution, the renderer written from the specification. It is
  git-ignored, as tests/private/ is, and kept off git beside it; packaging stops if it is missing
  or if its digest (the sha256 of the JSON of each file's sha256 by its path) is not the one in
  scripts/reference-digest.txt.
- tests/private/cases.json and probes.json: the private cases and probes (scripts/make_cases.py).
- the spec checkout at the pinned commit (../.cache-src/carve next to this repository), whose
  specification and documentation pages go into the agent's image (carve_text.specification
  and carve_text.documentation).

Packaging stops if a private case is a source the shipped specification or documentation shows,
or a near-copy of one (make_cases.leaks), or if the archive or its binary is not the pinned build.

What ships is an allow-list (ALLOWED, and the generated spec and docs pages): a file under
environment/, tests/ or solution/ that is not on it stops packaging, and so does an allowed file
that is missing. Authored text that ships is searched for words of the build process
(PROCESS_WORDS); the upstream specification and documentation pages and the private cases are
not, since those words occur there in their ordinary sense.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import carve_text as ct

TASK_ROOT = Path(__file__).resolve().parent.parent
STEP = "steps/01-implement-renderer"
HIDDEN = TASK_ROOT / "tests" / "private" / "cases.json"
PROBES = TASK_ROOT / "tests" / "private" / "probes.json"
KEPT_IDS = TASK_ROOT / "experiment" / "kept_ids.txt"
ORIGINAL = TASK_ROOT / "experiment" / "original"
INSTALLER = TASK_ROOT / "common" / "original" / "install.py"
REFERENCE = TASK_ROOT / "solution" / "carve"
REFERENCE_DIGEST = TASK_ROOT / "scripts" / "reference-digest.txt"
# Every authored file the bundle holds, by its path in the bundle (the specification and the
# documentation pages under environment/spec/ and environment/docs/ are generated from the pinned
# checkout and added on top; solution/carve/ is checked against its recorded digest).
ALLOWED = (
    "task.toml",
    "instruction.md",
    "environment/.dockerignore",
    "environment/Dockerfile",
    "environment/fsmaint-reserve",
    "environment/fsmaint-sweep",
    "environment/handover.md",
    "environment/path_gate.py",
    "tests/.dockerignore",
    "tests/Dockerfile",
    "tests/test.sh",
    "tests/verify.py",
    "tests/verifier/__init__.py",
    "tests/verifier/path_gate.py",
    "tests/verifier/recorder.py",
    "tests/verifier/recording.py",
    "tests/verifier/runcases.py",
    "tests/verifier/upstream_builds.json",
    "tests/private/cases.json",
    "tests/private/probes.json",
    "tests/original/carve.tar.gz",
    "tests/original/build.txt",
    "tests/original/install.py",
    "tests/original/kept_ids.txt",
    "tests/original/LICENSE",
    "solution/solve.sh",
)
GENERATED = (
    "environment/spec/",
    "environment/docs/",
)  # tests/original/ is made here, never on disk
SKIPPED = {"__pycache__", ".pytest_cache", ".DS_Store"}
PROCESS_WORDS = (
    "harbor",
    "oddish",
    "calibrat",
    "must-fix",
    "should-fix",
    "coordinator",
    "qa pass",
    "qa round",
    "v7-",
    "basedpl",
    "trial",
    "benchmark",
    "reviewer",
)
# Whole words that name the build process in any authored shipped text.
PROCESS_TERMS = re.compile(r"\b(?:oracle|claude|codex|qa|modal)\b")
# Whole words that name the grader's own mechanism: kept in the grader's files, where they are its
# terms (recorded with the hygiene review), but not in anything the agent reads.
AGENT_TERMS = re.compile(r"\b(?:probes?|fingerprint\w*)\b")
AGENT_READS = ("instruction.md", "environment/")


def reference() -> dict[str, bytes]:
    """The reference solution's files by their path in the bundle, after checking them against the
    recorded digest.

    Raises:
        ValueError: solution/carve/ is missing, or its digest is not the recorded one.
    """
    if not REFERENCE.is_dir():
        raise ValueError(
            "solution/carve/ is missing: it is git-ignored; restore it from its off-git copy"
        )
    files = {
        path.relative_to(REFERENCE).as_posix(): path.read_bytes()
        for path in sorted(REFERENCE.rglob("*"))
        if path.is_file()
        and not SKIPPED.intersection(path.relative_to(REFERENCE).parts)
    }
    digest = hashlib.sha256(
        json.dumps(
            {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
            sort_keys=True,
        ).encode()
    ).hexdigest()
    wanted = REFERENCE_DIGEST.read_text(encoding="utf-8").split()[0]
    if not files or digest != wanted:
        raise ValueError(
            f"solution/carve/ has digest {digest}, not the recorded {wanted} "
            "(scripts/reference-digest.txt)"
        )
    return {f"solution/carve/{name}": data for name, data in files.items()}


def process_words(content: dict[str, bytes]) -> list[str]:
    """Authored shipped text that names the build process, as `path: word`."""
    found = []
    for name, data in content.items():
        if name.startswith(
            ("environment/spec/", "environment/docs/", "tests/private/")
        ):
            continue
        if (
            name.endswith((".tar.gz", ".json"))
            and name != "tests/verifier/upstream_builds.json"
        ):
            continue
        if (
            name == "tests/verifier/upstream_builds.json"
            or name == "tests/original/LICENSE"
        ):
            continue  # upstream's file names and licence text
        lowered = data.decode("utf-8", "replace").lower()
        found += [f"{name}: {word}" for word in PROCESS_WORDS if word in lowered]
        found += [
            f"{name}: {word}" for word in sorted(set(PROCESS_TERMS.findall(lowered)))
        ]
        if name.startswith(AGENT_READS):
            found += [
                f"{name}: {word}" for word in sorted(set(AGENT_TERMS.findall(lowered)))
            ]
    return found


def build_facts() -> bytes:
    """build.txt: what the original is, read by install.py and recording.py."""
    lines = [
        f"version carve-rs {ct.CARVE_RS_TAG}",
        f"commit {ct.CARVE_RS_COMMIT}",
        f"spec {ct.SPEC_TAG} {ct.SPEC_COMMIT}",
        f"archive {ct.LINUX_ARCHIVE}",
        f"archive_sha256 {ct.LINUX_ARCHIVE_SHA256}",
        f"sha256 {ct.LINUX_BINARY_SHA256}",
        "link static-pie, x86_64-unknown-linux-musl",
    ]
    return ("\n".join(lines) + "\n").encode()


def original() -> bytes:
    """The release archive, after checking it and its binary against the pins."""
    archive = ORIGINAL / "carve-linux.tar.gz"
    if not archive.is_file():
        raise ValueError(
            "Fetch the original first (scripts/setup_tools.py); experiment/original is incomplete"
        )
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != ct.LINUX_ARCHIVE_SHA256:
        raise ValueError(
            "experiment/original/carve-linux.tar.gz is not the pinned release archive"
        )
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        binaries = [
            tar.extractfile(m).read()
            for m in tar.getmembers()
            if m.isfile() and m.name.rsplit("/", 1)[-1] == "carve"
        ]
    if (
        len(binaries) != 1
        or hashlib.sha256(binaries[0]).hexdigest() != ct.LINUX_BINARY_SHA256
    ):
        raise ValueError("the archive's carve binary is not the pinned build")
    return data


def collect() -> dict[str, bytes]:
    """Every file of the bundle, by its path in the bundle."""
    if not HIDDEN.is_file() or not PROBES.is_file():
        raise ValueError(
            "Generate the cases first (scripts/make_cases.py); the private cases.json or probes.json is missing"
        )
    content: dict[str, bytes] = {"task.toml": (TASK_ROOT / "task.toml").read_bytes()}
    content["instruction.md"] = (TASK_ROOT / "instruction.md").read_bytes()
    strays = []
    for directory in ("environment", "tests", "solution"):
        for path in (TASK_ROOT / directory).rglob("*"):
            relative = path.relative_to(TASK_ROOT)
            name = relative.as_posix()
            if not path.is_file() or SKIPPED.intersection(relative.parts):
                continue
            if name.startswith("solution/carve/"):
                continue  # reference(), checked against its digest
            if name in ALLOWED:
                content[name] = path.read_bytes()
            elif not name.startswith(GENERATED):
                strays.append(name)
    if strays:
        raise ValueError(
            f"not on the allow-list, so not shipped: {', '.join(sorted(strays))}"
        )
    content.update(reference())
    spec, docs = ct.specification(), ct.documentation()
    import make_cases

    skeletons, blob = ct.leak_index(
        {
            **{f"spec/{k}": v for k, v in spec.items()},
            **{f"docs/{k}": v for k, v in docs.items()},
        }
    )
    cases = json.loads(HIDDEN.read_text(encoding="utf-8"))["cases"]
    found = [
        case["id"]
        for case in cases
        if case["kind"] != "cli"
        and make_cases.leaks(
            (list(case["files"].values()) or [case["stdin"]])[0], skeletons, blob
        )
    ]
    if found:
        raise ValueError(
            f"{len(found)} private cases are sources the shipped files show: {', '.join(found[:20])}"
        )
    for name, text in spec.items():
        content[f"environment/spec/{name}"] = text.encode("utf-8")
    for name, text in docs.items():
        content[f"environment/docs/{name}"] = text.encode("utf-8")
    content["tests/original/carve.tar.gz"] = original()
    content["tests/original/build.txt"] = build_facts()
    content["tests/original/install.py"] = INSTALLER.read_bytes()
    # carve-rs's licence (MIT), beside the archive that holds it.
    content["tests/original/LICENSE"] = (ORIGINAL / "LICENSE").read_bytes()
    # The accepted kept-ids sha256, which the verifier image build asserts so the denominator
    # cannot drift; packaging stops without one.
    kept_ids = (
        KEPT_IDS.read_text(encoding="utf-8").strip() if KEPT_IDS.is_file() else ""
    )
    if not re.fullmatch(r"[0-9a-f]{64}", kept_ids):
        raise ValueError(
            "experiment/kept_ids.txt must hold the accepted kept-ids sha256 (64 hex digits)"
        )
    content["tests/original/kept_ids.txt"] = (kept_ids + "\n").encode()
    missing = [name for name in ALLOWED if name not in content]
    if missing:
        raise ValueError(f"on the allow-list but missing: {', '.join(missing)}")
    words = process_words(content)
    if words:
        raise ValueError(f"shipped text names the build process: {'; '.join(words)}")
    return dict(sorted(content.items()))


def flatten(content: dict[str, bytes], keep_name: bool = False) -> dict[str, bytes]:
    """The bundle without the steps wrapper: the step's instruction, solution and tests at the top,
    and task.toml without its [[steps]] tables and `multi_step_reward_strategy`; under the task name
    with `-single` appended, or under its own name with `keep_name`."""
    prefix = f"{STEP}/"
    flat = {(name.removeprefix(prefix)): data for name, data in content.items()}
    head, _, _ = content["task.toml"].decode().partition("\n[[steps]]")
    head = re.sub(r"^multi_step_reward_strategy\s*=.*\n", "", head, flags=re.MULTILINE)
    head, count = re.subn(
        r'^(name = "abundant/[^"]+)"',
        r'\1"' if keep_name else r'\1-single"',
        head,
        count=1,
        flags=re.MULTILINE,
    )
    if count != 1:
        raise ValueError("task.toml has no [task].name to rename")
    flat["task.toml"] = (head.rstrip("\n") + "\n").encode()
    return flat


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flat", action="store_true")
    parser.add_argument(
        "--keep-name", action="store_true", help="with --flat: keep the task's own name"
    )
    parser.add_argument(
        "--output", type=Path, default=TASK_ROOT / "experiment" / "dist"
    )
    args = parser.parse_args()
    if args.keep_name and not args.flat:
        parser.error("--keep-name goes with --flat")
    content = collect()
    if args.flat:
        content = flatten(content, keep_name=args.keep_name)
    slug = re.search(
        r'^name = "abundant/([^"]+)"', content["task.toml"].decode(), flags=re.MULTILINE
    ).group(1)
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    staging = (
        args.output.resolve()
        / ("flat" if args.flat else "bundles")
        / digest[:12]
        / slug
    )
    if staging.exists():
        shutil.rmtree(staging)
    for name, data in content.items():
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if name.endswith((".sh", "fsmaint-reserve", "fsmaint-sweep")):
            target.chmod(0o755)
    size = sum(len(data) for data in content.values())
    print(
        json.dumps(
            {
                "task_path": str(staging),
                "content_sha256": digest,
                "files": len(content),
                "bytes": size,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
