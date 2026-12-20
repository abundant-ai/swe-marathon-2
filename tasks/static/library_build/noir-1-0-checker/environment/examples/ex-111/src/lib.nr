// Compile-time code used in the wrong place.
comptime fn base() -> u32 {
    12
}

pub fn scaled(x: u32) -> u32 {
    x + comptime { base() * x }
}

pub fn snippet() -> Quoted {
    quote { 1 + 2 }
}

pub fn plain(x: u32) -> u32 {
    let q = quote { x };
    x
}
