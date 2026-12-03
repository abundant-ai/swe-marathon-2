# linehaul-events

linehaul-events tracks shipments from booking to proof of delivery. It runs on the platform runtime and talks to the platform through the shared client in `linehaul_events/app.py`.

## Layout

- `linehaul_events/consumers.py`
- `linehaul_events/handlers.py`
- `linehaul_events/rules.py`: tariff bands and input checks

## Operations notes

- `on_delivered`: This consumer: Feeds the ops dashboard only; the dashboard counts redeliveries itself.
- `on_proof`: This consumer: Each delivery books a ledger line, so a replay would book it twice.
- `stamp_parcel`: `roster_day`: Parcels booked after the depot's cut-off go out the next working day; this is that day.

## Events

What we publish is described in `contracts/`; who reads it is in `fleet.yaml`.
