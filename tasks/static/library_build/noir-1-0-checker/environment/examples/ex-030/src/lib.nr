// Assorted guard code: loops, oracles, globals and unsafe blocks.
#[oracle(lookup_slot)]
fn lookup(x: Field) -> Field {}

mut global ATTEMPTS: u32 = 3;

unconstrained fn find(xs: [u32; 6], t: u32) -> u32 {
    let mut i = 0;
    let mut at = 6;
    while i < 6 {
        if xs[i] == t {
            at = i;
        }
        i += 1;
    }
    at
}

pub fn locate(xs: [u32; 6], t: u32) -> u32 {
    let at = unsafe { find(xs, t) };
    assert(xs[at] == t);
    at
}

pub fn retry(x: u32) -> u32 {
    let mut n = 0;
    while n < x {
        n += 1;
    }
    n
}

pub fn spin(x: u32) -> u32 {
    let mut n = 0;
    for i in 0..10 {
        if i == x {
            break;
        }
        n += i;
    }
    n
}

pub unconstrained fn poll(x: u32) -> u32 {
    let mut n = x;
    loop {
        n += 1;
    }
    n
}

pub fn plain(x: u32) -> u32 {
    // Safety: nothing here needs it
    unsafe { x + 1 }
}

pub unconstrained fn inner(xs: [u32; 6]) -> u32 {
    // Safety: already outside the circuit
    unsafe { find(xs, 1) }
}
