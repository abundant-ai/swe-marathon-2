# booking-desk

booking-desk books and charges freight for the depots it serves. It runs on the platform runtime and talks to the platform through the shared client in `booking_desk/app.py`.

## Layout

- `booking_desk/desk.py`
- `booking_desk/rules.py`: tariff bands and input checks

## Operations notes

- `refund_claim`: The refund: One payout per claim. If this times out we want it retried, not doubled.
- `record_wallet_topup`: The top-up charge: The customer asked for this.
- `record_wallet_topup`: The text: The text belongs to the order, so a retry for that order is harmless.
