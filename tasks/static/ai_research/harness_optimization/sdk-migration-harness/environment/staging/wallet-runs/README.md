# wallet-runs

wallet-runs runs the claims desk and its payouts. It runs on the platform runtime and talks to the platform through the shared client in `wallet_runs/app.py`.

## Layout

- `wallet_runs/batch.py`
- `wallet_runs/rules.py`: tariff bands and input checks

## Operations notes

- `bill_shared_fee`: The ledger line: Safe to send again: a repeat for the same shipment is the same ledger line.
- `charge_return_leg`: The charge: A tariff line the contract makes mandatory.
- `take_topup`: The top-up charge: Runs when the customer requests it from the portal.
