// Fixed-point helpers with the scale carried as a numeric generic.
pub struct Fixed<let SCALE: u32> {
    pub raw: u64,
}

pub fn join<let N: u32, let M: u32>(a: [u64; N], b: [u64; M]) -> [u64; N + M] {
    let mut out = [0; N + M];
    for i in 0..N {
        out[i] = a[i];
    }
    for i in 0..M {
        out[N + i] = b[i];
    }
    out
}

pub fn scale_of<let SCALE: u32>() -> u32 {
    SCALE
}

pub fn both(a: [u64; 2], b: [u64; 3]) -> [u64; 6] {
    join(a, b)
}

pub fn wrong_scale() -> u32 {
    scale_of::<100, 10>()
}

pub fn price(p: Fixed<100, 2>) -> u64 {
    p.raw
}

pub fn nothing<T>() -> [T; 0] {
    []
}

pub fn count() -> u32 {
    let empty = nothing();
    empty.len()
}
