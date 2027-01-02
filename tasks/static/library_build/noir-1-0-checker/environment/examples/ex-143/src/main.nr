fn mutate_and_print(a: &[Field; 3], b: &mut [Field; 3]) {
    println(*a);
    *b = [100, 200, 300];
    println(*a);  // This line can be different from the first print if a = b
}

fn main() {
    let mut array = [1, 2, 3];
    mutate_and_print(&array, &mut array);
}
