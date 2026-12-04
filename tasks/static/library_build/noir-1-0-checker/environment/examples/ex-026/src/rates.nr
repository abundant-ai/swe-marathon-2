pub fn base_rate(band: u8) -> u64 {
    20 + (band as u64) * 5
}

fn overtime_rate(band: u8) -> u64 {
    base_rate(band) * 3 / 2
}
