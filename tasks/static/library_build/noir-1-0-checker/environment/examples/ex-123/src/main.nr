fn main() {
    let s = [0];
    let ps = &s;
    ps[0] = 1; // Error: `ps` is a `&` reference, so it cannot be written to
}
