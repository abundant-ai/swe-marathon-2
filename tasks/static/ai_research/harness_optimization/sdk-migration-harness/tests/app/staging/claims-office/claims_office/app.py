"""Wiring for claims-office: the runtime service and its platform client."""

from wharfline import http, runtime

SERVICE = runtime.Service("claims-office")
CLIENT = http.Client("claims-office")
