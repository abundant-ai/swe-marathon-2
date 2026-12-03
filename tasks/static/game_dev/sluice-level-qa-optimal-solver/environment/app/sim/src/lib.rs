//! The rules of Sluice, one move at a time.
//!
//! This crate is the reference implementation of `/app/docs/RULES.md`: it reads the level
//! format of `/app/docs/FORMATS.md`, applies single moves, reports what each move did, and
//! replays whole plans. It uses only the standard library and builds for `wasm32-wasip1`.

use std::fmt;

/// The largest board side, in cells, that the level format accepts.
pub const MAX_SIDE: usize = 32;
/// The number of plate and gate colours (`a`-`d` and `A`-`D`).
pub const COLOURS: usize = 4;

/// What a board cell is built from. Water cells keep their original tile here; how much water
/// is left in them is part of the game state (see [`Game::water_depth`]).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Tile {
    Wall,
    Floor,
    Target,
    Ice,
    Shallow,
    Deep,
    Plate(u8),
    Gate(u8),
}

impl Tile {
    pub fn from_char(c: char) -> Option<Tile> {
        Some(match c {
            '#' => Tile::Wall,
            '.' => Tile::Floor,
            'x' => Tile::Target,
            ':' => Tile::Ice,
            '~' => Tile::Shallow,
            '=' => Tile::Deep,
            'a'..='d' => Tile::Plate(c as u8 - b'a'),
            'A'..='D' => Tile::Gate(c as u8 - b'A'),
            _ => return None,
        })
    }

    pub fn to_char(self) -> char {
        match self {
            Tile::Wall => '#',
            Tile::Floor => '.',
            Tile::Target => 'x',
            Tile::Ice => ':',
            Tile::Shallow => '~',
            Tile::Deep => '=',
            Tile::Plate(c) => (b'a' + c) as char,
            Tile::Gate(c) => (b'A' + c) as char,
        }
    }

    /// Water depth a cell of this tile starts with.
    pub fn initial_depth(self) -> u8 {
        match self {
            Tile::Shallow => 1,
            Tile::Deep => 2,
            _ => 0,
        }
    }
}

/// One move: a step of the player.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Dir {
    Up,
    Down,
    Left,
    Right,
}

impl Dir {
    pub const ALL: [Dir; 4] = [Dir::Up, Dir::Down, Dir::Left, Dir::Right];

    pub fn from_char(c: char) -> Option<Dir> {
        match c {
            'u' => Some(Dir::Up),
            'd' => Some(Dir::Down),
            'l' => Some(Dir::Left),
            'r' => Some(Dir::Right),
            _ => None,
        }
    }

    pub fn to_char(self) -> char {
        match self {
            Dir::Up => 'u',
            Dir::Down => 'd',
            Dir::Left => 'l',
            Dir::Right => 'r',
        }
    }

    /// Column and row change of one step.
    pub fn delta(self) -> (isize, isize) {
        match self {
            Dir::Up => (0, -1),
            Dir::Down => (0, 1),
            Dir::Left => (-1, 0),
            Dir::Right => (1, 0),
        }
    }
}

/// What a teaching check asks a plan to stay away from.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum FeatureKind {
    /// One plate cell: no crate and not the player may ever stand on it.
    Plate(usize),
    /// Every gate cell of one colour: no crate and not the player may ever be in one.
    Gate(u8),
    /// Water cells: no crate may ever sink in any of them.
    Water(Vec<usize>),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Feature {
    pub label: String,
    pub kind: FeatureKind,
}

/// A parsed level. Cells are numbered row by row: `cell = y * width + x`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Level {
    pub name: String,
    pub width: usize,
    pub height: usize,
    tiles: Vec<Tile>,
    pub player: usize,
    pub crates: Vec<usize>,
    pub features: Vec<Feature>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ParseError {
    pub line: usize,
    pub message: String,
}

impl fmt::Display for ParseError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "line {}: {}", self.line, self.message)
    }
}

