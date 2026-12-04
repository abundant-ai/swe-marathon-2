// Small range and sign helpers used by a lending circuit.
pub fn low_bits(x: Field) -> Field {
    x & 0xff
}

pub fn is_set(flag: u8) -> bool {
    flag as bool
}

pub fn flip(balance: u64) -> u64 {
    -balance
}

pub fn shifted(debt: i64, rate: u32) -> i64 {
    debt + rate
}
