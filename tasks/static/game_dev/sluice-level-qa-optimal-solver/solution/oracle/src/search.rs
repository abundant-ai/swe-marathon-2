//! Best-first search over positions after each push. An edge is the shortest walk to a push
//! position plus the push itself, so its cost is the walk's length plus one, and the cheapest
//! path to a won position is a plan with the fewest moves.

use crate::board::{Board, Forbid, Key, PushMove, Scratch, DIRS};
use crate::bound::Bound;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Guide {
    /// Uniform cost (no bound).
    None,
    /// Sum over targets of the nearest crate's relaxed pushes.
    Nearest,
    /// Minimum-cost assignment of crates to targets.
    Matching,
}

#[derive(Clone, Debug)]
pub struct Options {
    pub guide: Guide,
    /// Drop positions whose relaxed assignment is impossible.
    pub prune: bool,
    /// Count crates that can never move again.
    pub frozen: bool,
    /// Stop after expanding this many positions.
    pub max_expansions: u64,
    /// Stop after storing this many positions.
    pub max_positions: usize,
    /// Keep going after the first won position, to count every reachable position.
    pub exhaust: bool,
    /// Weight on the bound: 1 finds a plan with the fewest moves; more finds some plan sooner.
    /// Either way a search that ends without a plan has seen every position it could not rule
    /// out, so it proves there is none.
    pub weight: u16,
}

pub enum Outcome {
    Solved { moves: u32, plan: Vec<u8> },
    Unsolvable,
    GaveUp,
}

pub struct Stats {
    pub expanded: u64,
    pub stored: usize,
}

struct Rec {
    key: Key,
    g: u32,
    parent: u32,
    stand: u16,
    dir: u8,
    h: u16,
}

struct Table {
    slots: Vec<u32>,
    mask: usize,
    len: usize,
}

impl Table {
    fn new() -> Table {
        Table { slots: vec![0; 1 << 16], mask: (1 << 16) - 1, len: 0 }
    }

    fn find(&self, recs: &[Rec], key: &Key, h: u64) -> Result<usize, usize> {
        let mut i = (h as usize) & self.mask;
        loop {
            let s = self.slots[i];
            if s == 0 {
                return Err(i);
            }
            if recs[(s - 1) as usize].key == *key {
                return Ok((s - 1) as usize);
            }
            i = (i + 1) & self.mask;
        }
    }

    fn insert_at(&mut self, slot: usize, idx: usize, recs: &[Rec]) {
        self.slots[slot] = idx as u32 + 1;
        self.len += 1;
        if self.len * 2 > self.slots.len() {
            let mut bigger = Table { slots: vec![0; self.slots.len() * 2], mask: self.slots.len() * 2 - 1, len: 0 };
            for &s in &self.slots {
                if s != 0 {
                    let k = &recs[(s - 1) as usize].key;
                    if let Err(j) = bigger.find(recs, k, k.hash()) {
                        bigger.slots[j] = s;
                        bigger.len += 1;
                    }
                }
            }
            *self = bigger;
        }
    }
}

pub struct Search<'a> {
    pub board: &'a Board,
    pub bound: &'a Bound,
    pub forbid: Forbid,
    pub opts: Options,
    pub stats: Stats,
}

