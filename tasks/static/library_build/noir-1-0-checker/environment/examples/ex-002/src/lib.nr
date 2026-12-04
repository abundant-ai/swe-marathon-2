mod geometry;

use geometry::{Point, dist2};

// Squared distance between the two closest of three points.
pub fn closest(a: Point, b: Point, c: Point) -> u64 {
    let ab = dist2(a, b);
    let bc = dist2(b, c);
    let ca = dist2(c, a);
    let m = if ab < bc { ab } else { bc };
    if m < ca { m } else { ca }
}
