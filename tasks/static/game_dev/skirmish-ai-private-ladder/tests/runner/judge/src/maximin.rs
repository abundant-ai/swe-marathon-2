//! Exact maximin values of review positions (SIGNOFF.md, "What a review turn asks for").
//!
//! V0(s) is side 0's material minus side 1's. For k >= 1, Vk(s) is the largest, over side 0's
//! order lists a, of the smallest, over side 1's order lists b, of V(k-1) after the turn is
//! played with a and b; a finished game keeps its final material. Order lists are compared after
//! validation, so each side's lists are enumerated once per distinct effective list.
//!
//! The search is alpha-beta over the two nested choices with a transposition table keyed by the
//! position and the remaining horizon. Values are exact inside the window they are asked for.

use std::collections::HashMap;
use veinfront::{material_diff, Board, Order, State};

/// Most distinct effective order lists enumerated for one side in one position.
pub const JOINT_LIMIT: usize = 20_000;

type List = Vec<(usize, Order)>;

/// Every distinct validated order list of `side` in `st`, or None past the limit.
pub fn joint_orders(board: &Board, st: &State, side: u8) -> Option<Vec<List>> {
    let pieces: Vec<usize> = (0..board.len()).filter(|&c| matches!(st.cells[c], Some(p) if p.owner == side)).collect();
    let opts: Vec<Vec<Order>> = pieces.iter().map(|&c| st.candidate_orders(board, c)).collect();
    let mut total: usize = 1;
    for o in &opts {
        total = total.checked_mul(o.len())?;
        if total > JOINT_LIMIT * 8 {
            return None;
        }
    }
    let mut seen: HashMap<List, ()> = HashMap::new();
    let mut out = Vec::new();
    let mut idx = vec![0usize; pieces.len()];
    loop {
        let list: List = pieces.iter().enumerate().map(|(i, &c)| (c, opts[i][idx[i]])).collect();
        let eff = st.validate(board, side, &list).0;
        if seen.insert(eff.clone(), ()).is_none() {
            out.push(eff);
            if out.len() > JOINT_LIMIT {
                return None;
            }
        }
        let mut k = 0;
        loop {
            if k == idx.len() {
                return Some(out);
            }
            idx[k] += 1;
            if idx[k] < opts[k].len() {
                break;
            }
            idx[k] = 0;
            k += 1;
        }
    }
}

#[derive(Clone, Copy)]
enum Bound {
    Exact,
    Lower,
    Upper,
}

/// A searcher over one board, with its own table and a cap on turn resolutions.
pub struct Searcher<'a> {
    board: &'a Board,
    table: HashMap<(Vec<u64>, u32), (i32, Bound)>,
    pub steps: u64,
    pub step_limit: u64,
}

fn key(st: &State) -> Vec<u64> {
    let mut k = Vec::with_capacity(st.cells.len() / 4 + 2);
    k.push(((st.ore[0] as u64) << 32) | (st.ore[1] as u32 as u64));
    k.push(st.turn as u64);
    for (c, p) in st.cells.iter().enumerate() {
        if let Some(p) = p {
            k.push(((c as u64) << 24) | ((p.kind as u64) << 16) | ((p.owner as u64) << 8) | (p.hp.clamp(0, 255) as u64));
        }
    }
    k
}

impl<'a> Searcher<'a> {
    pub fn new(board: &'a Board, step_limit: u64) -> Searcher<'a> {
        Searcher { board, table: HashMap::new(), steps: 0, step_limit }
    }

    fn after(&mut self, st: &State, a: &[(usize, Order)], b: &[(usize, Order)]) -> Option<State> {
        self.steps += 1;
        if self.steps > self.step_limit {
            return None;
        }
        let mut s = st.clone();
        s.step(self.board, [a, b]);
        Some(s)
    }

    /// Vk(st), exact when it lies strictly inside (alpha, beta); otherwise a bound on the
    /// side the window was cut. None when the step limit is reached.
    pub fn value(&mut self, st: &State, k: u32, mut alpha: i32, mut beta: i32) -> Option<i32> {
        if k == 0 || st.outcome.is_some() {
            return Some(material_diff(st, 0));
        }
        let tk = (key(st), k);
        if let Some(&(v, b)) = self.table.get(&tk) {
            match b {
                Bound::Exact => return Some(v),
                Bound::Lower if v >= beta => return Some(v),
                Bound::Upper if v <= alpha => return Some(v),
                Bound::Lower => alpha = alpha.max(v),
                Bound::Upper => beta = beta.min(v),
            }
            if alpha >= beta {
                return Some(v);
            }
        }
        let (a0, b0) = (alpha, beta);
        let mine = joint_orders(self.board, st, 0)?;
        let theirs = joint_orders(self.board, st, 1)?;
        let mut best = i32::MIN;
        for a in &mine {
            let w = self.worst(st, a, &theirs, k, alpha.max(best), beta)?;
            if w > best {
                best = w;
            }
            if best >= beta {
                break;
            }
        }
        let bound = if best <= a0 {
            Bound::Upper
        } else if best >= b0 {
            Bound::Lower
        } else {
            Bound::Exact
        };
        self.table.insert(tk, (best, bound));
        Some(best)
    }

    /// min over b of V(k-1) after (a, b), cut off once it is at most `alpha`.
    fn worst(&mut self, st: &State, a: &[(usize, Order)], theirs: &[List], k: u32, alpha: i32, beta: i32) -> Option<i32> {
        let mut w = i32::MAX;
        for b in theirs {
            let s = self.after(st, a, b)?;
            let v = self.value(&s, k - 1, alpha, w.min(beta))?;
            if v < w {
                w = v;
            }
            if w <= alpha {
                break;
            }
        }
        Some(w)
    }

    /// Whether the guarantee of `a` at horizon k is at least `v` (a null-window search).
    pub fn at_least(&mut self, st: &State, a: &[(usize, Order)], k: u32, v: i32) -> Option<bool> {
        let theirs = joint_orders(self.board, st, 1)?;
        Some(self.worst(st, a, &theirs, k, v - 1, v)? >= v)
    }
}
