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

#[derive(Clone, Debug)]
pub struct Board {
    pub radius: i32,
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
        let mut b = Board { radius, coords, terrain: vec![Terrain::Open; n], nbr: vec![[-1; 6]; n], lookup };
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
