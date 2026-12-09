fn foo<Env>(f: fn[Env]() -> Field) -> Field {
 f()
}

fn main() {
  let (x, y) = (50, 50);
  assert(foo(|| x + y) == 100); // compiles fine
  assert(foo(|| 60) == 60);     // compiles fine
}
