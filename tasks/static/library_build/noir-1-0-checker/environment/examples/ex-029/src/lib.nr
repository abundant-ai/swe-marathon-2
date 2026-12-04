// Geometry records for a map-tile circuit.
pub struct Tile {
    pub x: u32,
    pub y: u32,
    pub z: u32,
}

pub fn origin(x: u32, y: u32) -> Tile {
    Tile { x, y }
}

pub fn height(t: Tile) -> u32 {
    t.height
}

pub fn corners(c: (u32, u32)) -> u32 {
    let (a, b, d) = c;
    a + b + d
}

pub fn mixed(a: u32, b: u64) -> [u32; 2] {
    [a, b]
}

pub fn call_it(t: Tile) -> u32 {
    let scale = t.x;
    scale(2)
}
