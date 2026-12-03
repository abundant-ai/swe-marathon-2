# booking-desk

booking-desk handles the money side of shipments: fees, top-ups and claims. It runs on the platform runtime and talks to the platform through the shared client in `booking_desk/app.py`.

## Layout

- `booking_desk/desk.py`
- `booking_desk/rules.py`: tariff bands and input checks

## Operations notes

- `credit_topup`: The top-up charge: Safe to send again: a repeat for the same order is the same top-up.
- `credit_topup`: The top-up charge: Charges the customer for the booking they placed.
- `credit_topup`: The text: Safe to send again: a repeat for the same shipment is the same text.
- `charge_handling_fee`: The charge: Exactly one charge per order; a resend for the same order must not create a second.
- `charge_handling_fee`: The charge: Charges the customer for the booking they placed.
