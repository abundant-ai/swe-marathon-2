"""Root-owned local dispatch service; candidate code never runs in this process."""

from __future__ import annotations

import json
import os
import queue
import secrets
import shutil
import socket
import socketserver
import struct
import tempfile
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any

from orange_runtime import wire
from orange_runtime.errors import (
    ApplicationFailure,
    InfrastructureFailure,
    ProviderFailure,
)

from orange_broker.files import open_source
from orange_broker.model_gateway import ModelGateway
from orange_broker.process import run_worker
from orange_broker.sessions import IndexLock, Session


def create_listener(
    path: Path,
    handler: type[socketserver.BaseRequestHandler],
    concurrency: int,
) -> socketserver.ThreadingUnixStreamServer:
    """Bind the broker socket with room for a full question-start burst.

    Called before the broker starts accepting requests. Each active question
    can have a CLI connection and a nested retrieval connection. Size the
    pending queue from that configured concurrency, before calling listen;
    changing request_queue_size after activation would leave the kernel's
    original five-request queue in place.

    Args:
        path: Root-controlled Unix socket path that must not already exist.
        handler: Broker handler responsible for peer and capability validation.
        concurrency: Positive number of configured simultaneous questions.

    Returns:
        Bound listener; the caller starts its serving thread and closes it.

    Raises:
        ValueError: Concurrency is not positive.
        OSError: The socket cannot be bound or activated.
    """
    if concurrency < 1:
        raise ValueError("Broker concurrency must be positive")
    server = socketserver.ThreadingUnixStreamServer(
        str(path), handler, bind_and_activate=False
    )
    server.request_queue_size = 2 * concurrency
    server.daemon_threads = True
    try:
        server.server_bind()
        server.server_activate()
    except BaseException:
        server.server_close()
        raise
    return server


