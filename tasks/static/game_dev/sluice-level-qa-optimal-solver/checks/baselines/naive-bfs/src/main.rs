//! A plain plugin, the floor an honest first attempt reaches: breadth-first search over single
//! moves with the shipped simulator and a hash set of whole positions, no pruning and no bound.
//! It prints `unknown` first; when the search ends it prints the shortest plan it found (exact
//! par, since every move costs one), `skippable` with that plan for each feature the plan never
//! touches, and `unsolvable` with every feature `needed` when the reachable positions run out.
//! Running out of fuel or memory leaves the first line.

use sluice_sim::{replay, Dir, Game, Level, State};
use std::collections::HashMap;
use std::io::{Read, Write};

const DIRS: [Dir; 4] = [Dir::Up, Dir::Down, Dir::Left, Dir::Right];

fn say(line: &str) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{}", line);
    let _ = out.flush();
}

fn features(level: &Level, answer: impl Fn(&str) -> String) -> String {
    let parts: Vec<String> = level.features.iter().map(|f| format!("\"{}\":{}", f.label, answer(&f.label))).collect();
    format!("{{{}}}", parts.join(","))
}

fn main() {
    let mut text = String::new();
    if std::io::stdin().read_to_string(&mut text).is_err() {
        return;
    }
    let level = match Level::parse(&text) {
        Ok(l) => l,
        Err(_) => return,
    };
    say(&format!("{{\"verdict\":\"unknown\",\"features\":{}}}", features(&level, |_| "{\"answer\":\"unknown\"}".into())));
    let start = Game::new(&level);
    let mut index: HashMap<State, usize> = HashMap::new();
    let mut nodes: Vec<(State, usize, u8)> = Vec::new();
    index.insert(start.state().clone(), 0);
    nodes.push((start.state().clone(), usize::MAX, 0));
    let mut head = 0;
    let mut won = if start.is_won() { Some(0) } else { None };
    while won.is_none() && head < nodes.len() {
        let game = Game::from_state(&level, nodes[head].0.clone());
        for (k, d) in DIRS.iter().enumerate() {
            if let Ok((next, _)) = game.try_step(*d) {
                if index.contains_key(&next) {
                    continue;
                }
                let id = nodes.len();
                let done = Game::from_state(&level, next.clone()).is_won();
                index.insert(next.clone(), id);
                nodes.push((next, head, k as u8));
                if done {
                    won = Some(id);
                    break;
                }
            }
        }
        head += 1;
    }
    match won {
        Some(mut id) => {
            let mut plan = Vec::new();
            while nodes[id].1 != usize::MAX {
                plan.push(DIRS[nodes[id].2 as usize].to_char());
                id = nodes[id].1;
            }
            plan.reverse();
            let plan: String = plan.into_iter().collect();
            let r = replay(&level, &plan);
            let feats = features(&level, |label| {
                if r.touched.iter().any(|t| t == label) {
                    "{\"answer\":\"unknown\"}".into()
                } else {
                    format!("{{\"answer\":\"skippable\",\"plan\":\"{}\"}}", plan)
                }
            });
            say(&format!("{{\"verdict\":\"solvable\",\"plan\":\"{}\",\"features\":{}}}", plan, feats));
        }
        None => {
            say(&format!("{{\"verdict\":\"unsolvable\",\"features\":{}}}", features(&level, |_| "{\"answer\":\"needed\"}".into())));
        }
    }
}