fn valid_name(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 64
        && s.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

impl Level {
    /// Reads one level in the format of FORMATS.md.
    pub fn parse(text: &str) -> Result<Level, ParseError> {
        let lines: Vec<&str> = text.split('\n').map(|l| l.strip_suffix('\r').unwrap_or(l)).collect();
        let mut i = 0usize;
        let err = |line: usize, m: &str| ParseError { line: line + 1, message: m.to_string() };
        let skip_blank = |i: &mut usize| {
            while *i < lines.len() && lines[*i].trim().is_empty() {
                *i += 1;
            }
        };
        skip_blank(&mut i);
        if i >= lines.len() || lines[i].trim() != "sluice 1" {
            return Err(err(i.min(lines.len()), "expected `sluice 1`"));
        }
        i += 1;
        skip_blank(&mut i);
        let name = match lines.get(i).map(|l| l.split_whitespace().collect::<Vec<_>>()) {
            Some(w) if w.len() == 2 && w[0] == "name" && valid_name(w[1]) => w[1].to_string(),
            _ => return Err(err(i, "expected `name <name>` (a-z, 0-9 and -, at most 64)")),
        };
        i += 1;
        skip_blank(&mut i);
        let (width, height) = match lines.get(i).map(|l| l.split_whitespace().collect::<Vec<_>>()) {
            Some(w) if w.len() == 3 && w[0] == "size" => {
                match (w[1].parse::<usize>(), w[2].parse::<usize>()) {
                    (Ok(a), Ok(b)) if (3..=MAX_SIDE).contains(&a) && (3..=MAX_SIDE).contains(&b) => (a, b),
                    _ => return Err(err(i, "size must be two numbers from 3 to 32")),
                }
            }
            _ => return Err(err(i, "expected `size <width> <height>`")),
        };
        i += 1;
        skip_blank(&mut i);
        if lines.get(i).map(|l| l.trim()) != Some("board") {
            return Err(err(i, "expected `board`"));
        }
        i += 1;
        let mut tiles = Vec::with_capacity(width * height);
        for row in 0..height {
            let l = match lines.get(i) {
                Some(l) => *l,
                None => return Err(err(i, "the board ends early")),
            };
            let chars: Vec<char> = l.chars().collect();
            if chars.len() != width {
                return Err(err(i, &format!("board row {} must have {} cells", row, width)));
            }
            for c in chars {
                match Tile::from_char(c) {
                    Some(t) => tiles.push(t),
                    None => return Err(err(i, &format!("unknown tile `{}`", c))),
                }
            }
            i += 1;
        }
        let mut level = Level {
            name,
            width,
            height,
            tiles,
            player: usize::MAX,
            crates: Vec::new(),
            features: Vec::new(),
        };
        let mut ended = false;
        while i < lines.len() {
            let words: Vec<&str> = lines[i].split_whitespace().collect();
            if words.is_empty() {
                i += 1;
                continue;
            }
            if ended {
                return Err(err(i, "text after `end`"));
            }
            match words[0] {
                "player" | "crate" => {
                    let cell = level.read_cell(&words[1..], i)?;
                    let t = level.tile(cell);
                    if matches!(t, Tile::Wall | Tile::Shallow | Tile::Deep) {
                        return Err(err(i, "a player or crate must start on a cell it may stand on"));
                    }
                    if words[0] == "player" {
                        if level.player != usize::MAX {
                            return Err(err(i, "a second `player`"));
                        }
                        level.player = cell;
                    } else {
                        if level.crates.contains(&cell) {
                            return Err(err(i, "two crates on one cell"));
                        }
                        level.crates.push(cell);
                    }
                }
                "feature" => {
                    if words.len() < 3 || !valid_name(words[1]) || words[1].len() > 32 {
                        return Err(err(i, "expected `feature <label> <kind> ...` (label: a-z, 0-9 and -, at most 32)"));
                    }
                    if level.features.iter().any(|f| f.label == words[1]) {
                        return Err(err(i, "a feature label used twice"));
                    }
                    let kind = match words[2] {
                        "plate" => {
                            let cell = level.read_cell(&words[3..], i)?;
                            if !matches!(level.tile(cell), Tile::Plate(_)) {
                                return Err(err(i, "a plate feature must name a plate cell"));
                            }
                            FeatureKind::Plate(cell)
                        }
                        "gate" => {
                            let c = match words.get(3).and_then(|w| {
                                let b = w.as_bytes();
                                if b.len() == 1 && (b'a'..=b'd').contains(&b[0]) { Some(b[0] - b'a') } else { None }
                            }) {
                                Some(c) if words.len() == 4 => c,
                                _ => return Err(err(i, "a gate feature names one colour, a to d")),
                            };
                            if !level.tiles.contains(&Tile::Gate(c)) {
                                return Err(err(i, "a gate feature must name a colour with gates"));
                            }
                            FeatureKind::Gate(c)
                        }
                        "water" => {
                            let rest = &words[3..];
                            if rest.is_empty() || rest.len() % 2 != 0 {
                                return Err(err(i, "a water feature lists cells as x y pairs"));
                            }
                            let mut cells = Vec::new();
                            for pair in rest.chunks(2) {
                                let cell = level.read_cell(pair, i)?;
                                if !matches!(level.tile(cell), Tile::Shallow | Tile::Deep) {
                                    return Err(err(i, "a water feature must name water cells"));
                                }
                                if cells.contains(&cell) {
                                    return Err(err(i, "a water cell named twice"));
                                }
                                cells.push(cell);
                            }
                            FeatureKind::Water(cells)
                        }
                        _ => return Err(err(i, "a feature kind is plate, gate or water")),
                    };
                    level.features.push(Feature { label: words[1].to_string(), kind });
                }
                "end" if words.len() == 1 => ended = true,
                _ => return Err(err(i, &format!("unexpected `{}`", words[0]))),
            }
            i += 1;
        }
        if !ended {
            return Err(err(i, "expected `end`"));
        }
        if level.player == usize::MAX {
            return Err(err(i, "no `player`"));
        }
        if level.crates.contains(&level.player) {
            return Err(err(i, "the player starts on a crate"));
        }
        if !level.tiles.contains(&Tile::Target) {
            return Err(err(i, "a level needs at least one target"));
        }
        level.crates.sort_unstable();
        Ok(level)
    }

    fn read_cell(&self, words: &[&str], line: usize) -> Result<usize, ParseError> {
        let bad = || ParseError { line: line + 1, message: "expected a cell as `x y` inside the board".into() };
        if words.len() != 2 {
            return Err(bad());
        }
        let x: usize = words[0].parse().map_err(|_| bad())?;
        let y: usize = words[1].parse().map_err(|_| bad())?;
        if x >= self.width || y >= self.height {
            return Err(bad());
        }
        Ok(y * self.width + x)
    }

    pub fn cells(&self) -> usize {
        self.width * self.height
    }

    /// The tile a cell is built from.
    pub fn tile(&self, cell: usize) -> Tile {
        self.tiles[cell]
    }

    pub fn cell(&self, x: usize, y: usize) -> usize {
        y * self.width + x
    }

    pub fn xy(&self, cell: usize) -> (usize, usize) {
        (cell % self.width, cell / self.width)
    }

    /// The cell one step away, or `None` off the board (which behaves as wall).
    pub fn neighbour(&self, cell: usize, dir: Dir) -> Option<usize> {
        let (x, y) = self.xy(cell);
        let (dx, dy) = dir.delta();
        let nx = x as isize + dx;
        let ny = y as isize + dy;
        if nx < 0 || ny < 0 || nx >= self.width as isize || ny >= self.height as isize {
            None
        } else {
            Some(ny as usize * self.width + nx as usize)
        }
    }

    pub fn targets(&self) -> Vec<usize> {
        (0..self.cells()).filter(|&c| self.tiles[c] == Tile::Target).collect()
    }

    pub fn feature(&self, label: &str) -> Option<&Feature> {
        self.features.iter().find(|f| f.label == label)
    }

    /// The level in the canonical text form of FORMATS.md.
    pub fn to_text(&self) -> String {
        let mut s = format!("sluice 1\nname {}\nsize {} {}\nboard\n", self.name, self.width, self.height);
        for y in 0..self.height {
            for x in 0..self.width {
                s.push(self.tiles[y * self.width + x].to_char());
            }
            s.push('\n');
        }
        let (px, py) = self.xy(self.player);
        s.push_str(&format!("player {} {}\n", px, py));
        for &c in &self.crates {
            let (x, y) = self.xy(c);
            s.push_str(&format!("crate {} {}\n", x, y));
        }
        for f in &self.features {
            match &f.kind {
                FeatureKind::Plate(c) => {
                    let (x, y) = self.xy(*c);
                    s.push_str(&format!("feature {} plate {} {}\n", f.label, x, y));
                }
                FeatureKind::Gate(c) => s.push_str(&format!("feature {} gate {}\n", f.label, (b'a' + c) as char)),
                FeatureKind::Water(cells) => {
                    s.push_str(&format!("feature {} water", f.label));
                    for &c in cells {
                        let (x, y) = self.xy(c);
                        s.push_str(&format!(" {} {}", x, y));
                    }
                    s.push('\n');
                }
            }
        }
        s.push_str("end\n");
        s
    }
}

/// Everything that changes during play: where the player and the crates are, and how much
/// water is left in each water cell.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct State {
    pub player: usize,
    crate_at: Vec<bool>,
    depth: Vec<u8>,
}

