"""Wiring for linehaul-events: the runtime service and its platform client."""

from wharfline import http, runtime

SERVICE = runtime.Service("linehaul-events")
CLIENT = http.Client("linehaul-events")
