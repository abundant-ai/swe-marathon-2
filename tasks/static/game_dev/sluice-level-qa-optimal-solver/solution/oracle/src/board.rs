//! The level as a compact board, positions as hashable keys, and move generation one push at a
//! time: from a position, every legal push together with the length of the shortest walk that
//! reaches it.

pub const MAXC: usize = 16;
pub const NONE: u16 = u16::MAX;
pub const WORDS: usize = 16; // up to 1024 cells

pub const T_WALL: u8 = 0;
pub const T_FLOOR: u8 = 1;
pub const T_TARGET: u8 = 2;
pub const T_ICE: u8 = 3;
pub const T_WATER: u8 = 4; // shallow or deep; the depth lives in the position
pub const T_PLATE: u8 = 5;
pub const T_GATE: u8 = 6;

#[derive(Clone, Copy, PartialEq, Eq, Default)]
pub struct Bits(pub [u64; WORDS]);

impl Bits {
    #[inline]
    pub fn get(&self, c: usize) -> bool {
        self.0[c >> 6] >> (c & 63) & 1 == 1
    }
    #[inline]
    pub fn set(&mut self, c: usize) {
        self.0[c >> 6] |= 1 << (c & 63);
    }
    #[inline]
    pub fn clear(&mut self, c: usize) {
        self.0[c >> 6] &= !(1 << (c & 63));
    }
}

/// A position: the crates (sorted), the water left in every water cell (two bits each) and the
/// player's cell.
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Key {
    pub crates: [u16; MAXC],
    pub nc: u8,
    pub player: u16,
    pub water: u64,
}

impl Key {
    pub fn crates(&self) -> &[u16] {
        &self.crates[..self.nc as usize]
    }

    #[inline]
    pub fn hash(&self) -> u64 {
        let mut h: u64 = 0xcbf2_9ce4_8422_2325 ^ self.water.wrapping_mul(0x9E37_79B9_7F4A_7C15);
        h = (h ^ self.player as u64).wrapping_mul(0x100_0000_01b3);
        for &c in self.crates() {
            h = (h ^ c as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15);
            h ^= h >> 29;
        }
        h ^ (h >> 32)
    }
}

/// Cells a constrained search keeps away from.
#[derive(Clone, Default)]
pub struct Forbid {
    pub any: bool,
    /// The player may not enter, and no crate may rest on, these cells.
    pub occupy: Bits,
    /// No crate may sink in these cells.
    pub sink: Bits,
}

pub struct Board {
    pub w: usize,
    pub h: usize,
    pub n: usize,
    pub tile: Vec<u8>,
    pub colour: Vec<u8>, // plate or gate colour, 255 otherwise
    pub nbr: Vec<[u16; 4]>,
    pub targets: Vec<u16>,
    pub target_bits: Bits,
    pub water_index: Vec<u8>, // 255 if not water
    pub water_cells: Vec<u16>,
    pub start: Key,
    pub features: Vec<(String, FeatureKind)>,
}

#[derive(Clone, Debug)]
pub enum FeatureKind {
    Plate(u16),
    Gate(u8),
    Water(Vec<u16>),
}

pub const DIRS: [(isize, isize, u8); 4] = [(0, -1, b'u'), (0, 1, b'd'), (-1, 0, b'l'), (1, 0, b'r')];

/// One legal push found from a position.
#[derive(Clone, Copy)]
pub struct PushMove {
    pub stand: u16,
    pub dir: u8,
    pub walk: u16,
    pub next: Key,
}

pub struct Scratch {
    stamp: Vec<u32>,
    dist: Vec<u16>,
    from: Vec<u16>,
    queue: Vec<u16>,
    gen: u32,
}

impl Scratch {
    pub fn new(n: usize) -> Scratch {
        Scratch { stamp: vec![0; n], dist: vec![0; n], from: vec![NONE; n], queue: Vec::with_capacity(n), gen: 0 }
    }
}