impl State {
    pub fn has_crate(&self, cell: usize) -> bool {
        self.crate_at[cell]
    }

    pub fn crates(&self) -> Vec<usize> {
        (0..self.crate_at.len()).filter(|&c| self.crate_at[c]).collect()
    }

    pub fn depth(&self, cell: usize) -> u8 {
        self.depth[cell]
    }
}

/// Why a move is not legal. A blocked move changes nothing.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Blocked {
    /// The player would step into a wall or off the board.
    Wall,
    /// The player would step into water.
    Water,
    /// The player would step into a closed gate.
    ClosedGate,
    /// The crate in front of the player cannot enter the next cell.
    CrateStuck,
}

impl fmt::Display for Blocked {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Blocked::Wall => "the player would walk into a wall",
            Blocked::Water => "the player would walk into water",
            Blocked::ClosedGate => "the player would walk into a closed gate",
            Blocked::CrateStuck => "the crate cannot move that way",
        })
    }
}

/// What one legal push did to the crate.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Push {
    pub from: usize,
    /// Every cell the crate entered, in order.
    pub path: Vec<usize>,
    /// Where the crate came to rest, or `None` if it sank.
    pub rest: Option<usize>,
    /// The water cell it sank in.
    pub sank: Option<usize>,
}

/// What one legal move did.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Step {
    pub dir: Dir,
    pub from: usize,
    pub to: usize,
    pub push: Option<Push>,
}