impl<'a> Search<'a> {
    pub fn new(board: &'a Board, bound: &'a Bound, forbid: Forbid, opts: Options) -> Search<'a> {
        Search { board, bound, forbid, opts, stats: Stats { expanded: 0, stored: 0 } }
    }

    fn guide(&self, key: &Key) -> Option<u16> {
        let need = self.opts.prune || self.opts.guide != Guide::None;
        if !need {
            return Some(0);
        }
        let est = self.bound.estimate(self.board, key, self.opts.frozen, self.opts.guide == Guide::Matching)?;
        Some(if self.opts.guide == Guide::None { 0 } else { est })
    }

    pub fn run(&mut self) -> Outcome {
        let b = self.board;
        if b.start_breaks(&self.forbid) {
            return Outcome::Unsolvable;
        }
        let mut recs: Vec<Rec> = Vec::new();
        let mut table = Table::new();
        let mut queue = Queue { by_f: Vec::new() };
        let start = b.start;
        let wt = self.opts.weight.max(1) as usize;
        let h0 = match self.guide(&start) {
            Some(h) => h,
            None => {
                return if b.is_won(&start) { Outcome::Solved { moves: 0, plan: Vec::new() } } else { Outcome::Unsolvable };
            }
        };
        let slot = table.find(&recs, &start, start.hash()).unwrap_err();
        recs.push(Rec { key: start, g: 0, parent: u32::MAX, stand: 0, dir: 0, h: h0 });
        table.insert_at(slot, 0, &recs);
        queue.push(wt * h0 as usize, h0, 0);
        let mut scratch = Scratch::new(b.n);
        let mut moves: Vec<PushMove> = Vec::new();
        let mut best: Option<usize> = None;
        let mut f = 0usize;
        loop {
            while f < queue.by_f.len() && queue.by_f[f].iter().all(|v| v.is_empty()) {
                f += 1;
            }
            if f >= queue.by_f.len() {
                break;
            }
            if let Some(gi) = best {
                if !self.opts.exhaust && f >= recs[gi].g as usize {
                    break;
                }
            }
            let idx = queue.pop(f) as usize;
            let (key, g, h) = (recs[idx].key, recs[idx].g, recs[idx].h);
            if g as usize + wt * h as usize != f {
                continue; // a stale entry: this position was reached more cheaply later
            }
            if b.is_won(&key) {
                if best.map_or(true, |bi| g < recs[bi].g) {
                    best = Some(idx);
                }
                if !self.opts.exhaust {
                    break;
                }
                continue;
            }
            if self.stats.expanded >= self.opts.max_expansions || recs.len() >= self.opts.max_positions {
                self.stats.stored = recs.len();
                return Outcome::GaveUp;
            }
            self.stats.expanded += 1;
            b.pushes(&key, &self.forbid, &mut scratch, &mut moves);
            for mv in moves.iter() {
                let ng = g + mv.walk as u32 + 1;
                let hv = mv.next.hash();
                match table.find(&recs, &mv.next, hv) {
                    Ok(j) => {
                        if ng < recs[j].g && recs[j].h != DEAD {
                            recs[j].g = ng;
                            recs[j].parent = idx as u32;
                            recs[j].stand = mv.stand;
                            recs[j].dir = mv.dir;
                            let nf = ng as usize + wt * recs[j].h as usize;
                            queue.push(nf, recs[j].h, j as u32);
                            f = f.min(nf);
                        }
                    }
                    Err(slot) => {
                        // a position that can never be won is kept, marked, so it is judged once
                        let hn = self.guide(&mv.next).unwrap_or(DEAD);
                        let j = recs.len();
                        recs.push(Rec { key: mv.next, g: ng, parent: idx as u32, stand: mv.stand, dir: mv.dir, h: hn });
                        table.insert_at(slot, j, &recs);
                        if hn == DEAD {
                            continue;
                        }
                        let nf = ng as usize + wt * hn as usize;
                        queue.push(nf, hn, j as u32);
                        f = f.min(nf);
                    }
                }
            }
        }
        self.stats.stored = recs.len();
        match best {
            Some(gi) => {
                let plan = self.plan(&recs, gi);
                Outcome::Solved { moves: recs[gi].g, plan }
            }
            None => Outcome::Unsolvable,
        }
    }

    fn plan(&self, recs: &[Rec], last: usize) -> Vec<u8> {
        let b = self.board;
        let mut chain = Vec::new();
        let mut cur = last;
        while recs[cur].parent != u32::MAX {
            chain.push(cur);
            cur = recs[cur].parent as usize;
        }
        chain.reverse();
        let mut scratch = Scratch::new(b.n);
        let mut out = Vec::new();
        for &i in &chain {
            let parent = &recs[recs[i].parent as usize].key;
            let occ = b.occupancy(parent);
            b.walk(parent, &occ, &self.forbid, &mut scratch);
            out.extend(b.path_to(&scratch, recs[i].stand as usize));
            out.push(DIRS[recs[i].dir as usize].2);
        }
        out
    }

    /// Positions stored so far (for reports of effort).
    pub fn stored(&self) -> usize {
        self.stats.stored
    }
}

const DEAD: u16 = u16::MAX;

/// Open positions by f = g + h, and within one f by h: among equal f the deepest position (the
/// smallest h) comes out first, and among those the newest.
struct Queue {
    by_f: Vec<Vec<Vec<u32>>>,
}

impl Queue {
    fn push(&mut self, f: usize, h: u16, idx: u32) {
        if f >= self.by_f.len() {
            self.by_f.resize_with(f + 1, Vec::new);
        }
        let row = &mut self.by_f[f];
        let h = h as usize;
        if h >= row.len() {
            row.resize_with(h + 1, Vec::new);
        }
        row[h].push(idx);
    }

    fn pop(&mut self, f: usize) -> u32 {
        for v in self.by_f[f].iter_mut() {
            if let Some(x) = v.pop() {
                return x;
            }
        }
        unreachable!("pop from an empty f")
    }
}