fn valid_label(s: &str) -> bool {
    !s.is_empty() && s.len() <= 32 && s.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

impl Board {
    /// Reads the level text of FORMATS.md.
    pub fn parse(text: &str) -> Result<Board, String> {
        let mut lines = text.lines().map(|l| l.trim_end_matches('\r')).filter(|l| !l.trim().is_empty());
        let mut next = || lines.next().ok_or_else(|| "the level ends early".to_string());
        if next()?.trim() != "sluice 1" {
            return Err("not a sluice 1 level".into());
        }
        let nm: Vec<&str> = next()?.split_whitespace().collect();
        if nm.len() != 2 || nm[0] != "name" {
            return Err("expected name".into());
        }
        let sz: Vec<&str> = next()?.split_whitespace().collect();
        if sz.len() != 3 || sz[0] != "size" {
            return Err("expected size".into());
        }
        let w: usize = sz[1].parse().map_err(|_| "bad size")?;
        let h: usize = sz[2].parse().map_err(|_| "bad size")?;
        if !(3..=32).contains(&w) || !(3..=32).contains(&h) {
            return Err("bad size".into());
        }
        if next()?.trim() != "board" {
            return Err("expected board".into());
        }
        let n = w * h;
        let mut tile = vec![T_WALL; n];
        let mut colour = vec![255u8; n];
        let mut depth0 = vec![0u8; n];
        for y in 0..h {
            let row: Vec<char> = next()?.chars().collect();
            if row.len() != w {
                return Err("bad board row".into());
            }
            for (x, ch) in row.into_iter().enumerate() {
                let c = y * w + x;
                tile[c] = match ch {
                    '#' => T_WALL,
                    '.' => T_FLOOR,
                    'x' => T_TARGET,
                    ':' => T_ICE,
                    '~' => {
                        depth0[c] = 1;
                        T_WATER
                    }
                    '=' => {
                        depth0[c] = 2;
                        T_WATER
                    }
                    'a'..='d' => {
                        colour[c] = ch as u8 - b'a';
                        T_PLATE
                    }
                    'A'..='D' => {
                        colour[c] = ch as u8 - b'A';
                        T_GATE
                    }
                    _ => return Err(format!("unknown tile {}", ch)),
                };
            }
        }
        let mut nbr = vec![[NONE; 4]; n];
        for c in 0..n {
            let (x, y) = ((c % w) as isize, (c / w) as isize);
            for (k, &(dx, dy, _)) in DIRS.iter().enumerate() {
                let (nx, ny) = (x + dx, y + dy);
                if nx >= 0 && ny >= 0 && (nx as usize) < w && (ny as usize) < h {
                    nbr[c][k] = (ny as usize * w + nx as usize) as u16;
                }
            }
        }
        let mut water_index = vec![255u8; n];
        let mut water_cells = Vec::new();
        let mut water: u64 = 0;
        for c in 0..n {
            if tile[c] == T_WATER {
                if water_cells.len() >= 32 {
                    return Err("too many water cells".into());
                }
                water_index[c] = water_cells.len() as u8;
                water |= (depth0[c] as u64) << (2 * water_cells.len());
                water_cells.push(c as u16);
            }
        }
        let cell_of = |a: &str, b: &str| -> Result<u16, String> {
            let x: usize = a.parse().map_err(|_| "bad cell")?;
            let y: usize = b.parse().map_err(|_| "bad cell")?;
            if x >= w || y >= h {
                return Err("bad cell".into());
            }
            Ok((y * w + x) as u16)
        };
        let mut player = NONE;
        let mut crates: Vec<u16> = Vec::new();
        let mut features = Vec::new();
        loop {
            let line = next()?;
            let ws: Vec<&str> = line.split_whitespace().collect();
            match ws[0] {
                "player" if ws.len() == 3 => player = cell_of(ws[1], ws[2])?,
                "crate" if ws.len() == 3 => crates.push(cell_of(ws[1], ws[2])?),
                "feature" if ws.len() >= 4 && valid_label(ws[1]) => {
                    let kind = match ws[2] {
                        "plate" if ws.len() == 5 => FeatureKind::Plate(cell_of(ws[3], ws[4])?),
                        "gate" if ws.len() == 4 && ws[3].len() == 1 => {
                            let b = ws[3].as_bytes()[0];
                            if !(b'a'..=b'd').contains(&b) {
                                return Err("bad gate colour".into());
                            }
                            FeatureKind::Gate(b - b'a')
                        }
                        "water" if ws.len() % 2 == 1 => {
                            let mut v = Vec::new();
                            for p in ws[3..].chunks(2) {
                                v.push(cell_of(p[0], p[1])?);
                            }
                            FeatureKind::Water(v)
                        }
                        _ => return Err("bad feature".into()),
                    };
                    features.push((ws[1].to_string(), kind));
                }
                "end" if ws.len() == 1 => break,
                _ => return Err(format!("unexpected line: {}", line)),
            }
        }
        if player == NONE {
            return Err("no player".into());
        }
        if crates.len() > MAXC {
            return Err("too many crates".into());
        }
        crates.sort_unstable();
        let mut start = Key { crates: [NONE; MAXC], nc: crates.len() as u8, player, water };
        start.crates[..crates.len()].copy_from_slice(&crates);
        let targets: Vec<u16> = (0..n).filter(|&c| tile[c] == T_TARGET).map(|c| c as u16).collect();
        let mut target_bits = Bits::default();
        for &t in &targets {
            target_bits.set(t as usize);
        }
        Ok(Board { w, h, n, tile, colour, nbr, targets, target_bits, water_index, water_cells, start, features })
    }

    #[inline]
    pub fn depth(&self, key: &Key, c: usize) -> u64 {
        let i = self.water_index[c];
        if i == 255 {
            0
        } else {
            (key.water >> (2 * i as u32)) & 3
        }
    }

    pub fn occupancy(&self, key: &Key) -> Bits {
        let mut b = Bits::default();
        for &c in key.crates() {
            b.set(c as usize);
        }
        b
    }

    /// Colours whose plates hold a crate.
    #[inline]
    pub fn crate_pressed(&self, key: &Key) -> u8 {
        let mut m = 0u8;
        for &c in key.crates() {
            if self.tile[c as usize] == T_PLATE {
                m |= 1 << self.colour[c as usize];
            }
        }
        m
    }

    #[inline]
    fn plate_bit(&self, c: usize) -> u8 {
        if self.tile[c] == T_PLATE {
            1 << self.colour[c]
        } else {
            0
        }
    }

    pub fn is_won(&self, key: &Key) -> bool {
        let occ = self.occupancy(key);
        self.targets.iter().all(|&t| occ.get(t as usize))
    }

    /// Whether the player may step from `p` into the empty cell `q`.
    #[inline]
    fn walk_ok(&self, key: &Key, pressed: u8, p: usize, q: usize, forbid: &Forbid) -> bool {
        let t = self.tile[q];
        if t == T_WALL {
            return false;
        }
        if t == T_WATER && self.depth(key, q) > 0 {
            return false;
        }
        if t == T_GATE && (pressed | self.plate_bit(p)) >> self.colour[q] & 1 == 0 {
            return false;
        }
        !(forbid.any && forbid.occupy.get(q))
    }

    /// Breadth-first walk from the player's cell; afterwards `reached` tells which cells the
    /// player can reach without pushing and how far each is.
    pub fn walk(&self, key: &Key, occ: &Bits, forbid: &Forbid, s: &mut Scratch) {
        s.gen = s.gen.wrapping_add(1);
        if s.gen == 0 {
            s.stamp.iter_mut().for_each(|x| *x = 0);
            s.gen = 1;
        }
        let pressed = self.crate_pressed(key);
        s.queue.clear();
        let p0 = key.player as usize;
        s.stamp[p0] = s.gen;
        s.dist[p0] = 0;
        s.from[p0] = NONE;
        s.queue.push(p0 as u16);
        let mut head = 0;
        while head < s.queue.len() {
            let p = s.queue[head] as usize;
            head += 1;
            let d = s.dist[p];
            for k in 0..4 {
                let q = self.nbr[p][k];
                if q == NONE {
                    continue;
                }
                let q = q as usize;
                if s.stamp[q] == s.gen || occ.get(q) || !self.walk_ok(key, pressed, p, q, forbid) {
                    continue;
                }
                s.stamp[q] = s.gen;
                s.dist[q] = d + 1;
                s.from[q] = p as u16;
                s.queue.push(q as u16);
            }
        }
    }

    #[inline]
    pub fn reached(&self, s: &Scratch, c: usize) -> Option<u16> {
        if s.stamp[c] == s.gen {
            Some(s.dist[c])
        } else {
            None
        }
    }

    /// The walk to `c` found by the last `walk`, as move letters.
    pub fn path_to(&self, s: &Scratch, c: usize) -> Vec<u8> {
        let mut out = Vec::new();
        let mut cur = c;
        while s.from[cur] != NONE {
            let prev = s.from[cur] as usize;
            let k = (0..4).find(|&k| self.nbr[prev][k] as usize == cur).unwrap();
            out.push(DIRS[k].2);
            cur = prev;
        }
        out.reverse();
        out
    }

    /// The result of the player at `stand` pushing the crate in direction `k`, or `None` if the
    /// crate cannot move or the push breaks the constraint.
    #[inline]
    pub fn push(&self, key: &Key, occ: &Bits, stand: usize, k: usize, forbid: &Forbid) -> Option<Key> {
        let q = self.nbr[stand][k];
        if q == NONE {
            return None;
        }
        let q = q as usize;
        let pressed = self.crate_pressed(key) | self.plate_bit(stand);
        let may_enter = |c: u16| -> bool {
            if c == NONE {
                return false;
            }
            let c = c as usize;
            let t = self.tile[c];
            t != T_WALL && !occ.get(c) && !(t == T_GATE && pressed >> self.colour[c] & 1 == 0)
        };
        let first = self.nbr[q][k];
        if !may_enter(first) {
            return None;
        }
        let mut pos = first as usize;
        let mut sank = false;
        loop {
            if self.tile[pos] == T_WATER && self.depth(key, pos) > 0 {
                sank = true;
                break;
            }
            if self.tile[pos] == T_ICE {
                let ahead = self.nbr[pos][k];
                if may_enter(ahead) {
                    pos = ahead as usize;
                    continue;
                }
            }
            break;
        }
        if forbid.any {
            if forbid.occupy.get(q) {
                return None;
            }
            if sank && forbid.sink.get(pos) {
                return None;
            }
            if !sank && forbid.occupy.get(pos) {
                return None;
            }
        }
        let mut next = *key;
        next.player = q as u16;
        let n = key.nc as usize;
        let mut out = [NONE; MAXC];
        let mut j = 0;
        let mut placed = sank;
        for &c in &key.crates[..n] {
            if c as usize == q {
                continue;
            }
            if !placed && pos < c as usize {
                out[j] = pos as u16;
                j += 1;
                placed = true;
            }
            out[j] = c;
            j += 1;
        }
        if !placed {
            out[j] = pos as u16;
            j += 1;
        }
        next.crates = out;
        next.nc = j as u8;
        if sank {
            let i = self.water_index[pos] as u32;
            next.water -= 1 << (2 * i);
        }
        Some(next)
    }

    /// Every legal push from `key`, with the shortest walk to each.
    pub fn pushes(&self, key: &Key, forbid: &Forbid, s: &mut Scratch, out: &mut Vec<PushMove>) {
        out.clear();
        let occ = self.occupancy(key);
        self.walk(key, &occ, forbid, s);
        for &c in key.crates() {
            let c = c as usize;
            for k in 0..4 {
                // the player stands on the side opposite to direction k
                let back = self.nbr[c][k ^ 1];
                if back == NONE {
                    continue;
                }
                let stand = back as usize;
                let d = match self.reached(s, stand) {
                    Some(d) => d,
                    None => continue,
                };
                if let Some(next) = self.push(key, &occ, stand, k, forbid) {
                    out.push(PushMove { stand: stand as u16, dir: k as u8, walk: d, next });
                }
            }
        }
    }

    /// Whether the start position already touches a constrained cell.
    pub fn start_breaks(&self, forbid: &Forbid) -> bool {
        forbid.any
            && (forbid.occupy.get(self.start.player as usize)
                || self.start.crates().iter().any(|&c| forbid.occupy.get(c as usize)))
    }

    pub fn forbid_for(&self, kind: &FeatureKind) -> Forbid {
        let mut f = Forbid { any: true, ..Forbid::default() };
        match kind {
            FeatureKind::Plate(c) => f.occupy.set(*c as usize),
            FeatureKind::Gate(col) => {
                for c in 0..self.n {
                    if self.tile[c] == T_GATE && self.colour[c] == *col {
                        f.occupy.set(c);
                    }
                }
            }
            FeatureKind::Water(cells) => {
                for &c in cells {
                    f.sink.set(c as usize);
                }
            }
        }
        f
    }
}
