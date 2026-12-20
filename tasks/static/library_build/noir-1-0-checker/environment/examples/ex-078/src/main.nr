// Square roots come from the prover's environment and are checked in-circuit.
#[oracle(sqrt_hint)]
fn sqrt_oracle(x: Field) -> Field {}

unconstrained fn root_ref(x: Field) -> &mut Field {
    &mut x
}

unconstrained fn roots(x: Field) -> [Field] {
    @[x, x]
}

unconstrained fn chooser() -> fn(Field) -> Field {
    double
}

unconstrained fn bump(r: &mut Field) {
    *r += 1;
}

fn double(x: Field) -> Field {
    x * 2
}

fn main(x: Field) -> pub Field {
    // Safety: the root is squared and compared below
    let r = unsafe { root_ref(x) };
    // Safety: only the first entry is used
    let v = unsafe { roots(x) };
    // Safety: the chosen function is deterministic
    let f = unsafe { chooser() };
    let mut acc = x;
    // Safety: the bumped value is not trusted
    unsafe { bump(&mut acc) };
    // Safety: no unconstrained call inside
    let d = unsafe { double(x) };
    assert(*r * *r == x);
    v[0] + f(x) + acc + d
}
