"""Wiring for dock-billing: the runtime service and its platform client."""

from wharfline import http, runtime

SERVICE = runtime.Service("dock-billing")
CLIENT = http.Client("dock-billing")
