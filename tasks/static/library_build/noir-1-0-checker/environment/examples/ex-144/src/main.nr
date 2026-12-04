unconstrained fn unconstrained_add(v0: Field, v1: Field) -> Field {
    v0 + v1
}

fn main(v0: Field, v1: Field) {
    let foo = v0 + v1;
    // Safety: `bar` is constrained below by `assert(foo == bar)`
    let bar = unsafe { unconstrained_add(v0, v1) };
    assert(foo == bar);
}
