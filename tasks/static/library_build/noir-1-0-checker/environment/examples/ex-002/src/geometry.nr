pub struct Point {
    pub x: u32,
    pub y: u32,
}

fn sq_diff(a: u32, b: u32) -> u64 {
    let d = if a > b { a - b } else { b - a };
    (d as u64) * (d as u64)
}

pub fn dist2(a: Point, b: Point) -> u64 {
    sq_diff(a.x, b.x) + sq_diff(a.y, b.y)
}
