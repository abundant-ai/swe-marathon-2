//! A starting point for the Veinfront AI module: it reads the board and every turn, and commits
//! an empty order list, so every piece holds. `docs/BOT_INTERFACE.md` describes the exports and
//! imports used here.

use std::cell::RefCell;
use veinfront::{format_orders, parse_board, parse_view, Board, Order};

#[link(wasm_import_module = "sk")]
extern "C" {
    /// Offers an order list; the last one offered before the turn ends stands.
    fn commit(ptr: *const u8, len: u32) -> i32;
    /// Fuel left in the current call.
    #[allow(dead_code)]
    fn fuel_left() -> i64;
    /// Writes a line to the arena's log (shown with `arena play --log`).
    #[allow(dead_code)]
    fn log(ptr: *const u8, len: u32);
}

thread_local! {
    static BOARD: RefCell<Option<Board>> = const { RefCell::new(None) };
}

/// Hands the host a buffer of `len` bytes for the next call's input.
#[no_mangle]
pub extern "C" fn sk_alloc(len: u32) -> *mut u8 {
    let mut v = Vec::<u8>::with_capacity(len.max(1) as usize);
    let p = v.as_mut_ptr();
    std::mem::forget(v);
    p
}

fn take(ptr: *mut u8, len: u32) -> String {
    let cap = len.max(1) as usize;
    let bytes = unsafe { Vec::from_raw_parts(ptr, len as usize, cap) };
    String::from_utf8_lossy(&bytes).into_owned()
}

/// Called once with the board text before the first turn (and again after a trap).
#[no_mangle]
pub extern "C" fn sk_init(ptr: *mut u8, len: u32) {
    let text = take(ptr, len);
    let board = parse_board(&text).ok();
    BOARD.with(|b| *b.borrow_mut() = board);
}

/// Called once per turn with the turn text.
#[no_mangle]
pub extern "C" fn sk_turn(ptr: *mut u8, len: u32) {
    let text = take(ptr, len);
    BOARD.with(|b| {
        let b = b.borrow();
        let Some(board) = b.as_ref() else { return };
        let Ok(_view) = parse_view(board, &text) else { return };
        let orders: Vec<(usize, Order)> = Vec::new();
        let out = format_orders(board, &orders);
        unsafe {
            commit(out.as_ptr(), out.len() as u32);
        }
    });
}
