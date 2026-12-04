fn main() {
    let mut vector = [];
    vector = vector.push_back(1);
    vector = vector.push_back(2);
    // Without turbofish a type annotation would be needed on the left hand side
    let array = vector.as_array::<2>();
}
