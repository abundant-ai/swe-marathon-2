/// Confirm that the freshly compiled standard-library executable can start.
fn main() {
    let arguments: Vec<_> = std::env::args().collect();
    assert_eq!(arguments.len(), 2);
    assert_eq!(arguments[1], "serve");
    println!("rust build ready");
}
