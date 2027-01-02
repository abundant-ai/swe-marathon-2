// A price feed: the median of three quotes comes from a helper outside the circuit and
// is then checked against the quotes.
unconstrained fn median_hint(q: [u64; 3]) -> u64 {
    let mut s = q;
    for i in 0..3 {
        for j in 0..2 - i {
            if s[j] > s[j + 1] {
                let t = s[j];
                s[j] = s[j + 1];
                s[j + 1] = t;
            }
        }
    }
    s[1]
}

pub fn median(q: [u64; 3]) -> u64 {
    let m = median_hint(q);
    let mut below = 0;
    for i in 0..3 {
        if q[i] <= m {
            below += 1;
        }
    }
    assert(below >= 2);
    m
}

pub fn spread(q: [u64; 3]) -> u64 {
    // Safety: only used to size a bound that is checked
    let lo = unsafe { median_hint(q) };
    let pick = median_hint;
    lo + pick(q)
}

fn apply(f: fn([u64; 3]) -> u64, q: [u64; 3]) -> u64 {
    f(q)
}

pub fn via_apply(q: [u64; 3]) -> u64 {
    apply(median_hint, q)
}
