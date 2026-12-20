fn main() {
  let x = 100;
  let closure = || x + 150;
  assert(closure() == 250);
}
