# claims-office

claims-office handles the money side of shipments: fees, top-ups and claims. It runs on the platform runtime and talks to the platform through the shared client in `claims_office/app.py`.

## Layout

- `claims_office/desk.py`
- `claims_office/rules.py`: tariff bands and input checks

## Operations notes

- `refund_claim`: The refund: Safe to send again: a repeat for the same claim is the same payout.
- `bill_shared_fee`: The ledger line: The ledger line belongs to the order, so a retry for that order is harmless.
- `charge_booking_share`: The fee split: The 2019 tariff agreement says half a cent rounds up.
- `charge_booking_share`: The charge: Billed because the framework agreement says so.
- `charge_booking_share`: The ledger line: One ledger line per shipment. If this times out we want it retried, not doubled.
