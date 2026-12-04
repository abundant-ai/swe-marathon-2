fn foo<let A: u8, let B: u32, let C: i64>() {}

fn main() {
    // For any constant meant to be a different type than u32, we must specify the type on the literal
    foo::<0u8, 2, 3i64>();
}
