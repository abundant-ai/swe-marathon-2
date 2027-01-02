fn foo(f: fn () -> Field) -> Field {
 f()
}

fn main() {
  let (x, y) = (50, 50);
  assert(foo(|| x + y) == 100); // error :(
}
