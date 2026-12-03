# batch-fees

batch-fees handles the money side of shipments: fees, top-ups and claims. It runs on the platform runtime and talks to the platform through the shared client in `batch_fees/app.py`.

## Layout

- `batch_fees/batch.py`
- `batch_fees/rules.py`: tariff bands and input checks

## Operations notes

- `bill_shared_fee`: The charge: One charge per shipment. If this times out we want it retried, not doubled.
- `bill_shared_fee`: The charge: Billed because the framework agreement says so.
- `bill_shared_fee`: The ledger line: Each ledger line stands alone. A second one for the same order is a real second one.
- `bill_shared_fee`: The ledger line: Charges the customer for the booking they placed.
- `take_topup`: The top-up charge: Exactly one top-up per shipment; a resend for the same shipment must not create a second.
- `take_topup`: The text: Safe to send again: a repeat for the same order is the same text.
