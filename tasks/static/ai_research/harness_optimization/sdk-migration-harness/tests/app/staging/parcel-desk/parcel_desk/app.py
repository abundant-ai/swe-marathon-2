"""Wiring for parcel-desk: the runtime service and its platform client."""

from wharfline import http, runtime

SERVICE = runtime.Service("parcel-desk")
CLIENT = http.Client("parcel-desk")
