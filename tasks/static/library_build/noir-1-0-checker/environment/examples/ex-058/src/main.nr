fn main() {
    let age = 30;
    // age = age + 5; // Would error as `age` is immutable by default.

    let mut age = age + 5; // Temporarily mutates `age` with a new value.

    let age = age; // Locks `age`'s mutability again.

    assert (age == 35);
}
