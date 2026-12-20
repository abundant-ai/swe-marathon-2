// Vault keys: a key holder struct, a counter bumped through references, and a hint that
// needs a mutable buffer.
pub struct Slot {
    pub key: Field,
    pub uses: u32,
}

pub struct Guard {
    pub slot: &mut u32,
    pub limit: u32,
}

unconstrained fn spend_hint(g: Guard) -> u32 {
    *g.slot + g.limit
}

unconstrained fn take_pair<T>(p: T) -> u32 {
    let _ = p;
    1
}

pub fn bump(s: Slot) -> Slot {
    let mut uses = s.uses;
    let guard = Guard { slot: &mut uses, limit: 3 };
    // Safety: the result is bounded right after
    let next = unsafe { spend_hint(guard) };
    assert(next <= s.uses + 3);
    let pair = (&mut uses, 2);
    // Safety: only a count
    let k = unsafe { take_pair(pair) };
    Slot { key: s.key, uses: next + k }
}

pub fn reset(s: Slot) -> Slot {
    s.uses = 0;
    let total = s.uses;
    let r = &s.uses;
    *r = 1;
    Slot { key: s.key, uses: total }
}
