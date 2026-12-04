pub fn base(zone: u8) -> u32 {
    if zone == 0 { 500 } else { 900 }
}

pub fn surcharge(grams: u32) -> u32 {
    grams / 100
}
