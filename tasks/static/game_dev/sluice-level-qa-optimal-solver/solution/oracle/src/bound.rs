//! Lower bounds on the moves still needed, and positions that can never be won.
//!
//! Both rest on one relaxation of the rules, chosen so that it allows at least everything the
//! real rules allow from any later position:
//! - other crates are ignored, and a crate on ice may stop on any ice cell of its slide (in
//!   real play another crate or a closed gate can stop it there);
//! - every gate may be open, and every water cell may already be filled, so a crate may come
//!   to rest on it;
//! - the player can reach any side of a crate that is not a wall.
//!
//! Each push is one move, so the fewest relaxed pushes that bring crates onto all targets (one
//! crate per target) is a lower bound on the moves left.

use crate::board::{Board, Key, MAXC, NONE, T_ICE, T_TARGET, T_WALL};

pub const INF: u16 = u16::MAX / 4;

pub struct Bound {
    /// dist[t][cell]: relaxed pushes from cell to target t.
    pub dist: Vec<Vec<u16>>,
}

impl Bound {
    pub fn new(b: &Board) -> Bound {
        // relaxed successors of every cell
        let mut succ: Vec<Vec<u16>> = vec![Vec::new(); b.n];
        for x in 0..b.n {
            if b.tile[x] == T_WALL {
                continue;
            }
            for k in 0..4 {
                let stand = b.nbr[x][k ^ 1];
                if stand == NONE || b.tile[stand as usize] == T_WALL {
                    continue;
                }
                let mut y = b.nbr[x][k];
                while y != NONE && b.tile[y as usize] != T_WALL {
                    succ[x].push(y);
                    if b.tile[y as usize] != T_ICE {
                        break;
                    }
                    y = b.nbr[y as usize][k];
                }
            }
        }
        let mut pred: Vec<Vec<u16>> = vec![Vec::new(); b.n];
        for x in 0..b.n {
            for &y in &succ[x] {
                pred[y as usize].push(x as u16);
            }
        }
        let mut dist = Vec::with_capacity(b.targets.len());
        for &t in &b.targets {
            let mut d = vec![INF; b.n];
            let mut q = vec![t];
            d[t as usize] = 0;
            let mut head = 0;
            while head < q.len() {
                let y = q[head] as usize;
                head += 1;
                for &x in &pred[y] {
                    if d[x as usize] == INF {
                        d[x as usize] = d[y] + 1;
                        q.push(x);
                    }
                }
            }
            dist.push(d);
        }
        Bound { dist }
    }

    /// Crates that can never move again: each is blocked on both axes by walls or by other
    /// such crates. Water, gates and ice never block here, because a crate may sink, a gate may
    /// open and water may be filled.
    pub fn frozen(&self, b: &Board, key: &Key) -> [bool; MAXC] {
        let crates = key.crates();
        let mut out = [false; MAXC];
        let is_crate = |c: u16| crates.binary_search(&c).ok();
        let obstacle = |c: u16| c == NONE || b.tile[c as usize] == T_WALL || is_crate(c).is_some();
        for i in 0..crates.len() {
            let c = crates[i] as usize;
            // a crate with open cells on both sides of each axis can always be pushed later
            let v = obstacle(b.nbr[c][0]) || obstacle(b.nbr[c][1]);
            let h = obstacle(b.nbr[c][2]) || obstacle(b.nbr[c][3]);
            if !(v && h) {
                continue;
            }
            let mut walls = Walls { cells: [NONE; 16], len: 0 };
            if frozen_at(b, crates[i], &is_crate, &mut walls) {
                out[i] = true;
            }
        }
        out
    }

    /// The relaxed lower bound on moves left, or `None` when the position can never be won.
    pub fn estimate(&self, b: &Board, key: &Key, use_frozen: bool, matching: bool) -> Option<u16> {
        let crates = key.crates();
        let nt = b.targets.len();
        let nc = crates.len();
        if nc < nt {
            return None;
        }
        let frozen = if use_frozen { self.frozen(b, key) } else { [false; MAXC] };
        let mut cost = [[INF; MAXC]; MAXC];
        for t in 0..nt {
            let row = &mut cost[t];
            let dt = &self.dist[t];
            let target = b.targets[t];
            for j in 0..nc {
                let c = crates[j];
                row[j] = if frozen[j] {
                    if c == target { 0 } else { INF }
                } else {
                    dt[c as usize]
                };
            }
        }
        if matching {
            let v = assignment(&cost, nt, nc);
            if v >= INF { None } else { Some(v) }
        } else {
            // each target needs its own crate; the nearest crate to each target, summed
            let mut sum = 0u16;
            for row in cost.iter().take(nt) {
                let m = row[..nc].iter().copied().min().unwrap_or(INF);
                if m >= INF {
                    return None;
                }
                sum += m;
            }
            if !feasible(&cost, nt, nc) {
                return None;
            }
            Some(sum)
        }
    }
}

