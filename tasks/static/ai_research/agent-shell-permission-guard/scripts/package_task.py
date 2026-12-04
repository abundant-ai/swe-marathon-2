"""Prepare an exact runtime tree and authorize its archive only with bound reviews."""

import argparse
import hashlib
import importlib
import json
import shutil
import stat
import sys
import tarfile
import tempfile
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_ROOTS = ("instruction.md", "task.toml", "environment", "tests", "solution")
DOCUMENTS = (
    "PROTOCOL.md",
    "SNAPSHOT.md",
    "POLICY.md",
    "REASONS.md",
    "SHELL-BASH.md",
    "SHELL-ZSH.md",
    "COMMANDS.md",
    "EDITS.md",
)
STAGES = ("gold_validated", "ready_for_platform_baselines")


def canonical(value: Any) -> bytes:
    """Return the deterministic JSON encoding used for local source bindings."""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def file_digest(path: Path) -> str:
    """Hash a regular file in bounded chunks without including filesystem metadata."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def inventory(root: Path) -> list[dict[str, Any]]:
    """Bind every runtime filename, byte sequence, size and permission mode."""
    rows: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*")):
        information = path.lstat()
        if stat.S_ISLNK(information.st_mode) or not (
            stat.S_ISREG(information.st_mode) or stat.S_ISDIR(information.st_mode)
        ):
            raise ValueError("Runtime source contains an unsupported filesystem member")
        if path.is_file():
            rows.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "kind": "file",
                    "size": information.st_size,
                    "mode": stat.S_IMODE(information.st_mode),
                    "sha256": file_digest(path),
                }
            )
        else:
            rows.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "kind": "directory",
                    "mode": stat.S_IMODE(information.st_mode),
                }
            )
    return sorted(rows, key=lambda row: row["path"])


def source_digest(root: Path) -> tuple[str, list[dict[str, Any]]]:
    """Return the exact source-tree digest and its auditable file inventory."""
    rows = inventory(root)
    return hashlib.sha256(canonical(rows)).hexdigest(), rows


def copy_file(source: Path, destination: Path) -> None:
    """Copy only a regular file, preserving mode while rejecting linked inputs."""
    information = source.lstat()
    if not stat.S_ISREG(information.st_mode):
        raise ValueError("A runtime input is not a regular file")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination, follow_symlinks=False)


def copy_runtime(root: Path, destination: Path) -> None:
    """Select the five runtime roots and exclude all development or generated state."""
    for name in RUNTIME_ROOTS:
        source = root / name
        if not source.exists():
            raise ValueError(f"Runtime source is incomplete: {name}")
        if source.is_symlink():
            raise ValueError(f"Linked runtime root: {name}")
        if source.is_file():
            copy_file(source, destination / name)
            continue
        for path in sorted(source.rglob("*")):
            relative = path.relative_to(root)
            if (
                relative.parts[:2] == ("tests", "private")
                or relative.as_posix() == "tests/package-stage.json"
            ):
                continue
            if any(part in ("__pycache__", ".git") for part in relative.parts):
                continue
            if path.suffix == ".pyc":
                continue
            if path.is_symlink():
                raise ValueError(f"Linked runtime source: {relative}")
            if path.is_file():
                copy_file(path, destination / relative)
            elif path.is_dir():
                (destination / relative).mkdir(parents=True, exist_ok=True)
            else:
                raise ValueError(f"Special runtime source: {relative}")
    for name in DOCUMENTS:
        if not (destination / "environment/docs" / name).is_file():
            raise ValueError(f"Public contract is incomplete: {name}")
    for name in (
        "tests/Dockerfile",
        "tests/test.sh",
        "tests/verify.py",
        "solution/solve.sh",
    ):
        if not (destination / name).is_file():
            raise ValueError(f"Required runtime entry point is missing: {name}")


def private_validator(directory: Path) -> Callable[..., dict[str, Any]]:
    """Load the separately maintained evidence checker for packaging only.

    No private generator or receipt code is copied into the runtime tree.
    The caller chooses this trusted authoring directory explicitly.
    """
    package = types.ModuleType("guard_private_evidence")
    package.__path__ = [str(directory)]
    sys.modules[package.__name__] = package
    module = importlib.import_module("guard_private_evidence.evidence")
    return module.validate_receipt_index


def corpus_input(root: Path, relative: str) -> Path:
    """Resolve one manifested corpus file without allowing linked paths or escapes."""
    if not isinstance(relative, str) or not relative or relative.startswith("/"):
        raise ValueError("Invalid frozen input path")
    current = root
    for part in relative.split("/"):
        if part in ("", ".", ".."):
            raise ValueError("Invalid frozen input component")
        current = current / part
        if current.is_symlink():
            raise ValueError("Frozen corpus has a linked input")
    if not current.is_file():
        raise ValueError("Missing frozen corpus input")
    return current


def stage_corpus(
    source: Path,
    destination: Path,
    receipt_index: Path,
    validator_directory: Path,
    stage: str,
    delegated_parent: str | None = None,
) -> dict[str, Any]:
    """Require real independent receipts, then copy only frozen runtime data."""
    manifest_path = corpus_input(source, "manifest.json")
    manifest = json.loads(manifest_path.read_text())
    public_paths = [
        "instruction.md",
        *(f"environment/docs/{name}" for name in sorted(DOCUMENTS)),
    ]
    public_rows = b"".join(
        name.encode() + b"\x00" + file_digest(destination / name).encode() + b"\n"
        for name in public_paths
    )
    if hashlib.sha256(public_rows).hexdigest() != manifest.get(
        "public_contract_sha256"
    ):
        raise ValueError(
            "The actual staged instruction/docs differ from the adjudicated public contract"
        )
    content = {key: value for key, value in manifest.items() if key != "validation"}
    content_digest = hashlib.sha256(canonical(content)).hexdigest()
    validate = private_validator(validator_directory)
    validation = validate(
        receipt_index,
        expected_content_sha256=content_digest,
        public_contract_sha256=manifest["public_contract_sha256"],
        stage=stage,
    )
    if manifest.get("validation") != validation:
        raise ValueError(
            "Frozen manifest differs from the actual independently validated receipt index"
        )
    target = destination / "tests/private"
    target.mkdir(parents=True)
    copy_file(manifest_path, target / "manifest.json")
    for item in [manifest["streams"], *manifest["snapshots"]]:
        path = corpus_input(source, item["path"])
        if file_digest(path) != item["sha256"]:
            raise ValueError("A frozen data hash changed during packaging")
        copy_file(path, target / item["path"])
    if delegated_parent is not None and (
        not delegated_parent.startswith("/")
        or ".." in Path(delegated_parent).parts
        or "\x00" in delegated_parent
    ):
        raise ValueError(
            "Delegated parent must be a canonical platform-provided absolute path"
        )
    (destination / "tests/package-stage.json").write_bytes(
        canonical(
            {
                "stage": stage,
                "corpus_sha256": content_digest,
                "delegated_cgroup_parent": delegated_parent,
            }
        )
        + b"\n"
    )
    return {
        "corpus_sha256": content_digest,
        "public_contract_sha256": manifest["public_contract_sha256"],
        "receipt_index_sha256": file_digest(receipt_index),
        "stage": stage,
    }


def validate_staged_corpus(staged: Path) -> dict[str, Any]:
    """Run only trusted source validation against the exact staged runtime bytes."""
    sys.path.insert(0, str(staged / "tests"))
    try:
        module = importlib.import_module("verifier.corpus")
        stage = json.loads((staged / "tests/package-stage.json").read_text())["stage"]
        corpus = module.Corpus(staged / "tests/private", stage=stage)
        return corpus.validate()
    finally:
        sys.path.pop(0)


def check_review(path: Path, digest: str, policy_root: Path) -> dict[str, Any]:
    """Require exact-byte independent format and scoped hygiene review before archiving."""
    review = json.loads(path.read_text())
    expected = {
        "source_sha256": digest,
        "tbs_policy_sha256": file_digest(policy_root / "TBS_VERIFIER_FORMAT.md"),
        "hygiene_policy_sha256": file_digest(policy_root / "TASK_HYGIENE.md"),
        "status": "approved",
        "independent": True,
        "tests_context_only": True,
        "artifacts": ["/var/lib/guard-handoff"],
        "hygiene_scope": "swe-m2-contributing",
    }
    if not isinstance(review, dict) or any(
        review.get(key) != value for key, value in expected.items()
    ):
        raise ValueError("Independent review is absent, stale or incomplete")
    if (
        not isinstance(review.get("reviewer"), str)
        or not review["reviewer"].strip()
        or not isinstance(review.get("report"), dict)
    ):
        raise ValueError("Independent review has no reviewer or hashed report")
    report = review["report"]
    report_path = corpus_input(path.parent, report["path"])
    if file_digest(report_path) != report.get("sha256"):
        raise ValueError("Independent review report changed")
    return {
        "review_receipt_sha256": file_digest(path),
        "review_report_sha256": report["sha256"],
    }


def write_archive(source: Path, destination: Path, expected_digest: str) -> str:
    """Create a deterministic uncompressed tar after all source/evidence gates pass."""
    if destination.exists():
        raise ValueError("Refusing to overwrite an existing runtime archive")
    with tarfile.open(destination, "w", format=tarfile.PAX_FORMAT) as archive:
        for path in sorted(source.rglob("*")):
            relative = path.relative_to(source).as_posix()
            member = archive.gettarinfo(str(path), relative)
            member.uid = member.gid = member.mtime = 0
            member.uname = member.gname = ""
            if path.is_file():
                with path.open("rb") as stream:
                    archive.addfile(member, stream)
            else:
                archive.addfile(member)
    try:
        if destination.stat().st_size > 100 * 1024 * 1024:
            raise ValueError("Runtime archive exceeds the declared upload-size bound")
        actual = []
        with tarfile.open(destination, "r:") as archive:
            for member in archive:
                row = {"path": member.name, "mode": member.mode}
                if member.isdir():
                    row["kind"] = "directory"
                elif member.isfile():
                    digest = hashlib.sha256()
                    stream = archive.extractfile(member)
                    if stream is None:
                        raise ValueError("Packaged source has no readable content")
                    with stream:
                        while chunk := stream.read(1024 * 1024):
                            digest.update(chunk)
                    row.update(kind="file", size=member.size, sha256=digest.hexdigest())
                else:
                    raise ValueError("Packaged source contains an unreviewed file kind")
                actual.append(row)
        actual.sort(key=lambda row: row["path"])
        if (
            hashlib.sha256(canonical(actual)).hexdigest() != expected_digest
            or source_digest(source)[0] != expected_digest
        ):
            raise ValueError(
                "Archive contents differ from the exact reviewed source tree"
            )
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return file_digest(destination)


def main() -> int:
    """Prepare source for independent review, or finalize a reviewed runtime archive.

    A first invocation without --review-receipt deliberately produces no archive.
    Repeating with the matching receipt reuses only an exactly identical prepared
    directory. Authoring-only packages require gold evidence but never imply
    completed local or platform validation.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--receipt-index", type=Path, required=True)
    parser.add_argument("--private-validator", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument(
        "--stage", choices=STAGES, default="ready_for_platform_baselines"
    )
    parser.add_argument("--review-receipt", type=Path)
    parser.add_argument("--policy-root", type=Path, required=True)
    parser.add_argument(
        "--delegated-cgroup-parent",
        help="Only an existing task-owned parent established by trusted platform evidence; never created by this script",
    )
    arguments = parser.parse_args()
    output = arguments.output.resolve()
    report_path = arguments.report.resolve()
    if (
        output == ROOT
        or ROOT in output.parents
        and "experiment" not in output.relative_to(ROOT).parts
    ):
        raise ValueError("Generated packages must be outside maintained task source")
    if (
        output == report_path
        or output in report_path.parents
        or ROOT == report_path
        or ROOT in report_path.parents
    ):
        raise ValueError(
            "Operational packaging reports must stay outside the task and runtime tree"
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="guard-package-", dir=output.parent
    ) as temporary:
        staged = Path(temporary)
        copy_runtime(ROOT, staged)
        evidence = stage_corpus(
            arguments.corpus.resolve(),
            staged,
            arguments.receipt_index.resolve(),
            arguments.private_validator.resolve(),
            arguments.stage,
            arguments.delegated_cgroup_parent,
        )
        validation = validate_staged_corpus(staged)
        digest, rows = source_digest(staged)
        if output.exists():
            existing, _ = source_digest(output)
            if existing != digest:
                raise ValueError(
                    "Prepared output differs; select a fresh output directory for this changed source"
                )
        else:
            shutil.copytree(staged, output)
    result: dict[str, Any] = {
        **evidence,
        "source_sha256": digest,
        "files": rows,
        "corpus_validation": validation,
        "runtime_tree": str(output),
        "upload_allowed": False,
    }
    if arguments.stage == "gold_validated":
        result["status"] = "authoring-only; local validation incomplete"
    elif arguments.review_receipt is None:
        result["status"] = (
            "prepared for exact-source independent review; no archive produced"
        )
    else:
        result.update(
            check_review(
                arguments.review_receipt.resolve(),
                digest,
                arguments.policy_root.resolve(),
            )
        )
        archive = output.with_name(output.name + ".tar")
        result["archive_sha256"] = write_archive(output, archive, digest)
        result["archive"] = str(archive)
        result["upload_allowed"] = True
        result["status"] = (
            "ready for platform baselines; platform results are not yet established"
        )
    report_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(
        json.dumps(
            {
                key: result[key]
                for key in ("stage", "status", "source_sha256", "upload_allowed")
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
