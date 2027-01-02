//! The hex board: axial coordinates (q, r), a hexagon of cells within `radius` of the centre.
//!
//! Cell (q, r) is on the board when max(|q|, |r|, |q + r|) <= radius. Cells are numbered row by
//! row (r from -radius to radius, q increasing within a row); every function here works on
//! those numbers. The six directions, in order, are e, ne, nw, w, sw, se.

/// Axial steps of the six directions e, ne, nw, w, sw, se.
pub const DIRS: [(i32, i32); 6] = [(1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1)];
/// Names of the six directions, in the order of `DIRS`.
pub const DIR_NAMES: [&str; 6] = ["e", "ne", "nw", "w", "sw", "se"];

#[derive(Clone, Copy, PartialEq, Eq, Debug, Hash)]
pub enum Terrain {
    Open,
    Rock,
    Vein,
}

/// Hex distance between two axial coordinates.
pub fn hex_distance(a: (i32, i32), b: (i32, i32)) -> i32 {
    let dq = a.0 - b.0;
    let dr = a.1 - b.1;
    (dq.abs() + dr.abs() + (dq + dr).abs()) / 2
}

/// The rule settings of one map (`docs/RULES.md`, "Map settings"). Every map states all of
/// them; the defaults are the settings of a map that states none.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Rules {
    /// The last turn of a game.
    pub turns: u32,
    /// Ore each side holds before the first turn.
    pub start_ore: i32,
    /// Ore a standing Hearth pays its owner each turn.
    pub hearth_income: i32,
    /// Ore each Tap pays its owner each turn.
    pub tap_income: i32,
    /// Hit points of a Hearth at the start.
    pub hearth_hp: i32,
    /// Units (Workers, Guards and Lancers) a side may have with no Tap; each Tap it owns adds
    /// `SUPPLY_PER_TAP`, up to `SUPPLY_MAX`.
    pub supply: i32,
    /// Enemy units next to a Tap, with none of its own player's, that capture it (and that stop a
    /// Hearth's income).
    pub capture: i32,
}

impl Rules {
    pub const DEFAULT: Rules =
        Rules { turns: 150, start_ore: 6, hearth_income: 2, tap_income: 1, hearth_hp: 15, supply: 12, capture: 2 };
    /// Units each owned Tap adds to a side's supply.
    pub const SUPPLY_PER_TAP: i32 = 2;
    /// The most units a side may ever have.
    pub const SUPPLY_MAX: i32 = 40;

    /// The units a side owning `taps` Taps may have.
    pub fn supply_with(&self, taps: i32) -> i32 {
        (self.supply + Rules::SUPPLY_PER_TAP * taps).min(Rules::SUPPLY_MAX)
    }

    /// Names, in the order map and board texts list them, with the allowed range of each.
    pub const NAMES: [(&'static str, i32, i32); 7] = [
        ("turns", 120, 200),
        ("start-ore", 4, 12),
        ("hearth-income", 1, 3),
        ("tap-income", 1, 2),
        ("hearth-hp", 12, 20),
        ("supply", 8, 16),
        ("capture", 2, 3),
    ];

    pub fn get(&self, name: &str) -> Option<i32> {
        Some(match name {
            "turns" => self.turns as i32,
            "start-ore" => self.start_ore,
            "hearth-income" => self.hearth_income,
            "tap-income" => self.tap_income,
            "hearth-hp" => self.hearth_hp,
            "supply" => self.supply,
            "capture" => self.capture,
            _ => return None,
        })
    }

    /// Sets one setting by name; an unknown name or a value out of its range is an error.
    pub fn set(&mut self, name: &str, value: i32) -> Result<(), String> {
        let &(_, lo, hi) = Rules::NAMES.iter().find(|n| n.0 == name).ok_or(format!("unknown rule {name}"))?;
        if !(lo..=hi).contains(&value) {
            return Err(format!("rule {name} {value} out of range {lo}..{hi}"));
        }
        match name {
            "turns" => self.turns = value as u32,
            "start-ore" => self.start_ore = value,
            "hearth-income" => self.hearth_income = value,
            "tap-income" => self.tap_income = value,
            "hearth-hp" => self.hearth_hp = value,
            "supply" => self.supply = value,
            _ => self.capture = value,
        }
        Ok(())
    }
}

impl Default for Rules {
    fn default() -> Rules {
        Rules::DEFAULT
    }
}

#[derive(Clone, Debug)]
pub struct Board {
    pub radius: i32,
    /// The map's rule settings.
    pub rules: Rules,
    /// Axial coordinates of each cell, by cell number.
    pub coords: Vec<(i32, i32)>,
    /// Terrain of each cell, by cell number.
    pub terrain: Vec<Terrain>,
    /// Neighbour of each cell in each direction, or -1 off the board.
    pub nbr: Vec<[i32; 6]>,
    lookup: Vec<i32>,
}

impl Board {
    /// A board of the given radius with every cell open.
    pub fn new(radius: i32) -> Board {
        assert!((1..=40).contains(&radius), "radius out of range");
        let side = (2 * radius + 1) as usize;
        let mut lookup = vec![-1i32; side * side];
        let mut coords = Vec::new();
        for r in -radius..=radius {
            for q in -radius..=radius {
                if (q + r).abs() <= radius {
                    lookup[((r + radius) as usize) * side + (q + radius) as usize] = coords.len() as i32;
                    coords.push((q, r));
                }
            }
        }
        let n = coords.len();
        let mut b = Board { radius, rules: Rules::DEFAULT, coords, terrain: vec![Terrain::Open; n], nbr: vec![[-1; 6]; n], lookup };
        for c in 0..n {
            let (q, r) = b.coords[c];
            for (d, (dq, dr)) in DIRS.iter().enumerate() {
                b.nbr[c][d] = b.index(q + dq, r + dr).map(|x| x as i32).unwrap_or(-1);
            }
        }
        b
    }

    /// Number of cells.
    pub fn len(&self) -> usize {
        self.coords.len()
    }

    pub fn is_empty(&self) -> bool {
        self.coords.is_empty()
    }

    /// Cell number of (q, r), if it is on the board.
    pub fn index(&self, q: i32, r: i32) -> Option<usize> {
        let rad = self.radius;
        if q.abs() > rad || r.abs() > rad || (q + r).abs() > rad {
            return None;
        }
        let side = (2 * rad + 1) as usize;
        let v = self.lookup[((r + rad) as usize) * side + (q + rad) as usize];
        if v < 0 {
            None
        } else {
            Some(v as usize)
        }
    }

    /// The neighbour of `c` in direction `d`, if it is on the board.
    pub fn step(&self, c: usize, d: usize) -> Option<usize> {
        let v = self.nbr[c][d];
        if v < 0 {
            None
        } else {
            Some(v as usize)
        }
    }

    /// The cell opposite `c` through the centre: (q, r) -> (-q, -r).
    pub fn mirror(&self, c: usize) -> usize {
        let (q, r) = self.coords[c];
        self.index(-q, -r).expect("the board is centred")
    }

    /// Hex distance between two cells.
    pub fn distance(&self, a: usize, b: usize) -> i32 {
        hex_distance(self.coords[a], self.coords[b])
    }

    /// Whether pieces can stand on `c` (open ground or a vein).
    pub fn passable(&self, c: usize) -> bool {
        self.terrain[c] != Terrain::Rock
    }
}

/// A map: the board and the cell of each seat's Hearth at the start.
#[derive(Clone, Debug)]
pub struct Map {
    pub board: Board,
    pub hearths: [usize; 2],
}
