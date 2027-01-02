fn main() {
    let mut array = [1, 2, 3];

    let ref1 = &mut array;
    let ref2 = &mut array;

    ref1[0] = 42;
    println(*ref2);  // [42, 2, 3]
}
