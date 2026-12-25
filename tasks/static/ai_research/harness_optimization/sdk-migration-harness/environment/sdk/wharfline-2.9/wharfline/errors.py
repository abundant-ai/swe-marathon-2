"""Errors raised by the platform client.

PlatformError (also importable as WharflineError)
 +-- NotFound          404; also a KeyError, so lookups can be written with `except KeyError`
 +-- ClientError       400, 409, 422; .status tells which
 +-- ServerError       5xx after retries
 |    +-- TransportTimeout
 +-- PublishError      the broker refused an event
 +-- BulkError         one update of a batch failed; .index says which
"""


class PlatformError(Exception):
    status = 0

    def __init__(self, message="", status=None, body=None):
        super().__init__(message)
        if status is not None:
            self.status = status
        self.body = body


WharflineError = PlatformError


class NotFound(PlatformError, KeyError):
    status = 404

    def __str__(self):
        return Exception.__str__(self)


class ClientError(PlatformError):
    status = 400


class ServerError(PlatformError):
    status = 503


class TransportTimeout(ServerError):
    status = 504


class PublishError(PlatformError):
    status = 502


class BulkError(PlatformError):
    def __init__(self, message="", index=0, cause=None):
        super().__init__(message, status=getattr(cause, "status", 400))
        self.index = index
        self.cause = cause


def from_status(status, body):
    message = body.get("error", "") if isinstance(body, dict) else str(body)
    if status == 404:
        return NotFound(message, body=body)
    if status in (400, 409, 422):
        return ClientError(message, status=status, body=body)
    if status >= 500:
        return ServerError(message, status=status, body=body)
    return PlatformError(message, status=status, body=body)
