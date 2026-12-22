//! Text formats (`docs/BOT_INTERFACE.md`): maps, the board text an AI module receives at start,
//! the turn text, and order lists.
//!
//! Everything an AI module receives is in its own view: seat 1 sees the board turned half a
//! circle, (q, r) -> (-q, -r), with directions turned by three, so both seats see their own
//! Hearth where seat 0's is.

use crate::board::{Board, Map, Rules, Terrain, DIR_NAMES};
use crate::rules::{Kind, Order, Piece, State, NEUTRAL};
use std::fmt::Write;

fn view_cell(board: &Board, seat: u8, c: usize) -> usize {
    if seat == 0 {
        c
    } else {
        board.mirror(c)
    }
}

fn view_dir(seat: u8, d: u8) -> u8 {
    if seat == 0 {
        d
    } else {
        (d + 3) % 6
    }
}

fn dir_from_name(s: &str) -> Option<u8> {
    DIR_NAMES.iter().position(|n| *n == s).map(|d| d as u8)
}

/// The text of one order, e.g. `move ne` or `spawn guard w`.
pub fn order_text(o: Order) -> String {
    match o {
        Order::Hold => "hold".to_string(),
        Order::Move(d) => format!("move {}", DIR_NAMES[d as usize]),
        Order::Strike(d) => format!("strike {}", DIR_NAMES[d as usize]),
        Order::Wall(d) => format!("wall {}", DIR_NAMES[d as usize]),
        Order::Tap(d) => format!("tap {}", DIR_NAMES[d as usize]),
        Order::Spawn(k, d) => format!("spawn {} {}", k.name(), DIR_NAMES[d as usize]),
    }
}

fn parse_order_words(w: &[&str]) -> Option<Order> {
    match w {
        ["hold"] | ["idle"] => Some(Order::Hold),
        ["move", d] => dir_from_name(d).map(Order::Move),
        ["strike", d] => dir_from_name(d).map(Order::Strike),
        ["wall", d] => dir_from_name(d).map(Order::Wall),
        ["tap", d] => dir_from_name(d).map(Order::Tap),
        ["spawn", k, d] => {
            let k = Kind::from_name(k).filter(|k| k.is_unit())?;
            dir_from_name(d).map(|d| Order::Spawn(k, d))
        }
        _ => None,
    }
}

fn turn_order(o: Order, seat: u8) -> Order {
    let f = |d: u8| view_dir(seat, d);
    match o {
        Order::Hold => Order::Hold,
        Order::Move(d) => Order::Move(f(d)),
        Order::Strike(d) => Order::Strike(f(d)),
        Order::Wall(d) => Order::Wall(f(d)),
        Order::Tap(d) => Order::Tap(f(d)),
        Order::Spawn(k, d) => Order::Spawn(k, f(d)),
    }
}

fn rows_text(board: &Board, seat: u8, mark: &dyn Fn(usize) -> char) -> String {
    let r0 = board.radius;
    let mut s = format!("radius {}\n", r0);
    for r in -r0..=r0 {
        let mut line = " ".repeat(r.unsigned_abs() as usize);
        let mut first = true;
        for q in -r0..=r0 {
            if let Some(vc) = board.index(q, r) {
                let c = view_cell(board, seat, vc);
                if !first {
                    line.push(' ');
                }
                first = false;
                line.push(mark(c));
            }
        }
        s.push_str(&line);
        s.push('\n');
    }
    for (name, _, _) in Rules::NAMES {
        let _ = writeln!(s, "rule {} {}", name, board.rules.get(name).unwrap_or_default());
    }
    s
}

fn terrain_char(t: Terrain) -> char {
    match t {
        Terrain::Open => '.',
        Terrain::Rock => '#',
        Terrain::Vein => '*',
    }
}

/// The board text an AI module receives at start, in `seat`'s view: terrain and the map's
/// rule settings.
pub fn terrain_text(board: &Board, seat: u8) -> String {
    rows_text(board, seat, &|c| terrain_char(board.terrain[c]))
}

