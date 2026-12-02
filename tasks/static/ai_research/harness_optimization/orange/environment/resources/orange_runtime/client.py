"""Typed asynchronous adapters for application CLI and search tools."""

from __future__ import annotations

import asyncio
import os
import secrets
import socket
import time
from typing import Any, Literal

from pydantic import BaseModel

from orange_runtime import wire
from orange_runtime.errors import (
    ApplicationFailure,
    InfrastructureFailure,
    ProviderFailure,
)

RetrievalMethod = Literal["bm25", "embed", "hybrid"]
# The runtime starts with the container and can take a few minutes (its embedding
# server loads a model on the GPU). Commands issued meanwhile wait this long.
STARTUP_WAIT_SEC = 300.0


def connect_when_ready(
    path: str, timeout: float, wait_sec: float = STARTUP_WAIT_SEC
) -> socket.socket:
    """Connect to the runtime socket, waiting for a runtime that is still starting.

    Called by request before every operation. The container's entrypoint starts
    the runtime in the background, so the first CLI command can arrive before
    the socket exists or accepts connections.

    Args:
        path: Runtime Unix socket path.
        timeout: Per-operation socket timeout in seconds, applied once connected.
        wait_sec: Longest time to wait for the socket to appear and accept.

    Returns:
        A connected socket; the caller owns and must close it.

    Raises:
        InfrastructureFailure: The runtime did not accept a connection in time.
    """
    deadline = time.monotonic() + wait_sec
    while True:
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            connection.settimeout(timeout)
            connection.connect(path)
            return connection
        except (FileNotFoundError, ConnectionRefusedError) as error:
            connection.close()
            if time.monotonic() >= deadline:
                raise InfrastructureFailure(
                    f"Orange runtime is not running: {path} did not accept a connection "
                    f"within {wait_sec:g} seconds"
                ) from error
            time.sleep(0.5)
        except BaseException:
            connection.close()
            raise


def request(operation: str, payload: object) -> Any:
    """Dispatch one operation through the installed runtime service.

    Args:
        operation: Public ingest, retrieve, or generate operation.
        payload: JSON-compatible arguments without application credentials.

    Returns:
        JSON result returned by the application handler in its worker process.

    Raises:
        ApplicationFailure: Handler failure, deadline, or an invalid capability.
        InfrastructureFailure: The local service or provider cannot complete,
            including a runtime that has not started within STARTUP_WAIT_SEC.
    """
    path = os.environ["ORANGE_BROKER_SOCKET"]
    with connect_when_ready(
        path, float(os.environ["ORANGE_RUNTIME_TIMEOUT_SEC"])
    ) as connection:
        wire.send(
            connection,
            {
                "operation": operation,
                "payload": payload,
                "capability": os.environ.get("ORANGE_RUNTIME_CAPABILITY", ""),
                "request_id": secrets.token_hex(32),
            },
        )
        response = wire.receive(connection)
    if not response.get("ok"):
        error = {
            "provider": ProviderFailure,
            "infrastructure": InfrastructureFailure,
        }.get(
            response.get("kind"),
            ApplicationFailure,
        )
        raise error(str(response.get("error", "Runtime operation failed")))
    return response.get("value")


async def call_ingest(event: BaseModel) -> None:
    """Invoke the application's ingest handler through its indexing worker.

    Args:
        event: Application IngestEvent with corpus_path and refresh fields.
            Extra model fields are preserved at the transport boundary.

    Raises:
        ApplicationFailure: The service rejects the request or ingestion fails.
    """
    await asyncio.to_thread(request, "ingest", event.model_dump(mode="json"))


async def call_generate[ModelT: BaseModel](
    query: str, output_type: type[ModelT]
) -> ModelT:
    """Invoke generate in an isolated question session from the CLI.

    Args:
        query: Exact user question.
        output_type: Application GeneratedAnswer class, including custom fields.

    Returns:
        Validated application answer after its retrieval session completes.
    """
    value = await asyncio.to_thread(request, "generate", query)
    return output_type.model_validate(value)


async def call_retrieve[ModelT: BaseModel](
    query: str,
    retrieval_method: RetrievalMethod,
    output_type: type[ModelT],
) -> ModelT:
    """Invoke retrieve as the generation worker's scoped search tool.

    Args:
        query: Search phrase chosen by the assistant.
        retrieval_method: bm25, embed, or hybrid.
        output_type: Application RetrievedItem class; custom fields are preserved.

    Returns:
        Typed passages from a completed indexing-worker operation.

    Raises:
        ApplicationFailure: The capability is missing, expired, or belongs to
            another question; no direct database access is granted to generation.
    """
    value = await asyncio.to_thread(
        request,
        "retrieve",
        {
            "query": query,
            "retrieval_method": retrieval_method,
        },
    )
    return output_type.model_validate(value)
