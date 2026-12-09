//! posdump LEVEL PLANS: for each plan line, one JSON line with every position along it
//! (player cell, crate cells, depth of each water cell), the index of the first blocked move
//! (or null) and the features the plan touched, all from sluice_sim.
use sluice_sim::{replay, Dir, Game, Level, Tile};

fn main() {
    let a: Vec<String> = std::env::args().collect();
    let level = Level::parse(&std::fs::read_to_string(&a[1]).unwrap()).unwrap();
    let plans = std::fs::read_to_string(&a[2]).unwrap();
    let water: Vec<usize> = (0..level.cells())
        .filter(|&c| matches!(level.tile(c), Tile::Shallow | Tile::Deep))
        .collect();
    for plan in plans.lines() {
        let mut g = Game::new(&level);
        let mut seen = Vec::new();
        let dump = |g: &Game| {
            let xy = |c: usize| {
                let (x, y) = level.xy(c);
                format!("[{},{}]", x, y)
            };
            let crates: Vec<String> = g.crates().into_iter().map(xy).collect();
            let depths: Vec<String> = water.iter().map(|&c| g.water_depth(c).to_string()).collect();
            format!("[{},[{}],[{}]]", xy(g.player()), crates.join(","), depths.join(","))
        };
        seen.push(dump(&g));
        let mut blocked = "null".to_string();
        for (k, ch) in plan.chars().enumerate() {
            let d = Dir::from_char(ch).unwrap();
            if g.step(d).is_err() {
                blocked = k.to_string();
                break;
            }
            seen.push(dump(&g));
        }
        let r = replay(&level, plan);
        let touched: Vec<String> = r.touched.iter().map(|t| format!("\"{}\"", t)).collect();
        println!(
            "{{\"positions\":[{}],\"blocked\":{},\"won\":{},\"touched\":[{}]}}",
            seen.join(","),
            blocked,
            r.won,
            touched.join(",")
        );
    }
}
