"""Run submitted code in a child process without importing it into the verifier."""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import threading
import uuid
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any

from orange_broker.service import Broker
from orange_runtime.errors import InfrastructureFailure, ProviderFailure

from verifier.application.model_gateway import ModelGateway
from verifier.application.process import MAX_BYTES, CommandResult, run_process
from verifier.contracts import CandidateFailure


def latest_unresolved_failure(
    events: Sequence[Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    """Return the final broker failure event if no later dispatch completed.

    Used by ``ApplicationClient.run`` after the broker command context has
    drained every in-flight dispatch. An earlier transient provider failure
    followed by a completed retry is considered recovered and returns ``None``.

    Args:
        events: Ordered broker lifecycle events recorded for one CLI command.

    Returns:
        The trailing ``phase == "failed"`` event when its ``kind`` is
        ``"provider"`` or ``"infrastructure"`` and no subsequent dispatch
        completed; otherwise ``None``.
    """
    outcomes = [
        event for event in events if event.get("phase") in {"completed", "failed"}
    ]
    if not outcomes or outcomes[-1].get("phase") != "failed":
        return None
    if outcomes[-1].get("kind") in {"provider", "infrastructure"}:
        return outcomes[-1]
    return None


def raise_broker_failure(event: Mapping[str, Any]) -> None:
    """Translate a recorded broker failure event into its typed exception.

    Args:
        event: Broker failure event returned by ``latest_unresolved_failure``.

    Raises:
        ProviderFailure: The recorded failure kind is ``"provider"``.
        InfrastructureFailure: The recorded failure kind is ``"infrastructure"``.
    """
    if event.get("kind") == "provider":
        raise ProviderFailure(event["error"])
    if event.get("kind") == "infrastructure":
        raise InfrastructureFailure(event["error"])


class ApplicationClient:
    """Subprocess adapter with bounded output and an explicit environment."""

    def __init__(
        self,
        app_dir: Path,
        *,
        uid: int | None = None,
        environment: Mapping[str, str] | None = None,
        model_gateway: ModelGateway | None = None,
        broker: Broker | None = None,
    ) -> None:
        """Set the workspace and execution identity.

        Args:
            app_dir: Submitted application, restored into a fresh verifier.
            uid: Unprivileged Linux UID/GID; None is for local controlled tests.
            environment: Explicit application credentials/settings. The judge's
                environment is never inherited by the child.
            model_gateway: Trusted model boundary; omitted only in local fixtures.
            broker: Protected production dispatcher; mandatory when uid is set.
        """
        self.root = app_dir.resolve()
        self.uid = uid
        self.model_gateway = model_gateway
        self.broker = broker
        self.output_snapshots: dict[Path, bytes] = {}
        self.snapshot_lock = threading.RLock()
        if uid is not None and broker is None:
            raise InfrastructureFailure(
                "Protected execution requires the runtime broker"
            )
        self.environment = {
            "PATH": f"{self.root}:/opt/application/bin:/opt/runtime/bin:/usr/local/cuda/bin:/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.root),
            "TMPDIR": "/tmp",
            "LANG": "C.UTF-8",
            "PYTHONPATH": "/opt/resources",
            "ORANGE_CHROMA_HOST": os.environ.get("ORANGE_CHROMA_HOST", "chroma"),
            "ORANGE_CHROMA_PORT": os.environ.get("ORANGE_CHROMA_PORT", "8000"),
            **dict(environment or {}),
        }
        self.inputs = self.root / f".verification-{uuid.uuid4().hex}"
        self.inputs.mkdir(mode=0o755 if uid is None else 0o3770)
        if uid is not None:
            # Sticky ownership prevents one question's CLI from replacing the
            # trusted inputs or another question's output by renaming it.
            os.chown(self.inputs, 0, uid)
            self.inputs.chmod(0o3770)

    def python(self) -> str:
        """Choose the submitted venv, supplied application runtime, or local Python.

        Returns:
            An executable path; its code runs only with the candidate identity.
        """
        if self.broker is not None:
            return str(self.broker.python)
        candidate = self.root / ".venv/bin/python"
        application = Path("/opt/application/bin/python")
        runtime = Path("/opt/runtime/bin/python")
        if candidate.exists():
            return str(candidate)
        if application.exists():
            return str(application)
        return str(runtime) if runtime.exists() else sys.executable

    def run(
        self,
        args: Sequence[str],
        *,
        stdin: str = "",
        timeout: float = 180,
        require_success: bool = True,
    ) -> CommandResult:
        """Execute submitted code with a deadline and capped captured output.

        Args:
            args: Executable and arguments without shell interpolation.
            stdin: Text input, also used for probe requests.
            timeout: Maximum process duration in seconds.
            require_success: Convert nonzero exit into a candidate failure.

        Returns:
            Exit code and decoded stdout/stderr. Descendant process groups are
            terminated when the command finishes.

        Raises:
            CandidateFailure: Failure to launch, timeout, excess output, or a
                nonzero exit when require_success is true.
        """
        if self.broker is not None:
            result: CommandResult | None = None
            captured_error: BaseException | None = None
            with self.broker.command(timeout) as session:
                output = (
                    Path(args[args.index("--output") + 1]).absolute()
                    if "--output" in args
                    else None
                )
                if output is not None and output.is_relative_to(self.inputs):
                    with self.snapshot_lock:
                        self.output_snapshots.pop(output, None)
                    output.unlink(missing_ok=True)
                environment = {
                    **self.environment,
                    "ORANGE_BROKER_SOCKET": str(self.broker.socket_path),
                    "ORANGE_RUNTIME_CAPABILITY": session.token,
                    "ORANGE_RUNTIME_TIMEOUT_SEC": str(timeout),
                }
                try:
                    result = run_process(
                        args,
                        root=self.root,
                        environment=environment,
                        uid=session.uid,
                        gid=10001,
                        stdin=stdin,
                        timeout=timeout,
                        require_success=require_success,
                    )
                    if output is not None and result.code == 0:
                        # Both dispatch validation and judging use these same
                        # captured bytes, even if another CLI retains a write FD.
                        snapshot = json.dumps(self.read_json(output)).encode()
                        with self.snapshot_lock:
                            self.output_snapshots[output] = snapshot
                except CandidateFailure as exc:
                    captured_error = exc
                finally:
                    self.freeze_outputs(session.uid)
            # Broker.command() has revoked the capability and drained in-flight
            # dispatches, so session.events now holds any final failure event.
            if captured_error is None and result is not None:
                if result.code == 0:
                    return replace(result, observations=tuple(session.events))
                failed_event = latest_unresolved_failure(session.events)
                if failed_event is not None:
                    raise_broker_failure(failed_event)
                return replace(result, observations=tuple(session.events))
            failed_event = latest_unresolved_failure(session.events)
            if failed_event is not None:
                raise_broker_failure(failed_event)
            assert captured_error is not None
            raise captured_error
        session_context = (
            self.model_gateway.session(timeout)
            if self.model_gateway
            else nullcontext(None)
        )
        with session_context as session:
            environment = dict(self.environment)
            if session is not None:
                environment.update(
                    {
                        "ORANGE_OPENAI_API_KEY": session.token,
                        "OPENAI_API_KEY": session.token,
                        "ORANGE_OPENAI_BASE_URL": self.model_gateway.base_url,
                        "OPENAI_BASE_URL": self.model_gateway.base_url,
                    }
                )
            try:
                result = run_process(
                    args,
                    root=self.root,
                    environment=environment,
                    uid=self.uid,
                    stdin=stdin,
                    timeout=timeout,
                    require_success=require_success,
                )
            finally:
                if session is not None:
                    session.check()
            return result

    def cli(
        self,
        *args: str,
        stdin: str = "",
        timeout: float = 180,
        require_success: bool = True,
    ) -> CommandResult:
        """Invoke the required executable in a new process.

        Args:
            args: Arguments to orange.
            stdin: JSON question array, if any.
            timeout: Command deadline in seconds.
            require_success: Whether nonzero exits fail the check.

        Returns:
            The bounded process result.
        """
        result = self.run(
            [str(self.root / "orange"), *args],
            stdin=stdin,
            timeout=timeout,
            require_success=require_success,
        )
        if self.broker is not None and result.code == 0:
            self.validate_dispatches(args, result)
        return result

    def validate_dispatches(self, args: Sequence[str], result: CommandResult) -> None:
        """Match successful CLI results to completed broker operations.

        Args:
            args: Actual orange command arguments.
            result: Captured output and root-owned dispatch evidence.

        Raises:
            CandidateFailure: The CLI bypasses a handler or substitutes its result.
        """
        from verifier.application.dispatches import validate_cli_dispatches

        validate_cli_dispatches(self, args, result)

    def probe(
        self, operation: str, payload: object = None, *, timeout: int = 180
    ) -> dict[str, Any]:
        """Dispatch through the trusted broker; local fixtures retain a diagnostic probe.

        Args:
            operation: ingest, retrieve, or generate. Interface declarations
                are inspected by the trusted verifier without subprocess output.
            payload: Public arguments for that operation.
            timeout: Maximum duration of the observed application command.

        Returns:
            Broker-owned dispatch records in protected runs. Diagnostic local
            fixtures are not security evidence and cannot be used in production.

        Raises:
            CandidateFailure: Probe failure or malformed observation.
        """
        if operation not in {"ingest", "retrieve", "generate"}:
            raise CandidateFailure("Unsupported runtime probe operation")
        if self.broker is not None:
            if operation == "retrieve" and isinstance(payload, str):
                payload = {"query": payload, "retrieval_method": "hybrid"}
            with self.broker.command(timeout) as session:
                value = self.broker.dispatch(
                    session.uid,
                    {
                        "operation": operation,
                        "payload": payload,
                        "capability": session.token,
                        "request_id": uuid.uuid4().hex,
                    },
                )
                events = list(session.events)
                return {
                    "value": value,
                    "calls": [
                        event["operation"]
                        for event in events
                        if event["phase"] == "completed"
                    ],
                    "events": events,
                    "exit_code": 0,
                }
        source = (
            Path(__file__).resolve().parents[1] / "probes/test_application.py"
        ).read_text()
        result = self.run(
            [self.python(), "-c", source],
            stdin=json.dumps({"operation": operation, "payload": payload}),
            timeout=timeout,
        )
        try:
            line = result.stdout.rsplit("\nORANGE_PROBE=", 1)[1]
            value = json.loads(line)
            if (
                not isinstance(value, dict)
                or set(value) != {"value", "calls", "exit_code", "events"}
                or type(value["exit_code"]) is not int
                or not isinstance(value["calls"], list)
                or not all(isinstance(call, str) for call in value["calls"])
                or not isinstance(value["events"], list)
                or not all(isinstance(event, dict) for event in value["events"])
            ):
                raise ValueError("malformed runtime observation")
            return value
        except (ValueError, IndexError) as exc:
            raise CandidateFailure(
                "Application probe did not return valid JSON"
            ) from exc

    def freeze_outputs(self, uid: int) -> None:
        """Protect completed artifacts before a CLI identity can be reused.

        Args:
            uid: Leased identity whose process group has already terminated.
                Files created by another active question are left untouched.
        """
        for _, directories, files, descriptor in os.fwalk(
            self.inputs, topdown=False, follow_symlinks=False
        ):
            for name in files + directories:
                try:
                    metadata = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                except FileNotFoundError:
                    continue  # Another active CLI can replace its own temporary output.
                if metadata.st_uid == uid:
                    os.chown(name, 0, 0, dir_fd=descriptor, follow_symlinks=False)
                    if not stat.S_ISLNK(metadata.st_mode):
                        os.chmod(
                            name,
                            0o500 if stat.S_ISDIR(metadata.st_mode) else 0o400,
                            dir_fd=descriptor,
                        )

    def write_json(self, name: str, rows: Sequence[Mapping[str, Any]]) -> Path:
        """Write public inputs as a JSON array readable by the application.

        Args:
            name: A verifier-controlled filename within the scratch directory.
            rows: Corpus or question records without reference answers.

        Returns:
            Path passed to the candidate CLI or API.
        """
        path = self.inputs / name
        path.write_text(json.dumps(list(rows), ensure_ascii=False))
        path.chmod(0o644)
        return path

    def read_json(self, path: Path) -> Any:
        """Read a bounded regular JSON file contained in the submitted workspace.

        Args:
            path: Candidate answer or development artifact path.

        Returns:
            Parsed JSON for requirement-specific validation.

        Raises:
            CandidateFailure: Missing, escaping, oversized, or malformed file.
        """
        try:
            with self.snapshot_lock:
                snapshot = self.output_snapshots.get(path.absolute())
            if snapshot is not None:
                return json.loads(snapshot)
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(self.root):
                raise ValueError("artifact escapes /app")
            fd = os.open(resolved, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError("artifact is not a regular file")
                raw = stream.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("artifact exceeds 30 MB")
            return json.loads(raw)
        except (OSError, ValueError) as exc:
            raise CandidateFailure(f"Invalid artifact {path.name}: {exc}") from exc

    def clear_state(self) -> None:
        """Clear the isolated service and auxiliary state before a fresh check.

        Symlinks are unlinked without following their targets. The submitted
        source and development artifacts remain available.
        """
        import chromadb
        from chromadb.config import Settings

        client = chromadb.HttpClient(
            host=self.environment["ORANGE_CHROMA_HOST"],
            port=int(self.environment["ORANGE_CHROMA_PORT"]),
            settings=Settings(anonymized_telemetry=False),
        )
        while collections := client.list_collections(limit=100):
            for collection in collections:
                client.delete_collection(collection.name)
        state = self.root / "state"
        if state.is_symlink() or state.is_file():
            state.unlink()
        elif state.exists():
            shutil.rmtree(state)
