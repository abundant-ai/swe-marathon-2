"""Wiring for wallet-runs: the runtime service and its platform client."""

from wharfline import http, runtime

SERVICE = runtime.Service("wallet-runs")
CLIENT = http.Client("wallet-runs")
