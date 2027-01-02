// Sensor bank: readings come in as a growing list from an off-circuit reader.
pub struct Batch {
    pub first: u32,
    pub rest: [u32],
}

pub type Samples = [u32];

unconstrained fn read_all(n: u32) -> Samples {
    let mut out = @[];
    for i in 0..n {
        out = out.push_back(i);
    }
    out
}

unconstrained fn read_batch(n: u32) -> Batch {
    Batch { first: n, rest: @[n] }
}

unconstrained fn echo<T>(t: T) -> T {
    t
}

pub fn average(n: u32) -> u32 {
    // Safety: every sample is bounded afterwards
    let all = unsafe { read_all(n) };
    // Safety: the first sample is compared with n
    let b = unsafe { read_batch(n) };
    assert(b.first == n);
    // Safety: the echo is compared with its input
    let pair = unsafe { echo((n, @[n])) };
    all.len() + pair.0
}
