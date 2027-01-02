// Integer and field mistakes in a small fixed-point helper.
pub fn scale(a: u32, b: u64) -> u64 {
    a * b
}

pub fn signed_mix(a: i32, b: u32) -> u32 {
    if a > b { 1 } else { 0 }
}

pub fn field_order(a: Field, b: Field) -> bool {
    a < b
}

pub fn field_mask(a: Field) -> Field {
    a & 255
}

pub fn small() -> u8 {
    let v: u8 = 300;
    v
}

pub fn flag(x: u32) -> bool {
    x as bool
}

pub fn neg(x: u32) -> u32 {
    -x
}

pub fn pick(xs: [u32; 4], i: u8) -> u32 {
    xs[i]
}