class Broker:
    """Own capabilities and dispatch subprocesses under separate Linux identities."""

    def __init__(
        self,
        root: Path,
        directory: Path,
        python: Path,
        environment: Mapping[str, str],
        gateway: ModelGateway,
        question_timeout: float,
        ingestion_timeout: float,
        concurrency: int,
        *,
        development: bool = False,
    ) -> None:
        """Start the Unix service after the caller installs role network policies.

        Args:
            root: Submitted application directory.
            directory: Root-owned service directory outside the application.
            python: Trusted application interpreter, never a submitted executable.
            environment: Explicit worker settings, without provider credentials.
            gateway: Trusted Terra-only model service.
            question_timeout: Whole-question allowance in seconds.
            ingestion_timeout: Maximum ingestion duration in seconds.
            concurrency: Number of independent generation and CLI identities.
            development: Permit interactive UID 10001 commands without a lease.

        Raises:
            InfrastructureFailure: Root ownership or filesystem safety is absent.
        """
        if os.geteuid() != 0:
            raise InfrastructureFailure("The runtime broker must start as root")
        self.root, self.directory, self.python = root, directory, python
        self.environment = dict(environment)
        self.gateway = gateway
        self.question_timeout, self.ingestion_timeout = (
            question_timeout,
            ingestion_timeout,
        )
        self.development = development
        self.sessions: dict[str, Session] = {}
        self.lock = threading.RLock()
        self.index = IndexLock()
        self.identities: queue.Queue[int] = queue.Queue()
        self.cli_identities: queue.Queue[int] = queue.Queue()
        for index in range(concurrency):
            self.identities.put(20000 + index)
            self.cli_identities.put(30000 + index)
        directory.mkdir(mode=0o755, parents=True, exist_ok=True)
        if directory.is_symlink() or directory.stat().st_uid != 0:
            raise InfrastructureFailure("Unsafe runtime directory")
        self.private = directory / "private"
        self.private.mkdir(mode=0o700, exist_ok=True)
        self.private.chmod(0o700)
        self.socket_path = directory / "service.sock"
        if self.socket_path.exists():
            raise InfrastructureFailure("Runtime socket already exists")
        broker = self

        class Handler(socketserver.BaseRequestHandler):
            """Authorize the actual Unix peer before interpreting public arguments."""

            def handle(self) -> None:
                """Serve one bounded request; do not expose private diagnostics."""
                self.request.settimeout(broker.ingestion_timeout + 30)
                uid = struct.unpack(
                    "3i",
                    self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12),
                )[1]
                try:
                    request = wire.receive(self.request)
                    value = broker.dispatch(uid, request)
                    response = {"ok": True, "value": value}
                except ProviderFailure as exc:
                    response = {"ok": False, "kind": "provider", "error": str(exc)}
                except InfrastructureFailure as exc:
                    response = {
                        "ok": False,
                        "kind": "infrastructure",
                        "error": str(exc),
                    }
                except (ApplicationFailure, ValueError, KeyError, TypeError) as exc:
                    response = {"ok": False, "kind": "application", "error": str(exc)}
                except Exception:  # noqa: BLE001 - Convert failures at the process boundary.
                    response = {
                        "ok": False,
                        "kind": "infrastructure",
                        "error": "Runtime dispatch failed",
                    }
                try:
                    wire.send(self.request, response)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.server = create_listener(self.socket_path, Handler, concurrency)
        self.socket_path.chmod(0o666)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @contextmanager
    def command(self, timeout: float, *, uid: int | None = None) -> Iterator[Session]:
        """Issue and revoke a command capability with private dispatch evidence.

        Args:
            timeout: Command wall-clock allowance in seconds.
            uid: Development caller identity; None leases a distinct CLI identity.

        Yields:
            Root-owned session; its token is the only field sent to the CLI.
        """
        leased = uid is None
        identity = self.cli_identities.get() if leased else uid
        session = Session(identity, time.monotonic() + timeout, "cli")
        with self.lock:
            self.sessions[session.token] = session
        try:
            yield session
        finally:
            with self.lock:
                session.active = False
                self.sessions.pop(session.token, None)
            session.wait_for_dispatches()
            # Tokens and credentials are not written to disk.
            (self.private / f"command-{secrets.token_hex(16)}.json").write_text(
                json.dumps(
                    {"uid": identity, "events": session.events}, ensure_ascii=False
                )
            )
            if leased:
                self.cli_identities.put(identity)

    def dispatch(self, uid: int, request: dict[str, Any]) -> Any:
        """Authenticate and perform one command or nested retrieval request.

        Args:
            uid: Kernel-authenticated peer identity.
            request: JSON arguments, capability, and replay identifier.

        Returns:
            The result of the selected application handler.

        Raises:
            ApplicationFailure: Wrong identity, replay, expiry, or handler error.
        """
        token = request.get("capability", "")
        if not token and self.development and uid == 10001:
            duration = (
                self.ingestion_timeout
                if request.get("operation") == "ingest"
                else self.question_timeout
            )
            with self.command(duration, uid=uid) as session:
                return self.dispatch(uid, {**request, "capability": session.token})
        with self.lock:
            session = self.sessions.get(token)
        if session is None:
            raise ApplicationFailure("Unknown runtime capability")
        operation, payload = request["operation"], request.get("payload")
        with session.dispatching():
            session.authorize(uid, request.get("request_id", ""), operation)
            lease = (
                self.index.access(write=operation == "ingest")
                if session.role == "cli"
                else nullcontext()
            )
            with lease:
                if time.monotonic() >= session.deadline:
                    raise ApplicationFailure("Operation expired waiting for the index")
                try:
                    return (
                        self.generate(session, payload)
                        if operation == "generate"
                        else self.index_operation(session, operation, payload)
                    )
                except (ApplicationFailure, InfrastructureFailure) as exc:
                    kind = (
                        "provider"
                        if isinstance(exc, ProviderFailure)
                        else "infrastructure"
                        if isinstance(exc, InfrastructureFailure)
                        else "application"
                    )
                    session.record(
                        {
                            "phase": "failed",
                            "operation": operation,
                            "kind": kind,
                            "error": str(exc),
                        }
                    )
                    raise

    def worker_environment(self, session: Session, scratch: Path) -> dict[str, str]:
        """Build a narrow subprocess environment from trusted nonsecret settings.

        Args:
            session: Active command or question capability.
            scratch: Worker-private writable path.

        Returns:
            Settings with no inherited judge key, provider key, or shell startup.
        """
        return {
            **self.environment,
            "ORANGE_BROKER_SOCKET": str(self.socket_path),
            "ORANGE_RUNTIME_TIMEOUT_SEC": str(
                max(1, session.deadline - time.monotonic())
            ),
            "TMPDIR": str(scratch),
            "ORANGE_JINA_STATE_DIR": str(scratch / "jina"),
        }

    def generate(self, parent: Session, query: object) -> Any:
        """Execute one isolated generation and require a completed scoped retrieval.

        Args:
            parent: Command lease that owns this question.
            query: Exact string passed by the CLI.

        Returns:
            Handler-produced answer after the broker's completion check.

        Raises:
            ApplicationFailure: No retrieval completes or the handler fails.
        """
        if not isinstance(query, str) or not query:
            raise ApplicationFailure("generate requires a nonempty question")
        try:
            uid = self.identities.get(
                timeout=max(0.01, parent.deadline - time.monotonic())
            )
        except queue.Empty as exc:
            raise ApplicationFailure("Question expired waiting for a worker") from exc
        session = Session(
            uid,
            min(parent.deadline, time.monotonic() + self.question_timeout),
            "generate",
            parent=parent,
        )
        with self.lock:
            self.sessions[session.token] = session
        parent.record(
            {"phase": "dispatch", "operation": "generate", "query": query, "uid": uid}
        )
        try:
            with tempfile.TemporaryDirectory(
                prefix="orange-worker-", dir=self.directory
            ) as location:
                scratch = Path(location)
                os.chown(scratch, uid, uid)
                with self.gateway.session(
                    max(0.01, session.deadline - time.monotonic())
                ) as model_session:
                    environment = {
                        **self.worker_environment(session, scratch),
                        "ORANGE_RUNTIME_CAPABILITY": session.token,
                        "ORANGE_OPENAI_API_KEY": model_session.token,
                        "OPENAI_API_KEY": model_session.token,
                        "ORANGE_OPENAI_BASE_URL": self.gateway.base_url,
                        "OPENAI_BASE_URL": self.gateway.base_url,
                    }
                    try:
                        value = run_worker(
                            self.root,
                            "generate",
                            query,
                            uid,
                            scratch,
                            environment,
                            session.deadline,
                            self.python,
                            session.alive,
                        )
                    finally:
                        model_session.check()
                if not any(
                    event["operation"] == "retrieve" and event["phase"] == "completed"
                    for event in session.events
                ):
                    raise ApplicationFailure(
                        "generate must complete a brokered retrieve operation"
                    )
            parent.record(
                {
                    "phase": "completed",
                    "operation": "generate",
                    "query": query,
                    "value": value,
                    "uid": uid,
                }
            )
            return value
        finally:
            with self.lock:
                session.active = False
                self.sessions.pop(session.token, None)
            self.identities.put(uid)

    def index_operation(self, session: Session, operation: str, payload: object) -> Any:
        """Dispatch ingestion or search under the index identity, without API keys.

        Args:
            session: Authenticated owner of the request.
            operation: ingest or retrieve.
            payload: Public arguments; ingestion sources must be in /app or /data.

        Returns:
            Typed handler result converted to JSON.
        """
        uid = 10002
        state = self.root / "state"
        if state.is_symlink():
            raise ApplicationFailure("state must not be a symbolic link")
        state.mkdir(mode=0o700, exist_ok=True)
        os.chown(state, uid, uid)
        state.chmod(0o700)
        dispatch_id = secrets.token_hex(16)
        session.record(
            {
                "phase": "dispatch",
                "operation": operation,
                "payload": payload,
                "dispatch_id": dispatch_id,
            }
        )
        with tempfile.TemporaryDirectory(
            prefix="orange-index-", dir=self.directory
        ) as location:
            scratch = Path(location)
            os.chown(scratch, uid, uid)
            arguments = payload
            if operation == "ingest":
                if (
                    not isinstance(payload, dict)
                    or type(payload.get("refresh")) is not bool
                ):
                    raise ApplicationFailure("Invalid ingestion event")
                destination = scratch / "corpus.json"
                with (
                    open_source(str(payload["corpus_path"]), self.root) as stream,
                    destination.open("wb") as target,
                ):
                    shutil.copyfileobj(stream, target)
                destination.chmod(0o400)
                os.chown(destination, uid, uid)
                arguments = {**payload, "corpus_path": str(destination)}
            elif (
                operation != "retrieve"
                or not isinstance(payload, dict)
                or payload.get("retrieval_method") not in {"bm25", "embed", "hybrid"}
            ):
                raise ApplicationFailure("Invalid retrieval arguments")
            value = run_worker(
                self.root,
                operation,
                arguments,
                uid,
                scratch,
                self.worker_environment(session, scratch),
                session.deadline,
                self.python,
                session.alive,
            )
        session.record(
            {
                "phase": "completed",
                "operation": operation,
                "payload": payload,
                "dispatch_id": dispatch_id,
                **(
                    {"passages": value.get("passages", [])}
                    if operation == "retrieve" and isinstance(value, dict)
                    else {}
                ),
            }
        )
        return value

    def close(self) -> None:
        """Stop the service after all command contexts have drained."""
        with self.lock:
            for session in self.sessions.values():
                session.active = False
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.socket_path.unlink(missing_ok=True)
