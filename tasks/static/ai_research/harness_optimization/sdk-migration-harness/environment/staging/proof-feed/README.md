# proof-feed

proof-feed keeps depot paperwork and the status feed in step. It runs on the platform runtime and talks to the platform through the shared client in `proof_feed/app.py`.

## Layout

- `proof_feed/consumers.py`
- `proof_feed/handlers.py`
- `proof_feed/rules.py`: tariff bands and input checks

## Operations notes

- `on_proof`: This consumer: Overwrites the status, so seeing the event again changes nothing.
- `stamp_parcel`: `load_day`: Calendar day as printed on the depot wall, not the working day.

## Events

What we publish is described in `contracts/`; who reads it is in `fleet.yaml`.
