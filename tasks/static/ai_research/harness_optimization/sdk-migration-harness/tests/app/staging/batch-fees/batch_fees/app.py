"""Wiring for batch-fees: the runtime service and its platform client."""

from wharfline import http, runtime

SERVICE = runtime.Service("batch-fees")
CLIENT = http.Client("batch-fees")