/// A map file's text: terrain, with `H` for seat 0's Hearth and `h` for seat 1's, and the
/// map's rule settings.
pub fn map_text(map: &Map) -> String {
    rows_text(&map.board, 0, &|c| {
        if c == map.hearths[0] {
            'H'
        } else if c == map.hearths[1] {
            'h'
        } else {
            terrain_char(map.board.terrain[c])
        }
    })
}

fn parse_rows(text: &str) -> Result<(Board, Vec<(usize, char)>), String> {
    let mut lines = text.lines().map(str::trim).filter(|l| !l.is_empty() && !l.starts_with("//"));
    let head = lines.next().ok_or("empty board text")?;
    let radius: i32 = match head.split_whitespace().collect::<Vec<_>>()[..] {
        ["radius", r] => r.parse().map_err(|_| format!("bad radius: {head}"))?,
        _ => return Err(format!("expected `radius N`, got `{head}`")),
    };
    if !(2..=20).contains(&radius) {
        return Err(format!("radius {radius} out of range 2..20"));
    }
    let mut board = Board::new(radius);
    let mut marks = Vec::new();
    for r in -radius..=radius {
        let line = lines.next().ok_or(format!("missing row {r}"))?;
        let chars: Vec<char> = line.chars().filter(|c| !c.is_whitespace()).collect();
        let qs: Vec<i32> = (-radius..=radius).filter(|&q| board.index(q, r).is_some()).collect();
        if chars.len() != qs.len() {
            return Err(format!("row {r} has {} cells, expected {}", chars.len(), qs.len()));
        }
        for (ch, q) in chars.into_iter().zip(qs) {
            let c = board.index(q, r).unwrap();
            board.terrain[c] = match ch {
                '.' | 'H' | 'h' => Terrain::Open,
                '#' => Terrain::Rock,
                '*' => Terrain::Vein,
                _ => return Err(format!("unknown cell character {ch:?} in row {r}")),
            };
            if ch == 'H' || ch == 'h' {
                marks.push((c, ch));
            }
        }
    }
    let mut rules = Rules::DEFAULT;
    let mut named: Vec<String> = Vec::new();
    for line in lines {
        match line.split_whitespace().collect::<Vec<_>>()[..] {
            ["rule", name, value] => {
                if named.iter().any(|n| n == name) {
                    return Err(format!("rule {name} given twice"));
                }
                let v: i32 = value.parse().map_err(|_| format!("bad rule line: {line}"))?;
                rules.set(name, v)?;
                named.push(name.to_string());
            }
            _ => return Err(format!("unexpected line after the rows: {line}")),
        }
    }
    board.rules = rules;
    Ok((board, marks))
}

/// Parses a board text (as `terrain_text` writes it). Settings a text does not list keep their
/// defaults.
pub fn parse_board(text: &str) -> Result<Board, String> {
    parse_rows(text).map(|(b, _)| b)
}

/// Parses a map file: a board text with one `H` and one `h`.
pub fn parse_map(text: &str) -> Result<Map, String> {
    let (board, marks) = parse_rows(text)?;
    let find = |ch: char| -> Result<usize, String> {
        let v: Vec<usize> = marks.iter().filter(|m| m.1 == ch).map(|m| m.0).collect();
        match v[..] {
            [c] => Ok(c),
            _ => Err(format!("a map needs exactly one {ch:?}, found {}", v.len())),
        }
    };
    let hearths = [find('H')?, find('h')?];
    Ok(Map { board, hearths })
}

