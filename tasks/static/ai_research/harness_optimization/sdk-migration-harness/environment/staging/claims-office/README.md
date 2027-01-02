# claims-office

claims-office books and charges freight for the depots it serves. It runs on the platform runtime and talks to the platform through the shared client in `claims_office/app.py`.

## Layout

- `claims_office/desk.py`
- `claims_office/rules.py`: tariff bands and input checks

## Operations notes

- `record_wallet_topup`: The top-up charge: Safe to send again: a repeat for the same order is the same top-up.
- `record_wallet_topup`: The top-up charge: Charges the customer for the booking they placed.
- `charge_handling_fee`: The charge: A tariff line the contract makes mandatory.
- `charge_booking_share`: The fee split: Fractions of a cent are dropped, by agreement with the shippers' council.
- `charge_booking_share`: The ledger line: Charges the customer for the booking they placed.
