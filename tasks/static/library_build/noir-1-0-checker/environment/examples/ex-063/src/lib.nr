// Helpers that run outside the circuit and hand back things the circuit cannot take.
fn double(x: u32) -> u32 {
    x * 2
}

unconstrained fn pick_op() -> fn(u32) -> u32 {
    double
}

unconstrained fn slot(x: u32) -> &mut u32 {
    &mut (x + 1)
}

pub fn run(x: u32) -> u32 {
    // Safety: the operation is applied to a checked input
    let op = unsafe { pick_op() };
    // Safety: the slot is read once
    let s = unsafe { slot(x) };
    op(x) + *s
}
