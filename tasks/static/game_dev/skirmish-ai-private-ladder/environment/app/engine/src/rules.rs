//! The pieces and the resolution of one turn (`docs/RULES.md`, "Resolving a turn").

use crate::board::{Board, Map, Terrain};

/// Owner value of a Wall, which belongs to neither side.
pub const NEUTRAL: u8 = 2;
/// Enemy Guards and Lancers within this many cells of a Hearth wear it down.
pub const SIEGE_REACH: i32 = 3;

#[derive(Clone, Copy, PartialEq, Eq, Debug, PartialOrd, Ord, Hash)]
pub enum Kind {
    Worker,
    Guard,
    Lancer,
    Hearth,
    Tap,
    Wall,
}

impl Kind {
    pub const ALL: [Kind; 6] = [Kind::Worker, Kind::Guard, Kind::Lancer, Kind::Hearth, Kind::Tap, Kind::Wall];
    pub const UNITS: [Kind; 3] = [Kind::Worker, Kind::Guard, Kind::Lancer];

    /// Workers, Guards and Lancers are units: they move. The rest are structures.
    pub fn is_unit(self) -> bool {
        matches!(self, Kind::Worker | Kind::Guard | Kind::Lancer)
    }

    /// Hit points of a new piece of this kind. A Hearth's comes from the map's settings
    /// (`Rules::hearth_hp`); this is the default.
    pub fn max_hp(self) -> i32 {
        match self {
            Kind::Worker => 2,
            Kind::Guard => 5,
            Kind::Lancer => 3,
            Kind::Hearth => 15,
            Kind::Tap => 3,
            Kind::Wall => 4,
        }
    }

    /// Weight decides who enters a cell that movers of both sides try to enter.
    pub fn weight(self) -> i32 {
        match self {
            Kind::Worker => 1,
            Kind::Lancer => 2,
            Kind::Guard => 3,
            _ => 0,
        }
    }

    /// Ore paid to spawn (units) or build (Taps and Walls).
    pub fn cost(self) -> i32 {
        match self {
            Kind::Worker => 3,
            Kind::Guard => 6,
            Kind::Lancer => 5,
            Kind::Tap => 4,
            Kind::Wall => 2,
            Kind::Hearth => 0,
        }
    }

    /// Damage of one strike by this kind (0 for kinds that cannot strike).
    pub fn strike_damage(self) -> i32 {
        match self {
            Kind::Guard => 2,
            Kind::Lancer => 2,
            _ => 0,
        }
    }

    /// Material value (`docs/SIGNOFF.md`): what the blunder book counts.
    pub fn material(self) -> i32 {
        match self {
            Kind::Worker => 2,
            Kind::Guard => 4,
            Kind::Lancer => 4,
            Kind::Tap => 3,
            Kind::Hearth => 50,
            Kind::Wall => 0,
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Kind::Worker => "worker",
            Kind::Guard => "guard",
            Kind::Lancer => "lancer",
            Kind::Hearth => "hearth",
            Kind::Tap => "tap",
            Kind::Wall => "wall",
        }
    }

    pub fn from_name(s: &str) -> Option<Kind> {
        Kind::ALL.iter().copied().find(|k| k.name() == s)
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash)]
pub struct Piece {
    pub kind: Kind,
    /// 0 or 1 for the two sides, `NEUTRAL` for a Wall.
    pub owner: u8,
    pub hp: i32,
}