/// The turn text one seat receives. `review` is the horizon of a review turn.
pub fn turn_text(board: &Board, state: &State, seat: u8, review: Option<u32>) -> String {
    let mut s = String::new();
    let me = seat as usize;
    let _ = writeln!(s, "turn {}", state.turn);
    let _ = writeln!(s, "ore {} {}", state.ore[me], state.ore[1 - me]);
    for vc in 0..board.len() {
        let c = view_cell(board, seat, vc);
        if let Some(p) = state.cells[c] {
            let who = if p.owner == NEUTRAL {
                "none"
            } else if p.owner == seat {
                "me"
            } else {
                "them"
            };
            let (q, r) = board.coords[vc];
            let _ = writeln!(s, "piece {} {} {} {} {}", q, r, p.kind.name(), who, p.hp);
        }
    }
    for &(c, o) in &state.last[1 - me] {
        let (q, r) = board.coords[view_cell(board, seat, c)];
        let _ = writeln!(s, "last {} {} {}", q, r, order_text(turn_order(o, seat)));
    }
    if let Some(d) = review {
        let _ = writeln!(s, "review {d}");
    }
    s.push_str("end\n");
    s
}

/// Parses an order list written in `seat`'s view into cells and orders on the real board.
/// Lines that do not parse are skipped.
pub fn parse_orders(board: &Board, seat: u8, text: &str) -> Vec<(usize, Order)> {
    let mut out = Vec::new();
    for line in text.lines() {
        let w: Vec<&str> = line.split_whitespace().collect();
        if w.len() < 3 {
            continue;
        }
        let (Ok(q), Ok(r)) = (w[0].parse::<i32>(), w[1].parse::<i32>()) else { continue };
        let Some(vc) = board.index(q, r) else { continue };
        let Some(o) = parse_order_words(&w[2..]) else { continue };
        out.push((view_cell(board, seat, vc), turn_order(o, seat)));
    }
    out
}

/// Writes an order list in the writer's own view (seat 0 of its own board).
pub fn format_orders(board: &Board, orders: &[(usize, Order)]) -> String {
    let mut s = String::new();
    for &(c, o) in orders {
        let (q, r) = board.coords[c];
        let _ = writeln!(s, "{} {} {}", q, r, order_text(o));
    }
    s
}

/// A turn text as an AI module reads it, in its own view: side 0 is "me", 1 "them".
#[derive(Clone, Debug)]
pub struct View {
    pub turn: u32,
    pub state: State,
    /// The opponent's effective orders last turn.
    pub last: Vec<(usize, Order)>,
    /// Horizon of a review turn, if this is one.
    pub review: Option<u32>,
}

/// Parses a turn text against the board the module was given at start.
pub fn parse_view(board: &Board, text: &str) -> Result<View, String> {
    let mut turn = 0;
    let mut ore = [0, 0];
    let mut cells = vec![None; board.len()];
    let mut last = Vec::new();
    let mut review = None;
    for line in text.lines() {
        let w: Vec<&str> = line.split_whitespace().collect();
        match w[..] {
            ["turn", t] => turn = t.parse().map_err(|_| format!("bad line: {line}"))?,
            ["ore", a, b] => {
                ore = [a.parse().map_err(|_| format!("bad line: {line}"))?, b.parse().map_err(|_| format!("bad line: {line}"))?]
            }
            ["piece", q, r, kind, who, hp] => {
                let q: i32 = q.parse().map_err(|_| format!("bad line: {line}"))?;
                let r: i32 = r.parse().map_err(|_| format!("bad line: {line}"))?;
                let c = board.index(q, r).ok_or(format!("off the board: {line}"))?;
                let kind = Kind::from_name(kind).ok_or(format!("bad kind: {line}"))?;
                let owner = match who {
                    "me" => 0,
                    "them" => 1,
                    "none" => NEUTRAL,
                    _ => return Err(format!("bad owner: {line}")),
                };
                let hp = hp.parse().map_err(|_| format!("bad line: {line}"))?;
                cells[c] = Some(Piece { kind, owner, hp });
            }
            ["last", ..] => {
                for (c, o) in parse_orders(board, 0, &w[1..].join(" ")) {
                    last.push((c, o));
                }
            }
            ["review", d] => review = Some(d.parse().map_err(|_| format!("bad line: {line}"))?),
            ["end"] => break,
            [] => {}
            _ => return Err(format!("unknown line: {line}")),
        }
    }
    let state = State { turn, ore, cells, last: [Vec::new(), last.clone()], outcome: None };
    Ok(View { turn, state, last, review })
}
