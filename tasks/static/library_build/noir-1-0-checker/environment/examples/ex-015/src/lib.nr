mod store;

// A store module with a private record type and a crate-only helper.
use store::{Record, make, secret};

pub fn open(v: u32) -> Record {
    make(v)
}

pub fn peek(r: Record) -> u32 {
    r.sealed
}

pub fn shared(v: u32) -> u32 {
    secret(v)
}