/// An order for one piece. Directions are 0..6 in the order of `DIRS`.
#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash, PartialOrd, Ord)]
pub enum Order {
    Hold,
    Move(u8),
    Strike(u8),
    Wall(u8),
    Tap(u8),
    Spawn(Kind, u8),
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum EndReason {
    /// A Hearth was destroyed (or both were).
    Hearth,
    /// The map's last turn was played with both Hearths standing: a draw.
    TurnLimit,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Outcome {
    /// The winning side, or None for a draw.
    pub winner: Option<u8>,
    pub reason: EndReason,
}

#[derive(Clone, Debug)]
pub struct State {
    /// The number of the turn about to be played; the first turn is 1.
    pub turn: u32,
    pub ore: [i32; 2],
    /// The piece on each cell, by cell number.
    pub cells: Vec<Option<Piece>>,
    /// Each side's effective orders in the previous turn, by the cell the piece started on.
    pub last: [Vec<(usize, Order)>; 2],
    pub outcome: Option<Outcome>,
}

/// Material of one side: the sum of `Kind::material` over its pieces.
pub fn material(state: &State, side: u8) -> i32 {
    state.cells.iter().flatten().filter(|p| p.owner == side).map(|p| p.kind.material()).sum()
}

/// Material of `side` minus material of the other side.
pub fn material_diff(state: &State, side: u8) -> i32 {
    material(state, side) - material(state, 1 - side)
}

impl State {
    /// The position before turn 1: each side's Hearth and two Workers on the first two
    /// passable neighbours of its Hearth (in direction order for seat 0, mirrored for seat 1).
    pub fn new(map: &Map) -> State {
        let b = &map.board;
        let rules = b.rules;
        let mut cells = vec![None; b.len()];
        let h0 = map.hearths[0];
        cells[h0] = Some(Piece { kind: Kind::Hearth, owner: 0, hp: rules.hearth_hp });
        cells[map.hearths[1]] = Some(Piece { kind: Kind::Hearth, owner: 1, hp: rules.hearth_hp });
        let mut placed = 0;
        for d in 0..6 {
            if placed == 2 {
                break;
            }
            if let Some(c) = b.step(h0, d) {
                if b.passable(c) && cells[c].is_none() && cells[b.mirror(c)].is_none() {
                    cells[c] = Some(Piece { kind: Kind::Worker, owner: 0, hp: 2 });
                    cells[b.mirror(c)] = Some(Piece { kind: Kind::Worker, owner: 1, hp: 2 });
                    placed += 1;
                }
            }
        }
        State { turn: 1, ore: [rules.start_ore, rules.start_ore], cells, last: [Vec::new(), Vec::new()], outcome: None }
    }

    /// Number of units `side` has.
    pub fn units(&self, side: u8) -> i32 {
        self.cells.iter().flatten().filter(|p| p.owner == side && p.kind.is_unit()).count() as i32
    }

    /// Number of Taps `side` owns.
    pub fn taps(&self, side: u8) -> i32 {
        self.cells.iter().flatten().filter(|p| p.owner == side && p.kind == Kind::Tap).count() as i32
    }

    /// The units `side` may have now: the map's supply plus two for each Tap it owns.
    pub fn supply(&self, board: &Board, side: u8) -> i32 {
        board.rules.supply_with(self.taps(side))
    }

    /// Whether the piece on `c` (a Tap or a Hearth) has at least the map's capture count of enemy
    /// units next to it and no unit of its own player.
    pub fn surrounded(&self, board: &Board, c: usize) -> bool {
        let Some(p) = self.cells[c] else { return false };
        if p.owner > 1 {
            return false;
        }
        let mut count = [0; 2];
        for d in 0..6 {
            if let Some(t) = board.step(c, d) {
                if let Some(q) = self.cells[t] {
                    if q.kind.is_unit() && q.owner <= 1 {
                        count[q.owner as usize] += 1;
                    }
                }
            }
        }
        let own = p.owner as usize;
        count[1 - own] >= board.rules.capture && count[own] == 0
    }

    /// Whether the unit on `c` starts the turn pinned: two or more enemy units next to it.
    pub fn pinned(&self, board: &Board, c: usize) -> bool {
        let Some(p) = self.cells[c] else { return false };
        if !p.kind.is_unit() || p.owner > 1 {
            return false;
        }
        let mut n = 0;
        for d in 0..6 {
            if let Some(t) = board.step(c, d) {
                if let Some(q) = self.cells[t] {
                    if q.kind.is_unit() && q.owner == 1 - p.owner {
                        n += 1;
                    }
                }
            }
        }
        n >= 2
    }

    /// Validates one side's order list (rules, "Orders"). Returns the effective orders that are
    /// not Hold, in list order, and the ore they spend. Only the first order naming a piece is
    /// read; an illegal or unaffordable order leaves the piece holding; a pinned unit's Move
    /// becomes Hold.
    pub fn validate(&self, board: &Board, side: u8, list: &[(usize, Order)]) -> (Vec<(usize, Order)>, i32) {
        let n = board.len();
        let mut seen = vec![false; n];
        let mut ore = self.ore[side as usize];
        let mut units = self.units(side);
        let supply = self.supply(board, side);
        let mut out = Vec::new();
        for &(c, o) in list {
            if c >= n || seen[c] {
                continue;
            }
            let p = match self.cells[c] {
                Some(p) if p.owner == side => p,
                _ => continue,
            };
            seen[c] = true;
            let target = |d: u8| if d < 6 { board.step(c, d as usize) } else { None };
            let eff = match (p.kind, o) {
                (_, Order::Hold) => None,
                (k, Order::Move(d)) if k.is_unit() => match target(d) {
                    Some(t) if board.passable(t) => {
                        if self.pinned(board, c) {
                            None
                        } else {
                            Some(Order::Move(d))
                        }
                    }
                    _ => None,
                },
                (Kind::Guard | Kind::Lancer, Order::Strike(d)) if d < 6 => Some(Order::Strike(d)),
                (Kind::Worker, Order::Wall(d)) => match target(d) {
                    Some(t) if board.passable(t) && ore >= Kind::Wall.cost() => {
                        ore -= Kind::Wall.cost();
                        Some(Order::Wall(d))
                    }
                    _ => None,
                },
                (Kind::Worker, Order::Tap(d)) => match target(d) {
                    Some(t) if board.terrain[t] == Terrain::Vein && ore >= Kind::Tap.cost() => {
                        ore -= Kind::Tap.cost();
                        Some(Order::Tap(d))
                    }
                    _ => None,
                },
                (Kind::Hearth | Kind::Tap, Order::Spawn(k, d)) if k.is_unit() => match target(d) {
                    Some(t) if board.passable(t) && ore >= k.cost() && units < supply => {
                        ore -= k.cost();
                        units += 1;
                        Some(Order::Spawn(k, d))
                    }
                    _ => None,
                },
                _ => None,
            };
            if let Some(e) = eff {
                out.push((c, e));
            }
        }
        (out, self.ore[side as usize] - ore)
    }

    /// Every order the piece on `c` could be given that would pass validation on its own
    /// (Hold first). Orders that cost more ore than its side has are left out.
    pub fn candidate_orders(&self, board: &Board, c: usize) -> Vec<Order> {
        let mut v = vec![Order::Hold];
        let Some(p) = self.cells[c] else { return v };
        if p.owner > 1 {
            return v;
        }
        let ore = self.ore[p.owner as usize];
        let pinned = self.pinned(board, c);
        for d in 0..6u8 {
            let t = board.step(c, d as usize);
            match p.kind {
                Kind::Worker | Kind::Guard | Kind::Lancer => {
                    if let Some(t) = t {
                        if board.passable(t) && !pinned {
                            v.push(Order::Move(d));
                        }
                    }
                }
                _ => {}
            }
        }
        if matches!(p.kind, Kind::Guard | Kind::Lancer) {
            for d in 0..6u8 {
                v.push(Order::Strike(d));
            }
        }
        if p.kind == Kind::Worker {
            for d in 0..6u8 {
                if let Some(t) = board.step(c, d as usize) {
                    if board.passable(t) && ore >= Kind::Wall.cost() {
                        v.push(Order::Wall(d));
                    }
                    if board.terrain[t] == Terrain::Vein && ore >= Kind::Tap.cost() {
                        v.push(Order::Tap(d));
                    }
                }
            }
        }
        if matches!(p.kind, Kind::Hearth | Kind::Tap) && self.units(p.owner) < self.supply(board, p.owner) {
            for k in Kind::UNITS {
                if ore < k.cost() {
                    continue;
                }
                for d in 0..6u8 {
                    if let Some(t) = board.step(c, d as usize) {
                        if board.passable(t) {
                            v.push(Order::Spawn(k, d));
                        }
                    }
                }
            }
        }
        v
    }

    /// Plays one turn with both sides' order lists. Returns the effective orders of each side
    /// (also kept in `last`). The game must not be over.
    pub fn step(&mut self, board: &Board, orders: [&[(usize, Order)]; 2]) -> [Vec<(usize, Order)>; 2] {
        assert!(self.outcome.is_none(), "the game is over");
        let n = board.len();
        let rules = board.rules;
        let had = [0u8, 1].map(|s| self.cells.iter().flatten().any(|p| p.kind == Kind::Hearth && p.owner == s));
        let (e0, s0) = self.validate(board, 0, orders[0]);
        let (e1, s1) = self.validate(board, 1, orders[1]);
        self.ore[0] -= s0;
        self.ore[1] -= s1;
        let eff = [e0, e1];
        let mut ord = vec![Order::Hold; n];
        for list in &eff {
            for &(c, o) in list {
                ord[c] = o;
            }
        }
        let owner = |c: usize| self.cells[c].map(|p| p.owner).unwrap_or(NEUTRAL);
        let weight = |c: usize| self.cells[c].map(|p| p.kind.weight()).unwrap_or(0);
        let mut dmg = vec![0i32; n];

        // 2. Movement. A move into a cell holding a structure bounces at once.
        let mut target = vec![usize::MAX; n];
        let mut movers = Vec::new();
        for c in 0..n {
            if let Order::Move(d) = ord[c] {
                let t = board.step(c, d as usize).expect("validated");
                if matches!(self.cells[t], Some(p) if !p.kind.is_unit()) {
                    continue;
                }
                target[c] = t;
                movers.push(c);
            }
        }
        let mut cand = vec![false; n];
        for &c in &movers {
            cand[c] = true;
        }
        // Enemy head-on swaps: both stay, each takes 1 clash damage.
        for &c in &movers {
            let t = target[c];
            if cand[c] && target[t] == c && cand[t] && owner(c) != owner(t) {
                cand[c] = false;
                cand[t] = false;
                dmg[c] += 1;
                dmg[t] += 1;
            }
        }
        // Several movers into one cell.
        let mut into: Vec<Vec<usize>> = vec![Vec::new(); n];
        for &c in &movers {
            if cand[c] {
                into[target[c]].push(c);
            }
        }
        for group in into.iter().filter(|g| g.len() >= 2) {
            let first = owner(group[0]);
            if group.iter().all(|&c| owner(c) == first) {
                for &c in group {
                    cand[c] = false;
                }
                continue;
            }
            let top = group.iter().map(|&c| weight(c)).max().unwrap();
            let heaviest: Vec<usize> = group.iter().copied().filter(|&c| weight(c) == top).collect();
            if heaviest.len() == 1 {
                let w = heaviest[0];
                for &c in group {
                    if c != w {
                        cand[c] = false;
                        if owner(c) != owner(w) {
                            dmg[c] += 1;
                        }
                    }
                }
            } else {
                for &c in group {
                    cand[c] = false;
                }
            }
        }
        // A move into a cell whose occupant stays bounces; bounces cascade.
        loop {
            let mut changed = false;
            for &c in &movers {
                if cand[c] && self.cells[target[c]].is_some() && !cand[target[c]] {
                    cand[c] = false;
                    changed = true;
                }
            }
            if !changed {
                break;
            }
        }
        let mut cells = self.cells.clone();
        for &c in &movers {
            if cand[c] {
                cells[c] = None;
            }
        }
        for &c in &movers {
            if cand[c] {
                cells[target[c]] = self.cells[c];
            }
        }

        // 3. Strikes, on the cells as they stand after movement.
        let braced = |t: usize| -> bool {
            matches!(self.cells[t], Some(p) if p.kind == Kind::Guard) && ord[t] == Order::Hold
        };
        for c in 0..n {
            if let Order::Strike(d) = ord[c] {
                let kind = self.cells[c].expect("validated").kind;
                let d = d as usize;
                let hit = match kind {
                    Kind::Guard => board.step(c, d).filter(|&t| cells[t].is_some()),
                    Kind::Lancer => match board.step(c, d) {
                        Some(t1) if board.passable(t1) => {
                            if cells[t1].is_some() {
                                Some(t1)
                            } else {
                                board.step(t1, d).filter(|&t2| cells[t2].is_some())
                            }
                        }
                        _ => None,
                    },
                    _ => None,
                };
                if let Some(t) = hit {
                    dmg[t] += (kind.strike_damage() - if braced(t) { 1 } else { 0 }).max(0);
                }
            }
        }
        // Siege: a Hearth takes 1 damage for each enemy Guard or Lancer within SIEGE_REACH (3)
        // cells of it, after movement.
        for h in 0..n {
            let Some(hp) = cells[h] else { continue };
            if hp.kind != Kind::Hearth || hp.owner > 1 {
                continue;
            }
            let (q, r) = board.coords[h];
            for dq in -SIEGE_REACH..=SIEGE_REACH {
                for dr in -SIEGE_REACH..=SIEGE_REACH {
                    if (dq + dr).abs() > SIEGE_REACH || (dq == 0 && dr == 0) {
                        continue;
                    }
                    if let Some(c) = board.index(q + dq, r + dr) {
                        if matches!(cells[c], Some(u) if matches!(u.kind, Kind::Guard | Kind::Lancer) && u.owner == 1 - hp.owner) {
                            dmg[h] += 1;
                        }
                    }
                }
            }
        }

        // 4. Removals.
        for c in 0..n {
            if dmg[c] > 0 {
                if let Some(mut p) = cells[c] {
                    p.hp -= dmg[c];
                    cells[c] = if p.hp <= 0 { None } else { Some(p) };
                }
            }
        }

        // 5. Builds and spawns, by actors that are still on the board.
        let mut wants: Vec<(usize, u8, Kind)> = Vec::new();
        for (side, list) in eff.iter().enumerate() {
            for &(c, o) in list {
                let made = match o {
                    Order::Wall(d) => Some((d, Kind::Wall)),
                    Order::Tap(d) => Some((d, Kind::Tap)),
                    Order::Spawn(k, d) => Some((d, k)),
                    _ => None,
                };
                if let Some((d, k)) = made {
                    if cells[c].is_some() {
                        wants.push((board.step(c, d as usize).expect("validated"), side as u8, k));
                    }
                }
            }
        }
        let mut done = vec![false; wants.len()];
        for i in 0..wants.len() {
            if done[i] {
                continue;
            }
            let t = wants[i].0;
            let same: Vec<usize> = (i..wants.len()).filter(|&j| wants[j].0 == t).collect();
            for &j in &same {
                done[j] = true;
            }
            let contested = same.iter().any(|&j| wants[j].1 != wants[i].1);
            if contested || cells[t].is_some() {
                continue;
            }
            let (_, side, k) = wants[i];
            let owner = if k == Kind::Wall { NEUTRAL } else { side };
            cells[t] = Some(Piece { kind: k, owner, hp: k.max_hp() });
        }

        // 6. Captures: a surrounded Tap changes player.
        self.cells = cells;
        let flips: Vec<usize> =
            (0..n).filter(|&c| matches!(self.cells[c], Some(p) if p.kind == Kind::Tap) && self.surrounded(board, c)).collect();
        for c in flips {
            if let Some(p) = self.cells[c].as_mut() {
                p.owner = 1 - p.owner;
            }
        }

        // 7. Income: a standing Hearth pays unless it is surrounded; each Tap pays.
        for side in 0..2u8 {
            let hearth = (0..n).find(|&c| matches!(self.cells[c], Some(p) if p.kind == Kind::Hearth && p.owner == side));
            let pays = hearth.is_some_and(|c| !self.surrounded(board, c));
            self.ore[side as usize] += if pays { rules.hearth_income } else { 0 } + rules.tap_income * self.taps(side);
        }

        // 8. End of the game: a Hearth removed this turn ends it; so does the map's last turn,
        // which is a draw.
        let alive = [0u8, 1].map(|s| self.cells.iter().flatten().any(|p| p.kind == Kind::Hearth && p.owner == s));
        let lost = [had[0] && !alive[0], had[1] && !alive[1]];
        if lost[0] || lost[1] {
            let winner = match lost {
                [false, true] => Some(0),
                [true, false] => Some(1),
                _ => None,
            };
            self.outcome = Some(Outcome { winner, reason: EndReason::Hearth });
        } else if self.turn >= rules.turns {
            self.outcome = Some(Outcome { winner: None, reason: EndReason::TurnLimit });
        }
        self.turn += 1;
        self.last = eff.clone();
        eff
    }
}
