fn assert_returns_100(f: fn() -> Field) { // f takes no args and returns a Field
    assert(f() == 100);
}

fn main() {
    assert_returns_100(|| 100); // ok
    assert_returns_100(|| 150); // fails
}
