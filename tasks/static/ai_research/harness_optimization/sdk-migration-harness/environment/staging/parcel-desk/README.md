# parcel-desk

parcel-desk books and charges freight for the depots it serves. It runs on the platform runtime and talks to the platform through the shared client in `parcel_desk/app.py`.

## Layout

- `parcel_desk/handlers.py`
- `parcel_desk/rules.py`: tariff bands and input checks

## Operations notes

- `bill_split_fee`: The fee split: Contract terms: round half up on this split.
- `bill_split_fee`: The ledger line: The customer asked for this.
- `charge_return_leg`: The fee split: Half the handling fee is billed here, half on the return leg.
- `charge_return_leg`: The charge: Runs when the customer requests it from the portal.
- `parcel_dates`: `dispatch_day`: Calendar day as printed on the depot wall, not the working day.
- `refund_claim`: The refund: The payout belongs to the claim, so a retry for that claim is harmless.

## Events

What we publish is described in `contracts/`; who reads it is in `fleet.yaml`.
