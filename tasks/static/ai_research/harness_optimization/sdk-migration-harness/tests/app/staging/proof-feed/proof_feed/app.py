"""Wiring for proof-feed: the runtime service and its platform client."""

from wharfline import http, runtime

SERVICE = runtime.Service("proof-feed")
CLIENT = http.Client("proof-feed")
