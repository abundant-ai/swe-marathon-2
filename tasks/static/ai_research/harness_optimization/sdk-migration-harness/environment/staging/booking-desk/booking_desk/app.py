"""Wiring for booking-desk: the runtime service and its platform client."""

from wharfline import http, runtime

SERVICE = runtime.Service("booking-desk")
CLIENT = http.Client("booking-desk")
