# parcel-desk

parcel-desk runs the claims desk and its payouts. It runs on the platform runtime and talks to the platform through the shared client in `parcel_desk/app.py`.

## Layout

- `parcel_desk/handlers.py`
- `parcel_desk/rules.py`: tariff bands and input checks

## Operations notes

- `charge_booking_share`: The charge: Every call is a new charge; two requests for one order are two charges.
- `charge_booking_share`: The ledger line: Safe to send again: a repeat for the same shipment is the same ledger line.
- `charge_booking_share`: The ledger line: Puts back an amount we overcharged.
- `bill_split_fee`: The charge: Exactly one charge per order; a resend for the same order must not create a second.
- `bill_split_fee`: The charge: The customer asked for this.
- `bill_split_fee`: The ledger line: Every call is a new ledger line; two requests for one order are two ledger lines.

## Events

What we publish is described in `contracts/`; who reads it is in `fleet.yaml`.
