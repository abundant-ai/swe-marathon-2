fn sum(values: &[Field; 3]) -> Field {
    // Auto-dereferences: you can index directly through the reference
    values[0] + values[1] + values[2]
}

fn main() {
    let data = [1, 2, 3];
    let total = sum(&data);
    assert(total == 6);
}
