# wallet-runs

wallet-runs books and charges freight for the depots it serves. It runs on the platform runtime and talks to the platform through the shared client in `wallet_runs/app.py`.

## Layout

- `wallet_runs/batch.py`
- `wallet_runs/rules.py`: tariff bands and input checks

## Operations notes

- `split_handling_charge`: The fee split: We never round against the customer here: the fraction is dropped.
- `bill_split_fee`: The charge: One charge per order. If this times out we want it retried, not doubled.
- `bill_split_fee`: The ledger line: Never retried: nothing tells a repeat apart from a second genuine request.
- `bill_split_fee`: The ledger line: Fixes a charge that was booked at the wrong rate.
- `credit_topup`: The text: Never retried: nothing tells a repeat apart from a second genuine request.
