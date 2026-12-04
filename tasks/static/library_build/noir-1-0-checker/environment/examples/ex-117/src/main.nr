fn main() {
    let mut x = 1;
    let x_ref = &mut x;

    let mut y = *x_ref;
    let y_ref = &mut y;

    x = 2;
    *x_ref = 3;

    y = 4;
    *y_ref = 5;

    assert(x == 3);
    assert(*x_ref == 3);
    assert(y == 5);
    assert(*y_ref == 5);
}
