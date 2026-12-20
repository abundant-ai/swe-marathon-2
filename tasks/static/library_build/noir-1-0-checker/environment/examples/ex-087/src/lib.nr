// Values whose types nothing settles, and an expression whose value is dropped.
pub fn empty<T>() -> [T; 0] {
    []
}

pub fn use_empty() -> u32 {
    let e = empty();
    0
}

pub fn compare(a: u32, b: u32) -> u32 {
    a == b;
    a
}

pub fn unknown_field(x: u32) -> u32 {
    let s = Store::open(x);
    s.size
}

pub struct Store {
    pub size: u32,
}
