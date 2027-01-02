// Generic helpers with trait bounds over std traits.
use std::default::Default;

pub struct Coin {
    pub v: u64,
}

pub fn bigger<T>(a: T, b: T) -> T where T: Ord {
    if a > b { a } else { b }
}

pub fn max_coin(a: Coin, b: Coin) -> Coin {
    bigger(a, b)
}

pub fn same(a: Coin, b: Coin) -> bool {
    a == b
}

pub fn fresh<T>() -> T where T: Default {
    T::default()
}

pub fn fresh_coin() -> Coin {
    fresh()
}

pub fn widen(x: u8) -> u64 {
    x.into()
}

pub fn narrow(x: u64) -> u8 {
    x.into()
}
