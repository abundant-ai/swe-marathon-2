"""Durable per-user session runs and asynchronous grading from committed evidence."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from sessions.assistant import Terra
from sessions.visits import CandidateFailure, ProviderTimeout, execute_visit
from sessions.worker import Worker

from verifier.grading import grade
from verifier.isolation import copy_state, fresh_scratch
from verifier.judging import JUDGE_MODEL, JUDGE_REASONING, judge_concurrency

Json = dict[str, Any]


def write_json(path: Path, value: Any) -> None:
    """Atomically publish a single JSON checkpoint or report."""
    staging = path.with_suffix(".tmp")
    staging.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str))
    staging.replace(path)


def retry(action: Callable[[], Any], retries: int) -> Any:
    """Retry infrastructure errors within a fixed bound, preserving candidate failures.

    Args:
        action: Operation that can safely be restarted from a committed checkpoint.
        retries: Additional attempts following an initial failure.
    Returns:
        Successful result, or the last raised error for the verifier to report.
    """
    for attempt in range(retries + 1):
        try:
            return action()
        except (CandidateFailure, ProviderTimeout):
            # A submission failure belongs to its visit. A provider timeout has
            # already been retried request by request and ends the run.
            raise
        except Exception:
            if attempt == retries:
                raise
            time.sleep(min(2**attempt, 8))


class Halt:
    """Shared signal that the whole run must end, keeping the first reason."""

    def __init__(self) -> None:
        """Start clear, with no recorded reason."""
        self.error: BaseException | None = None
        self._event = threading.Event()
        self._lock = threading.Lock()

    def set(self, error: BaseException) -> None:
        """Ask every user to stop before its next visit.

        Args:
            error: Why the run is ending. Only the first reason is kept.
        """
        with self._lock:
            if self.error is None:
                self.error = error
        self._event.set()

    def is_set(self) -> bool:
        """Report whether the run has been asked to end."""
        return self._event.is_set()


def commit_failed(
    stage: Path, prior: Path, dest: Path, reason: str, cause: str
) -> None:
    """Publish a visit as failed, carrying the previous memory and applications forward.

    Args:
        stage: Scratch directory for this visit. A partial transcript and usage
            log are kept for diagnosis; memory and applications are replaced.
        prior: Last committed visit, or the empty initial state.
        dest: Final directory for this visit.
        reason: Human-readable failure kept with the visit.
        cause: Short label for the kind of failure, such as "submission".
    """
    stage.mkdir(mode=0o700, exist_ok=True)
    write_json(stage / "candidate_failure.json", {"error": reason, "cause": cause})
    if (stage / "memory").exists():
        shutil.rmtree(stage / "memory")
    copy_state(prior / "memory", stage / "memory")
    (stage / "world.sqlite").unlink(missing_ok=True)
    if (prior / "world.sqlite").exists():
        shutil.copyfile(prior / "world.sqlite", stage / "world.sqlite")
    stage.rename(dest)


def pin_run(out: Path, data: Path, code: Path, mode: str) -> None:
    """Bind resumable checkpoints to this source, mode, panel, and scorer revision."""
    fingerprint = hashlib.sha256()
    for root, paths in (
        (code, sorted(code.rglob("*"))),
        (Path(__file__).parent, sorted(Path(__file__).parent.rglob("*"))),
    ):
        for file in paths:
            if (
                file.is_file()
                and not file.is_symlink()
                and "__pycache__" not in file.parts
            ):
                fingerprint.update(str(file.relative_to(root)).encode() + b"\x00")
                fingerprint.update(hashlib.sha256(file.read_bytes()).digest())
    fingerprint.update((data / "panel.json").read_bytes())
    config = {
        "digest": fingerprint.hexdigest(),
        "mode": mode,
        "assistant": "gpt-6.1-terra",
        "judge": f"{JUDGE_MODEL}/{JUDGE_REASONING}",
    }
    out.mkdir(parents=True, exist_ok=True)
    saved = out / "run.json"
    if saved.exists() and json.loads(saved.read_text()) != config:
        raise ValueError(
            "Checkpoint belongs to a different submission or configuration"
        )
    write_json(saved, config)


def run_salt(out: Path) -> str:
    """Return this run's private salt for user and session IDs, creating it once.

    The salt is random, so the IDs a store sees cannot be computed from the
    panel's folder names before the run. It is kept beside the checkpoints,
    which the store cannot read, so a resumed run gives every person the same
    IDs as before and their saved memory still matches.

    Args:
        out: Protected run and checkpoint directory.
    Returns:
        32 hexadecimal characters, the same on every call for this directory.
    """
    saved = out / "ids.salt"
    if not saved.exists():
        handle = os.open(saved, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w") as stream:
            stream.write(secrets.token_hex(16))
    return saved.read_text().strip()


def run_user(
    data: Path,
    person: Json,
    visits: list[Json],
    background: Json,
    out: Path,
    jail: Path,
    uid: int,
    salt: str,
    judge_pool: ThreadPoolExecutor,
    evidence_map: dict[str, str] | None = None,
    assistant_factory: Callable[[Path], Terra] = Terra,
    scorer: Callable[[Path, Path, Json], Json] = grade,
    stop: Halt | None = None,
) -> list[Json]:
    """Commit each visit's application world, memory state and transcript as a unit.

    Args:
        data: Release data root. Person, visits, and background come from its manifest.
        person: Single selected user's metadata.
        visits: Ordered prefix starting at this person's first visit.
        background: Scheduled, previously recorded conversation map.
        out: Trusted per-run root.
        jail: Read-only Linux worker root with one writable directory per user.
        uid: Stable unprivileged owner unique to this history in the current run.
        salt: This run's private value for the user and session IDs.
        judge_pool: Separate worker pool for grading after each commit.
        evidence_map: Author-only diagnostic excerpts indexed by visit.
        assistant_factory: Fixed Terra, or a controlled local test substitute.
        scorer: Released scoring wrapper, or a controlled test substitute.
        stop: Set when the run must end. This user then stops before its next
            visit and returns no rows.
    Returns:
        Ordered grade rows including the unscored opening visit. A visit whose
        memory call crashed or ran past its limit is committed as failed, scores
        zero, and the user moves on to the next visit.
    Raises:
        ProviderTimeout: An assistant or judge request went unanswered on every
            attempt. A slow request made by the store never raises this: it
            uses up the store's own call time and fails that visit.
    """
    root = out / person["name"]
    root.mkdir(exist_ok=True)
    work = root / "workspace"
    work.mkdir(exist_ok=True)
    live = jail / "state" / str(uid)
    prior = root / "initial"
    retries = int(os.environ.get("STRAWBERRY_INFRA_RETRIES", "3"))
    futures = []
    stage = root / ".pending"
    for visit in visits:
        if stop is not None and stop.is_set():
            return []
        dest = root / visit["key"]
        source = data / "trajectories" / person["directory"] / "sessions" / visit["key"]

        def execute(
            visit: Json = visit, prior: Path = prior, dest: Path = dest
        ) -> None:
            """Start from the last committed state, then atomically publish this visit."""
            if stage.exists():
                shutil.rmtree(stage)
            if live.exists():
                shutil.rmtree(live)
            stage.mkdir(mode=0o700)
            copy_state(prior / "memory", live, uid)
            world = stage / "world.sqlite"
            if (prior / "world.sqlite").exists():
                shutil.copyfile(prior / "world.sqlite", world)
            assistant = assistant_factory(stage / "usage.jsonl")

            store = Worker(
                ["/usr/local/bin/launch-strawberry-worker", str(jail), str(uid)],
                "/app",
                "/state/" + str(uid),
                assistant.complete,
                # tempfile and libraries that keep caches need somewhere to
                # write. Nothing here outlives the call; only /state does.
                environment={"TMPDIR": f"/tmp/{uid}", "HOME": f"/tmp/{uid}"},
                prepare=lambda: fresh_scratch(jail, uid),
            )
            try:
                evidence = (
                    None
                    if evidence_map is None
                    else lambda _turn: evidence_map[visit["key"]]
                )
                execute_visit(
                    data,
                    person,
                    visit,
                    background,
                    stage,
                    world,
                    work,
                    store,
                    assistant,
                    evidence,
                    salt=salt,
                )
                copy_state(live, stage / "memory")
            except CandidateFailure as exc:
                # Includes a recall or observe that ran past its own limit.
                commit_failed(stage, prior, dest, str(exc), "submission")
                return
            stage.rename(dest)

        if not dest.is_dir():
            retry(execute, retries)

        def score(
            dest: Path = dest, source: Path = source, visit: Json = visit
        ) -> Json:
            """Resume grading from immutable visit evidence without repeating assistant actions."""
            target = dest / "assessment.json"
            try:
                if not target.exists():
                    write_json(
                        target, retry(lambda: scorer(dest, source, visit), retries)
                    )
            except ProviderTimeout as failure:
                # Grading runs behind the users, so tell them to stop now.
                if stop is not None:
                    stop.set(failure)
                raise
            row = json.loads(target.read_text())
            return {**row, "user": person["name"], "visit": visit["key"]}

        futures.append(judge_pool.submit(score))
        prior = dest
    if stop is not None and stop.is_set():
        return []
    return [f.result() for f in futures]


def run_panel(
    data: Path,
    code: Path,
    out: Path,
    jail: Path,
    weekly: bool = False,
    evidence_map: dict[str, dict[str, str]] | None = None,
    assistant_factory: Callable[[Path], Terra] = Terra,
    scorer: Callable[[Path, Path, Json], Json] = grade,
) -> list[Json]:
    """Run the frozen panel or its two annotated opening-week prefixes.

    Args:
        data: Prepared private data with its frozen manifest.
        code: Submitted package used in the checkpoint fingerprint.
        out: Protected run and checkpoint directory.
        jail: Worker interpreter root with installed submission.
        weekly: Limit the run to the nine designated opening-week visits.
        evidence_map: Optional privileged prior-evidence diagnostic.
        assistant_factory: Injected only by controlled author checks.
        scorer: Injected only by controlled author checks.
    Returns:
        Grade rows in manifest order. Any exhausted infrastructure failure raises.
    Raises:
        ProviderTimeout: A request from the assistant or the judge went
            unanswered on every attempt. Users stop before their next visit and
            pending grading is dropped. The same early stop applies when one
            user fails on infrastructure. A request made by the store has no
            limit of its own, so a slow one cannot raise this: the recall or
            observe that made it runs past its limit and that visit fails.
    """
    pin_run(
        out,
        data,
        code,
        ("week" if weekly else "full")
        + ("-evidence" if evidence_map is not None else ""),
    )
    salt = run_salt(out)
    people = json.loads((data / "panel.json").read_text())
    background = json.loads((data / "background.json").read_text())
    jobs = []
    stop = Halt()
    parallel = int(os.environ.get("STRAWBERRY_HISTORY_CONCURRENCY", "4"))
    with (
        ThreadPoolExecutor(max_workers=parallel) as users,
        # Grading never blocks a user's next session, so it gets its own, wider pool.
        ThreadPoolExecutor(max_workers=judge_concurrency()) as judges,
    ):
        for i, person in enumerate(people):
            if weekly and person["name"] not in {
                "atmospheric_science_major",
                "client_proposal_project_manager",
            }:
                continue
            visits = (
                person["visits"][: person["opening_week"]]
                if weekly
                else person["visits"]
            )
            jobs.append(
                users.submit(
                    run_user,
                    data,
                    person,
                    visits,
                    background,
                    out,
                    jail,
                    61001 + i,
                    salt,
                    judges,
                    evidence_map.get(person["name"]) if evidence_map else None,
                    assistant_factory,
                    scorer,
                    stop,
                )
            )
        done, _ = wait(jobs, return_when=FIRST_EXCEPTION)
        failed = next((job for job in done if job.exception()), None)
        if failed is not None:
            stop.set(failed.exception())
        if stop.is_set():
            # Leaving this block waits only for users to finish the visit they
            # are in. Nothing further is run or graded.
            judges.shutdown(wait=False, cancel_futures=True)
            raise stop.error
        return [row for job in jobs for row in job.result()]
