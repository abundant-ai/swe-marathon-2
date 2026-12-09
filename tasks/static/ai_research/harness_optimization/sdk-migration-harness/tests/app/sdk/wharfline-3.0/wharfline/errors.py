"""Errors raised by the platform client and the SDK modules.

PlatformError
 +-- NotFound            404
 +-- GoneError           the record exists but was cancelled or voided
 +-- ValidationError     400, 422 (ClientError is the same class)
 +-- ConflictError       409
 +-- ServerError         5xx after retries
 |    +-- TransportTimeout
 +-- PublishError        the broker refused an event
 +-- BulkError           raised by BulkResult.raise_for_errors()
"""

from __future__ import annotations


class PlatformError(Exception):
    status = 0

    def __init__(self, message: str = "", *, status: int | None = None, body=None):
        super().__init__(message)
        if status is not None:
            self.status = status
        self.body = body


class NotFound(PlatformError):
    status = 404


class GoneError(PlatformError):
    status = 410


class ValidationError(PlatformError):
    status = 400


ClientError = ValidationError


class ConflictError(PlatformError):
    status = 409


class ServerError(PlatformError):
    status = 503


class TransportTimeout(ServerError):
    status = 504


class PublishError(PlatformError):
    status = 502


class BulkError(PlatformError):
    def __init__(
        self, message: str = "", *, index: int = 0, cause: PlatformError | None = None
    ):
        super().__init__(message, status=getattr(cause, "status", 400))
        self.index = index
        self.cause = cause


def from_status(status: int, body) -> PlatformError:
    message = body.get("error", "") if isinstance(body, dict) else str(body)
    if status == 404:
        return NotFound(message, body=body)
    if status == 409:
        return ConflictError(message, body=body)
    if status in (400, 422):
        return ValidationError(message, status=status, body=body)
    if status >= 500:
        return ServerError(message, status=status, body=body)
    return PlatformError(message, status=status, body=body)
