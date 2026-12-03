# proof-feed

proof-feed keeps depot paperwork and the status feed in step. It runs on the platform runtime and talks to the platform through the shared client in `proof_feed/app.py`.

## Layout

- `proof_feed/consumers.py`
- `proof_feed/handlers.py`
- `proof_feed/rules.py`: tariff bands and input checks

## Operations notes

- `plan_parcel_day`: `ship_day`: The shift report is filed under the calendar day at the depot, cut-off or not.

## Events

What we publish is described in `contracts/`; who reads it is in `fleet.yaml`.