/// Cells treated as walls while a group of crates is checked.
struct Walls {
    cells: [u16; 16],
    len: usize,
}

impl Walls {
    fn contains(&self, c: u16) -> bool {
        self.cells[..self.len].contains(&c)
    }
}

fn frozen_at(b: &Board, c: u16, is_crate: &dyn Fn(u16) -> Option<usize>, walls: &mut Walls) -> bool {
    walls.cells[walls.len] = c;
    walls.len += 1;
    let r = blocked(b, c, 2, is_crate, walls) && blocked(b, c, 0, is_crate, walls);
    walls.len -= 1;
    r
}

/// Whether the crate at `c` can never move along the axis of direction `k` (0 up/down, 2
/// left/right), treating the cells in `walls` as walls.
fn blocked(b: &Board, c: u16, k: usize, is_crate: &dyn Fn(u16) -> Option<usize>, walls: &mut Walls) -> bool {
    for side in [b.nbr[c as usize][k], b.nbr[c as usize][k ^ 1]] {
        if side == NONE || b.tile[side as usize] == T_WALL || walls.contains(side) {
            return true;
        }
    }
    for side in [b.nbr[c as usize][k], b.nbr[c as usize][k ^ 1]] {
        if is_crate(side).is_some() && walls.len < 12 && frozen_at(b, side, is_crate, walls) {
            return true;
        }
    }
    false
}

/// Whether every target can get its own crate at finite cost.
fn feasible(cost: &[[u16; MAXC]; MAXC], nt: usize, nc: usize) -> bool {
    let mut match_c = [usize::MAX; MAXC];
    for t in 0..nt {
        let mut seen = [false; MAXC];
        if !augment(cost, t, nc, &mut seen, &mut match_c) {
            return false;
        }
    }
    true
}

fn augment(cost: &[[u16; MAXC]; MAXC], t: usize, nc: usize, seen: &mut [bool; MAXC], m: &mut [usize; MAXC]) -> bool {
    for j in 0..nc {
        if cost[t][j] < INF && !seen[j] {
            seen[j] = true;
            if m[j] == usize::MAX || augment(cost, m[j], nc, seen, m) {
                m[j] = t;
                return true;
            }
        }
    }
    false
}

/// Minimum-cost assignment of every target (row) to a distinct crate (column), by the
/// Hungarian method; at least INF when no finite assignment exists.
pub fn assignment(cost: &[[u16; MAXC]; MAXC], nt: usize, nc: usize) -> u16 {
    if nt == 0 {
        return 0;
    }
    const BIG: i32 = 1 << 24;
    const W: usize = MAXC + 1;
    let (n, m) = (nt, nc);
    let mut u = [0i32; W];
    let mut v = [0i32; W];
    let mut p = [0usize; W];
    let mut way = [0usize; W];
    for i in 1..=n {
        p[0] = i;
        let mut j0 = 0usize;
        let mut minv = [i32::MAX; W];
        let mut used = [false; W];
        loop {
            used[j0] = true;
            let i0 = p[j0];
            let mut delta = i32::MAX;
            let mut j1 = 0usize;
            let row = &cost[i0 - 1];
            for j in 1..=m {
                if !used[j] {
                    let c = row[j - 1];
                    let c = if c >= INF { BIG } else { c as i32 };
                    let cur = c - u[i0] - v[j];
                    if cur < minv[j] {
                        minv[j] = cur;
                        way[j] = j0;
                    }
                    if minv[j] < delta {
                        delta = minv[j];
                        j1 = j;
                    }
                }
            }
            for j in 0..=m {
                if used[j] {
                    u[p[j]] += delta;
                    v[j] -= delta;
                } else {
                    minv[j] -= delta;
                }
            }
            j0 = j1;
            if p[j0] == 0 {
                break;
            }
        }
        loop {
            let j1 = way[j0];
            p[j0] = p[j1];
            j0 = j1;
            if j0 == 0 {
                break;
            }
        }
    }
    let mut total: u32 = 0;
    for j in 1..=m {
        if p[j] != 0 {
            let c = cost[p[j] - 1][j - 1];
            if c >= INF {
                return INF;
            }
            total += c as u32;
        }
    }
    total.min(INF as u32) as u16
}

/// Whether a crate stands on a target.
pub fn on_target(b: &Board, c: u16) -> bool {
    b.tile[c as usize] == T_TARGET
}
