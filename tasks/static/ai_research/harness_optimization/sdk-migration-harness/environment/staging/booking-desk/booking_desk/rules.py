"""Tariff bands and input checks for booking-desk. No platform calls here."""

WEIGHT_BANDS = [
    (7, 14.22),
    (11, 6.53),
    (29, 5.25),
    (39, 19.19),
]


def band_rate(weight_kg):
    """Rate per kilogram for a parcel of ``weight_kg``; the heaviest band applies above it."""
    rate = WEIGHT_BANDS[0][1]
    for floor, band in WEIGHT_BANDS:
        if weight_kg >= floor:
            rate = band
    return rate


def label_for(parcel_id, depot_code):
    """The text printed on a parcel label."""
    return "WL-" + depot_code.upper() + "-" + parcel_id.split("_")[-1]


def check_reference(reference):
    if not reference or len(reference) > 40:
        raise ValueError("a reference is 1 to 40 characters")
    return reference.strip()
