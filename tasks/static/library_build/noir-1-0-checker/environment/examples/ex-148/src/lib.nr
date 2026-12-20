mod rates;

// Shipping quotes: a base rate per zone plus a weight surcharge.
pub fn price(zone: u8, grams: u32) -> u32 {
    rates::base(zone) + rates::surcharge(grams)
}
