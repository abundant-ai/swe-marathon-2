// Hand-off between helpers: closures carry the fee schedule.
pub fn apply<Env>(f: fn[Env](u64) -> u64, x: u64) -> u64 {
    f(x)
}

pub fn with_fee(x: u64, fee: u64) -> u64 {
    apply(|v| v + fee, x)
}

fn halve(x: u32) -> u32 {
    x / 2
}

pub fn wrong_kind(x: u64) -> u64 {
    apply(halve, x)
}

pub fn label(name: str<5>) -> str<6> {
    name
}

pub fn get_both(x: u8) -> (u8, bool) {
    (x, x)
}
