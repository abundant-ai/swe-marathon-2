fn main() {
    let mut x = 2;

    // you can reference x as &mut and pass it to multiplyBy2
    increment(&mut x);

    assert_eq(x, 3);
}

// you can access &mut here
fn increment(x: &mut Field) {
    // and dereference it with *
    *x += 1;
}
