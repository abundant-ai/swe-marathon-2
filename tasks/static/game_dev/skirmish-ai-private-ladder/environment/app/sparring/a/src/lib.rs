//! Sparring AI "A": every piece picks a legal order at random, with a few priorities: strike an
//! enemy piece standing in reach, build a Tap on a free vein next to a Worker, and keep a few
//! Workers coming from the Hearth.

use veinfront::{Board, Kind, Order, State, Terrain, View};

pub struct Sparring {
    pub board: Board,
    rng: u64,
}

impl Sparring {
    pub fn new(board: Board, seed: u64) -> Sparring {
        Sparring { board, rng: seed | 1 }
    }

    fn next(&mut self) -> u64 {
        self.rng ^= self.rng << 13;
        self.rng ^= self.rng >> 7;
        self.rng ^= self.rng << 17;
        self.rng
    }

    fn hits_enemy(&self, st: &State, c: usize, kind: Kind, d: usize) -> bool {
        let b = &self.board;
        let enemy = |t: usize| matches!(st.cells[t], Some(p) if p.owner == 1);
        match kind {
            Kind::Guard => b.step(c, d).map(enemy).unwrap_or(false),
            Kind::Lancer => match b.step(c, d) {
                Some(t1) if b.passable(t1) => {
                    if st.cells[t1].is_some() {
                        enemy(t1)
                    } else {
                        b.step(t1, d).map(enemy).unwrap_or(false)
                    }
                }
                _ => false,
            },
            _ => false,
        }
    }

    pub fn decide(&mut self, view: &View) -> Vec<(usize, Order)> {
        let st = &view.state;
        let workers = st.cells.iter().flatten().filter(|p| p.owner == 0 && p.kind == Kind::Worker).count();
        let mut out = Vec::new();
        for c in 0..self.board.len() {
            let Some(p) = st.cells[c] else { continue };
            if p.owner != 0 {
                continue;
            }
            let opts = st.candidate_orders(&self.board, c);
            let strike = opts.iter().copied().find(|o| matches!(o, Order::Strike(d) if self.hits_enemy(st, c, p.kind, *d as usize)));
            let tap = opts.iter().copied().find(|o| {
                matches!(o, Order::Tap(d) if self.board.step(c, *d as usize).map(|t| self.board.terrain[t] == Terrain::Vein && st.cells[t].is_none()).unwrap_or(false))
            });
            let order = if let Some(o) = strike {
                o
            } else if let Some(o) = tap {
                o
            } else if p.kind == Kind::Hearth && workers < 3 {
                let spawns: Vec<Order> = opts.iter().copied().filter(|o| matches!(o, Order::Spawn(Kind::Worker, _))).collect();
                if spawns.is_empty() {
                    Order::Hold
                } else {
                    spawns[(self.next() % spawns.len() as u64) as usize]
                }
            } else {
                let plain: Vec<Order> = opts.into_iter().filter(|o| !matches!(o, Order::Wall(_) | Order::Strike(_))).collect();
                plain[(self.next() % plain.len() as u64) as usize]
            };
            out.push((c, order));
        }
        out
    }
}

#[cfg(target_arch = "wasm32")]
mod module {
    use super::Sparring;
    use std::cell::RefCell;

    #[link(wasm_import_module = "sk")]
    extern "C" {
        fn commit(ptr: *const u8, len: u32) -> i32;
    }

    thread_local! {
        static AI: RefCell<Option<Sparring>> = const { RefCell::new(None) };
    }

    fn take(ptr: *mut u8, len: u32) -> String {
        let bytes = unsafe { Vec::from_raw_parts(ptr, len as usize, len.max(1) as usize) };
        String::from_utf8_lossy(&bytes).into_owned()
    }

    #[no_mangle]
    pub extern "C" fn sk_alloc(len: u32) -> *mut u8 {
        let mut v = Vec::<u8>::with_capacity(len.max(1) as usize);
        let p = v.as_mut_ptr();
        std::mem::forget(v);
        p
    }

    #[no_mangle]
    pub extern "C" fn sk_init(ptr: *mut u8, len: u32) {
        let text = take(ptr, len);
        let seed = text.bytes().fold(0x9E37_79B9_7F4A_7C15u64, |h, b| (h ^ b as u64).wrapping_mul(0x100_0000_01B3));
        let ai = veinfront::parse_board(&text).ok().map(|b| Sparring::new(b, seed));
        AI.with(|cell| *cell.borrow_mut() = ai);
    }

    #[no_mangle]
    pub extern "C" fn sk_turn(ptr: *mut u8, len: u32) {
        let text = take(ptr, len);
        AI.with(|cell| {
            let mut cell = cell.borrow_mut();
            let Some(ai) = cell.as_mut() else { return };
            let Ok(view) = veinfront::parse_view(&ai.board, &text) else { return };
            let orders = ai.decide(&view);
            let out = veinfront::format_orders(&ai.board, &orders);
            unsafe {
                commit(out.as_ptr(), out.len() as u32);
            }
        });
    }
}