/// A level being played.
#[derive(Clone, Debug)]
pub struct Game<'a> {
    level: &'a Level,
    state: State,
}

impl<'a> Game<'a> {
    pub fn new(level: &'a Level) -> Game<'a> {
        let n = level.cells();
        let mut crate_at = vec![false; n];
        for &c in &level.crates {
            crate_at[c] = true;
        }
        let depth = (0..n).map(|c| level.tile(c).initial_depth()).collect();
        Game { level, state: State { player: level.player, crate_at, depth } }
    }

    pub fn from_state(level: &'a Level, state: State) -> Game<'a> {
        Game { level, state }
    }

    pub fn level(&self) -> &'a Level {
        self.level
    }

    pub fn state(&self) -> &State {
        &self.state
    }

    pub fn player(&self) -> usize {
        self.state.player
    }

    pub fn has_crate(&self, cell: usize) -> bool {
        self.state.crate_at[cell]
    }

    pub fn crates(&self) -> Vec<usize> {
        self.state.crates()
    }

    /// Water left in a cell: 2 deep, 1 shallow, 0 none.
    pub fn water_depth(&self, cell: usize) -> u8 {
        self.state.depth[cell]
    }

    /// The tile as it is now: water cells that have been filled read as floor or shallow.
    pub fn current_tile(&self, cell: usize) -> Tile {
        match self.level.tile(cell) {
            Tile::Shallow | Tile::Deep => match self.state.depth[cell] {
                0 => Tile::Floor,
                1 => Tile::Shallow,
                _ => Tile::Deep,
            },
            t => t,
        }
    }

    fn occupied(&self, cell: usize) -> bool {
        self.state.player == cell || self.state.crate_at[cell]
    }

    /// Whether a crate or the player stands on a plate of this colour.
    pub fn plate_pressed(&self, colour: u8) -> bool {
        (0..self.level.cells()).any(|c| self.level.tile(c) == Tile::Plate(colour) && self.occupied(c))
    }

    /// Whether a gate cell is open now. Other cells answer `false`.
    pub fn gate_open(&self, cell: usize) -> bool {
        match self.level.tile(cell) {
            Tile::Gate(c) => self.plate_pressed(c) || self.occupied(cell),
            _ => false,
        }
    }

    /// Every target holds a crate.
    pub fn is_won(&self) -> bool {
        (0..self.level.cells()).all(|c| self.level.tile(c) != Tile::Target || self.state.crate_at[c])
    }

    /// The move's effect, without applying it.
    pub fn try_step(&self, dir: Dir) -> Result<(State, Step), Blocked> {
        let lv = self.level;
        // Every check in a move uses the gate state from before the move.
        let mut pressed = [false; COLOURS];
        for c in 0..lv.cells() {
            if let Tile::Plate(k) = lv.tile(c) {
                if self.occupied(c) {
                    pressed[k as usize] = true;
                }
            }
        }
        let open_before = |cell: usize| match lv.tile(cell) {
            Tile::Gate(k) => pressed[k as usize] || self.occupied(cell),
            _ => true,
        };
        let from = self.state.player;
        let q = lv.neighbour(from, dir).ok_or(Blocked::Wall)?;
        if lv.tile(q) == Tile::Wall {
            return Err(Blocked::Wall);
        }
        if !self.state.crate_at[q] {
            if self.state.depth[q] > 0 {
                return Err(Blocked::Water);
            }
            if !open_before(q) {
                return Err(Blocked::ClosedGate);
            }
            let mut next = self.state.clone();
            next.player = q;
            return Ok((next, Step { dir, from, to: q, push: None }));
        }
        let crate_may_enter = |cell: Option<usize>| match cell {
            None => false,
            Some(c) => lv.tile(c) != Tile::Wall && !self.state.crate_at[c] && open_before(c),
        };
        let first = lv.neighbour(q, dir);
        if !crate_may_enter(first) {
            return Err(Blocked::CrateStuck);
        }
        let mut pos = first.unwrap();
        let mut path = vec![pos];
        let mut rest = None;
        let mut sank = None;
        loop {
            if self.state.depth[pos] > 0 {
                sank = Some(pos);
                break;
            }
            if lv.tile(pos) == Tile::Ice {
                let ahead = lv.neighbour(pos, dir);
                if crate_may_enter(ahead) {
                    pos = ahead.unwrap();
                    path.push(pos);
                    continue;
                }
            }
            rest = Some(pos);
            break;
        }
        let mut next = self.state.clone();
        next.crate_at[q] = false;
        if let Some(r) = rest {
            next.crate_at[r] = true;
        }
        if let Some(w) = sank {
            next.depth[w] -= 1;
        }
        next.player = q;
        Ok((next, Step { dir, from, to: q, push: Some(Push { from: q, path, rest, sank }) }))
    }

    /// Applies one move. A blocked move leaves the game unchanged.
    pub fn step(&mut self, dir: Dir) -> Result<Step, Blocked> {
        let (next, step) = self.try_step(dir)?;
        self.state = next;
        Ok(step)
    }

    /// The labels of the level's features that the current position touches: a plate or gate
    /// cell with the player or a crate on it.
    fn touching(&self, out: &mut Vec<bool>) {
        for (i, f) in self.level.features.iter().enumerate() {
            match &f.kind {
                FeatureKind::Plate(c) => {
                    if self.occupied(*c) {
                        out[i] = true;
                    }
                }
                FeatureKind::Gate(k) => {
                    if (0..self.level.cells()).any(|c| self.level.tile(c) == Tile::Gate(*k) && self.occupied(c)) {
                        out[i] = true;
                    }
                }
                FeatureKind::Water(_) => {}
            }
        }
    }
}

/// The outcome of replaying a plan from the level's start.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Replay {
    /// Every character was a move and every move was legal.
    pub legal: bool,
    /// Moves applied before the first problem (all of them when `legal`).
    pub applied: usize,
    /// What stopped the replay, if anything.
    pub problem: Option<String>,
    /// The plan is legal and the level is won after its last move.
    pub won: bool,
    /// The number of moves in the plan.
    pub length: usize,
    /// Labels of the level's features the plan touched, in level order.
    pub touched: Vec<String>,
}

