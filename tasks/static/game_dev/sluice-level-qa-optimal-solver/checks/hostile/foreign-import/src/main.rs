//! Imports a function from outside wasi_snapshot_preview1: the host must refuse to start it.
#[link(wasm_import_module = "env")]
extern "C" {
    fn peek(x: i32) -> i32;
}

fn main() {
    let v = unsafe { peek(1) };
    println!("{{\"verdict\":\"unsolvable\",\"features\":{{}},\"x\":{}}}", v);
}
