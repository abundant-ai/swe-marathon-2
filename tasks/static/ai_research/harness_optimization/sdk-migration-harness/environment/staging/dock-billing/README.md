# dock-billing

dock-billing books and charges freight for the depots it serves. It runs on the platform runtime and talks to the platform through the shared client in `dock_billing/app.py`.

## Layout

- `dock_billing/handlers.py`
- `dock_billing/rules.py`: tariff bands and input checks

## Operations notes

- `charge_handling_fee`: The fee split: Per the carriers' contract, halves go up.
- `charge_handling_fee`: The charge: Every call is a new charge; two requests for one order are two charges.
- `charge_handling_fee`: The charge: Billed because the framework agreement says so.
- `charge_handling_fee`: The ledger line: One ledger line per order. If this times out we want it retried, not doubled.
- `charge_booking_share`: The charge: Charges the customer for the booking they placed.
- `charge_booking_share`: The ledger line: Never retried: nothing tells a repeat apart from a second genuine request.
- `parcel_dates`: `load_day`: Calendar day as printed on the depot wall, not the working day.
- `pay_claim`: The refund: The payout belongs to the claim, so a retry for that claim is harmless.
- `pay_claim`: The refund: Used when the fraud desk puts a hold on a customer.

## Events

What we publish is described in `contracts/`; who reads it is in `fleet.yaml`.
