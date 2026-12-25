# dock-billing

dock-billing handles the money side of shipments: fees, top-ups and claims. It runs on the platform runtime and talks to the platform through the shared client in `dock_billing/app.py`.

## Layout

- `dock_billing/handlers.py`
- `dock_billing/rules.py`: tariff bands and input checks

## Operations notes

- `split_handling_charge`: The fee split: We never round against the customer here: the fraction is dropped.
- `split_handling_charge`: The charge: Safe to send again: a repeat for the same shipment is the same charge.
- `cancel_shipment`: The cancellation: Used when the fraud desk puts a hold on a customer.
- `refund_claim`: The refund: Pays out an approved damage claim.

## Events

What we publish is described in `contracts/`; who reads it is in `fleet.yaml`.
