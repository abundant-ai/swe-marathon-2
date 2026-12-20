mod views;

// Two kinds of ledger view share method names; which one runs depends on the value's type.
use views::{Cached, Live};

fn open_cached(v: u64) -> Cached {
    Cached { v }
}

fn open_live(v: u64) -> Live {
    Live { v }
}

pub fn balance_cached(v: u64) -> u64 {
    let view = open_cached(v);
    view.read()
}

pub fn balance_live(v: u64) -> u64 {
    let view = open_live(v);
    view.read()
}

pub fn balance_checked(v: u64) -> u64 {
    let view = open_cached(v);
    // Safety: compared with the stored value
    let r = unsafe { view.read() };
    assert(r == v);
    r
}
