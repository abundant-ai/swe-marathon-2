//! Sparring AI "B": a fixed script. Workers claim the nearest free veins until six Taps stand;
//! then the Hearth makes Guards, and once six Guards stand they all march on the enemy Hearth,
//! striking any enemy piece next to them on the way.

use veinfront::{Board, Kind, Order, State, Terrain, View};

pub struct Sparring {
    pub board: Board,
}

impl Sparring {
    pub fn new(board: Board) -> Sparring {
        Sparring { board }
    }

    /// Breadth-first distances from `from` over cells that are not rock.
    fn distances(&self, from: usize) -> Vec<u32> {
        let mut dist = vec![u32::MAX; self.board.len()];
        let mut queue = vec![from];
        dist[from] = 0;
        let mut i = 0;
        while i < queue.len() {
            let c = queue[i];
            i += 1;
            for d in 0..6 {
                if let Some(t) = self.board.step(c, d) {
                    if self.board.passable(t) && dist[t] == u32::MAX {
                        dist[t] = dist[c] + 1;
                        queue.push(t);
                    }
                }
            }
        }
        dist
    }

    fn step_toward(&self, st: &State, c: usize, goal: usize, taken: &mut Vec<usize>) -> Order {
        let dist = self.distances(goal);
        let mut best: Option<(u32, u8)> = None;
        for d in 0..6u8 {
            let Some(t) = self.board.step(c, d as usize) else { continue };
            if !self.board.passable(t) || st.cells[t].is_some() || taken.contains(&t) || dist[t] >= dist[c] {
                continue;
            }
            if best.map(|(bd, _)| dist[t] < bd).unwrap_or(true) {
                best = Some((dist[t], d));
            }
        }
        match best {
            Some((_, d)) => {
                taken.push(self.board.step(c, d as usize).unwrap());
                Order::Move(d)
            }
            None => Order::Hold,
        }
    }

    pub fn decide(&mut self, view: &View) -> Vec<(usize, Order)> {
        let st = &view.state;
        let mine = |k: Kind| (0..self.board.len()).filter(move |&c| matches!(st.cells[c], Some(p) if p.owner == 0 && p.kind == k));
        let taps = mine(Kind::Tap).count();
        let guards: Vec<usize> = mine(Kind::Guard).collect();
        let workers: Vec<usize> = mine(Kind::Worker).collect();
        let enemy_hearth = (0..self.board.len()).find(|&c| matches!(st.cells[c], Some(p) if p.owner == 1 && p.kind == Kind::Hearth));
        let mut out = Vec::new();
        let mut taken = Vec::new();
        let mut ore = st.ore[0];
        let free_veins: Vec<usize> =
            (0..self.board.len()).filter(|&c| self.board.terrain[c] == Terrain::Vein && st.cells[c].is_none()).collect();
        for &w in &workers {
            let build = (0..6u8).find(|&d| self.board.step(w, d as usize).map(|t| free_veins.contains(&t) && !taken.contains(&t)).unwrap_or(false));
            if let (Some(d), true) = (build, ore >= 4 && taps < 6) {
                ore -= 4;
                taken.push(self.board.step(w, d as usize).unwrap());
                out.push((w, Order::Tap(d)));
                continue;
            }
            let dist = self.distances(w);
            let goal = free_veins.iter().copied().filter(|v| !taken.contains(v)).min_by_key(|&v| (dist[v], v));
            if let Some(g) = goal {
                if dist[g] > 1 {
                    let o = self.step_toward(st, w, g, &mut taken);
                    out.push((w, o));
                }
            }
        }
        let march = guards.len() >= 6;
        for &g in &guards {
            let hit = (0..6u8).find(|&d| self.board.step(g, d as usize).map(|t| matches!(st.cells[t], Some(p) if p.owner == 1)).unwrap_or(false));
            if let Some(d) = hit {
                out.push((g, Order::Strike(d)));
            } else if march {
                if let Some(h) = enemy_hearth {
                    let o = self.step_toward(st, g, h, &mut taken);
                    out.push((g, o));
                }
            }
        }
        if let Some(h) = mine(Kind::Hearth).next() {
            let kind = if workers.len() < 4 && taps < 6 { Kind::Worker } else { Kind::Guard };
            if ore >= kind.cost() {
                if let Some(d) = (0..6u8).find(|&d| {
                    self.board.step(h, d as usize).map(|t| self.board.passable(t) && st.cells[t].is_none() && !taken.contains(&t)).unwrap_or(false)
                }) {
                    out.push((h, Order::Spawn(kind, d)));
                }
            }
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
        let ai = veinfront::parse_board(&text).ok().map(Sparring::new);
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
