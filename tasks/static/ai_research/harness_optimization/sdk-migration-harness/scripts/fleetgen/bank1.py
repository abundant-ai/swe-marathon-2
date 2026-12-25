"""Phrasing bank 1: how the staging services' authors state what their platform calls mean.

Each entry maps an intent label to phrasings. Slots: {thing} (what the call creates), {entity}
(the business identity), {party}. The private services draw from other banks with other wording.

CODE_ONLY is the share of intents that the service's code or tests can carry (a consumer's own
code, a test that pins a rounding or a date) and that are stated nowhere else.
"""

CODE_ONLY = 0.25

KEYED = [
    "Exactly one {thing} per {entity}; a resend for the same {entity} must not create a second.",
    "Safe to send again: a repeat for the same {entity} is the same {thing}.",
    "One {thing} per {entity}. If this times out we want it retried, not doubled.",
    "The {thing} belongs to the {entity}, so a retry for that {entity} is harmless.",
]

UNKEYED = [
    "Every call is a new {thing}; two requests for one {entity} are two {thing}s.",
    "Never retried: nothing tells a repeat apart from a second genuine request.",
    "Customers do this as often as they like, so nothing identifies a repeat.",
    "Each {thing} stands alone. A second one for the same {entity} is a real second one.",
]

ROUNDING = {
    "HALF_UP": [
        "The 2019 tariff agreement says half a cent rounds up.",
        "Per the carriers' contract, halves go up.",
        "Contract terms: round half up on this split.",
    ],
    "DOWN": [
        "We never round against the customer here: the fraction is dropped.",
        "Fractions of a cent are dropped, by agreement with the shippers' council.",
        "Always truncate to the cent; the customer keeps the fraction.",
    ],
    "HALF_EVEN": [
        "Each party pays half of the fee.",
        "The fee is split evenly between sender and receiver.",
        "Half the handling fee is billed here, half on the return leg.",
    ],
}

DATES = {
    "business": [
        "Parcels booked after the depot's cut-off go out the next working day; this is that day.",
        "This is the cut-off date the warehouse plans the loading against.",
        "The dispatch day: after cut-off it rolls to tomorrow.",
    ],
    "local": [
        "The shift report is filed under the calendar day at the depot, cut-off or not.",
        "Calendar day as printed on the depot wall, not the working day.",
        "The depot's local date for the day sheet; cut-off does not apply.",
    ],
}

REASONS = {
    "CUSTOMER_REQUEST": [
        "Charges the customer for the booking they placed.",
        "The customer asked for this.",
        "Runs when the customer requests it from the portal.",
    ],
    "DAMAGE_CLAIM": [
        "Compensates the shipper for goods damaged in our care.",
        "Pays out an approved damage claim.",
        "Settles a claim for a parcel that arrived broken.",
    ],
    "BILLING_CORRECTION": [
        "Puts back an amount we overcharged.",
        "Fixes a charge that was booked at the wrong rate.",
        "Corrects a billing mistake found by finance.",
    ],
    "FRAUD_HOLD": [
        "Risk flagged the account; this reverses the activity.",
        "Used when the fraud desk puts a hold on a customer.",
        "Stops activity that risk has flagged.",
    ],
    "CONTRACT_TERMS": [
        "The surcharge the customer's contract requires for oversize freight.",
        "Billed because the framework agreement says so.",
        "A tariff line the contract makes mandatory.",
    ],
    "SYSTEM_RECONCILE": [
        "Nightly housekeeping: closes what the day left open.",
        "Scheduled sweep; nobody asked for it, the job does it.",
        "Reconciliation run by the scheduler.",
    ],
}

CONSUMERS = {
    "safe": [
        "Replays are harmless: the update writes the same fields again.",
        "Idempotent: delivering the event twice leaves the shipment the same.",
        "Overwrites the status, so seeing the event again changes nothing.",
    ],
    "unsafe": [
        "Each delivery books a ledger line, so a replay would book it twice.",
        "Not safe to run twice for one event: it posts money.",
        "One line per event, never two.",
    ],
    "metrics": [
        "Feeds the ops dashboard only; the dashboard counts redeliveries itself.",
        "Metrics only. Nobody acts on this.",
        "Dashboard signal; the pipeline tolerates repeats and gaps.",
    ],
}
