// Running counters for a rate limiter.
fn add_one(r: &mut u32) {
    *r += 1;
}

fn reset(r: &u32) {
    *r = 0;
}

pub fn hits(n: u32) -> u32 {
    let count = 0;
    for _ in 0..4 {
        count = count + n;
    }
    count
}

pub fn bumped(n: u32) -> u32 {
    let total = n;
    add_one(&mut total);
    total
}

pub fn cleared(n: u32) -> u32 {
    let mut x = n;
    reset(&x);
    x
}

pub fn closure_count(n: u32) -> u32 {
    let mut seen = n;
    let mut tick = || { seen += 1; };
    tick();
    seen
}

pub fn untouched(n: u32) -> u32 {
    let mut kept = n * 3;
    kept
}