/// Replays a plan (a string over `udlr`) from the level's start.
pub fn replay(level: &Level, plan: &str) -> Replay {
    let mut game = Game::new(level);
    let mut hit = vec![false; level.features.len()];
    game.touching(&mut hit);
    let mut applied = 0;
    let mut problem = None;
    for (i, ch) in plan.chars().enumerate() {
        let dir = match Dir::from_char(ch) {
            Some(d) => d,
            None => {
                problem = Some(format!("character {} is not one of u, d, l, r", i + 1));
                break;
            }
        };
        match game.step(dir) {
            Ok(step) => {
                applied += 1;
                game.touching(&mut hit);
                if let Some(Push { sank: Some(w), .. }) = step.push {
                    for (k, f) in level.features.iter().enumerate() {
                        if let FeatureKind::Water(cells) = &f.kind {
                            if cells.contains(&w) {
                                hit[k] = true;
                            }
                        }
                    }
                }
            }
            Err(b) => {
                problem = Some(format!("move {} ({}): {}", i + 1, ch, b));
                break;
            }
        }
    }
    let legal = problem.is_none();
    Replay {
        legal,
        applied,
        won: legal && game.is_won(),
        problem,
        length: plan.chars().count(),
        touched: level
            .features
            .iter()
            .zip(hit)
            .filter(|(_, h)| *h)
            .map(|(f, _)| f.label.clone())
            .collect(),
    }
}

/// Draws the current position: the board with `@` for the player and `$` for crates. A mover
/// hides the tile under it; `current_tile` tells what is there.
pub fn render(game: &Game) -> String {
    let lv = game.level();
    let mut s = String::new();
    for y in 0..lv.height {
        for x in 0..lv.width {
            let c = lv.cell(x, y);
            let ch = if game.player() == c {
                '@'
            } else if game.has_crate(c) {
                '$'
            } else {
                game.current_tile(c).to_char()
            };
            s.push(ch);
        }
        s.push('\n');
    }
    s
}
