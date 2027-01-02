// Choosing a handler at run time: both branches must have the same function type.
unconstrained fn fast_half(x: u32) -> u32 {
    x / 2
}

fn slow_half(x: u32) -> u32 {
    x / 2
}

pub struct Handler {
    pub run: fn(u32) -> u32,
    pub tag: u8,
}

pub fn choose(x: u32, quick: bool) -> u32 {
    let f = if quick { slow_half } else { fast_half };
    f(x)
}

pub fn handler(x: u32) -> u32 {
    let h = Handler { run: fast_half, tag: 1 };
    let run = h.run;
    run(x) + h.tag as u32
}

pub fn handlers(x: u32) -> u32 {
    let hs = [fast_half, fast_half];
    hs[0](x)
}

pub fn direct(x: u32) -> u32 {
    // Safety: checked by the caller
    unsafe { fast_half(x) } + slow_half(x)
}
