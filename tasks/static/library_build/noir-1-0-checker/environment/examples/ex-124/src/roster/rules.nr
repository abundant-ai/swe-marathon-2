pub fn cap(n: u32) -> u32 {
    if n > 5 { 5 } else { n }
}

pub(crate) fn floor(n: u32) -> u32 {
    if n < 1 { 1 } else { n }
}

fn main(n: u32) -> u32 {
    n
}
