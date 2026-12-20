// Closures that capture and change state.
pub fn running(xs: [u32; 4]) -> u32 {
    let mut total = 0;
    let add = |v: u32| {
        total += v;
    };
    for i in 0..4 {
        add(xs[i]);
    }
    total
}

pub fn fixed(x: u32) -> u32 {
    let y = x;
    y = y + 1;
    y
}

pub fn borrow(x: u32) -> u32 {
    let y = x;
    let r = &mut y;
    *r + 1
}

pub fn counted(xs: [u32; 4]) -> u32 {
    let mut seen = [0; 4];
    for i in 0..4 {
        seen[i] = xs[i] + 1;
    }
    let mut unused_total = 0;
    xs[0]
}
