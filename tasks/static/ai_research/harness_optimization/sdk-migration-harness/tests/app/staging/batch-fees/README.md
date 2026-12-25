# batch-fees

batch-fees handles the money side of shipments: fees, top-ups and claims. It runs on the platform runtime and talks to the platform through the shared client in `batch_fees/app.py`.

## Layout

- `batch_fees/batch.py`
- `batch_fees/rules.py`: tariff bands and input checks

## Operations notes

- `charge_return_leg`: The charge: Customers do this as often as they like, so nothing identifies a repeat.
- `charge_return_leg`: The charge: Billed because the framework agreement says so.
- `charge_return_leg`: The ledger line: Safe to send again: a repeat for the same shipment is the same ledger line.
- `bill_shared_fee`: The fee split: The fee is split evenly between sender and receiver.
- `credit_topup`: The top-up charge: The customer asked for this.
- `pay_claim`: The refund: Risk flagged the account; this reverses the activity.
