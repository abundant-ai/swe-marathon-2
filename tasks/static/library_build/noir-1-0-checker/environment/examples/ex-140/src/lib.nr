// Records, tuples and arrays: a few shapes that do not line up.
pub struct Point {
    pub x: u32,
    pub y: u32,
    pub z: u32,
}

pub fn origin() -> Point {
    Point { x: 0, y: 0 }
}

pub fn third(t: (u32, u32)) -> u32 {
    t.2
}

pub fn split(t: (u32, u32, u32)) -> u32 {
    let (a, b) = t;
    a + b
}

pub fn row() -> [u32; 3] {
    [1, 2, true]
}

pub fn call_value(x: u32) -> u32 {
    let k = 3;
    k(x)
}

pub fn generic_box() -> u32 {
    let b: Holder<u32, u32> = Holder { v: 1 };
    b.v
}

pub struct Holder<T> {
    pub v: T,
}

pub fn ident<T>(x: T) -> T {
    x
}

pub fn ident_twice(x: u32) -> u32 {
    ident::<u32, u32>(x)
}
