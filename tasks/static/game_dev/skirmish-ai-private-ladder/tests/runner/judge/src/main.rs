//! judge: one sign-off game or one blunder-book position, as JSON on standard output.
//!
//!   judge play --host H --map MAP --seat0 A --seat1 B --seed N [--precompiled]
//!   judge review --host H --bot BOT --pos POS --value V --seed N [--precompiled]
//!
//! With `--precompiled`, the modules are files written by `seat-host --compile` on this machine.
//!
//! `review` plays the position's review turn, then takes the orders that stand after
//! validation and finds the least material the other side can leave the module with, over every
//! order list the other side could give (SIGNOFF.md section 2). The orders are sound when that
//! is the position's value V. A reply set that cannot be enumerated, or a reply that does
//! better than V allows, means the position or its value is wrong: exit status 3.

use arena::{parse_position, play, review, stats_json};
use std::collections::HashMap;
use std::process::ExitCode;
use veinfront::{material_diff, parse_map, Board, Order, State};

const REPLY_LIMIT: u64 = 5_000_000;

fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

/// The least material for side 0 over every order list side 1 could give.
fn worst_reply(board: &Board, st: &State, mine: &[(usize, Order)]) -> Option<i32> {
    let pieces: Vec<usize> = (0..board.len()).filter(|&c| matches!(st.cells[c], Some(p) if p.owner == 1)).collect();
    let opts: Vec<Vec<Order>> = pieces.iter().map(|&c| st.candidate_orders(board, c)).collect();
    let mut total: u64 = 1;
    for o in &opts {
        total = total.checked_mul(o.len() as u64)?;
    }
    if total > REPLY_LIMIT {
        return None;
    }
    let mut idx = vec![0usize; pieces.len()];
    let mut worst = i32::MAX;
    let mut seen: HashMap<Vec<(usize, Order)>, ()> = HashMap::new();
    loop {
        let list: Vec<(usize, Order)> = pieces.iter().enumerate().map(|(i, &c)| (c, opts[i][idx[i]])).collect();
        let eff = st.validate(board, 1, &list).0;
        if seen.insert(eff.clone(), ()).is_none() {
            let mut s = st.clone();
            s.step(board, [mine, &eff]);
            worst = worst.min(material_diff(&s, 0));
        }
        let mut k = 0;
        loop {
            if k == idx.len() {
                return Some(worst);
            }
            idx[k] += 1;
            if idx[k] < opts[k].len() {
                break;
            }
            idx[k] = 0;
            k += 1;
        }
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let need = |name: &str| arg(&args, name).unwrap_or_else(|| panic!("missing {name}"));
    let seed: u64 = need("--seed").parse().expect("--seed");
    let host = need("--host");
    let precompiled = args.iter().any(|a| a == "--precompiled");
    match args.first().map(String::as_str) {
        Some("play") => {
            let map = parse_map(&std::fs::read_to_string(need("--map")).expect("map")).expect("map");
            let (a, b) = (need("--seat0"), need("--seat1"));
            let seeds = [seed.wrapping_mul(2).wrapping_add(1), seed.wrapping_mul(2).wrapping_add(2)];
            let res = match play(&host, [&a, &b], seeds, &map, false, precompiled) {
                Ok(r) => r,
                Err(e) => {
                    eprintln!("judge: {e}");
                    return ExitCode::from(2);
                }
            };
            let w = res.winner.map(|s| s.to_string()).unwrap_or_else(|| "null".to_string());
            println!(
                "{{\"winner\":{w},\"reason\":\"{}\",\"turns\":{},\"seats\":[{},{}]}}",
                res.reason,
                res.turns,
                stats_json(&res.stats[0]),
                stats_json(&res.stats[1])
            );
            ExitCode::SUCCESS
        }
        Some("review") => {
            let text = std::fs::read_to_string(need("--pos")).expect("position");
            let (board, state, horizon) = parse_position(&text).expect("position");
            let value: i32 = need("--value").parse().expect("--value");
            let res = match review(&host, &need("--bot"), seed, &board, &state, horizon, false, precompiled) {
                Ok(r) => r,
                Err(e) => {
                    eprintln!("judge: {e}");
                    return ExitCode::from(2);
                }
            };
            let Some(worst) = worst_reply(&board, &state, &res.orders) else {
                eprintln!("judge: the reply set of this position is too large");
                return ExitCode::from(3);
            };
            if worst > value {
                eprintln!("judge: a reply leaves {worst}, above the position's value {value}");
                return ExitCode::from(3);
            }
            let turn = res.turn.as_ref().map(|t| format!("\"{}\"", t.status.name())).unwrap_or_else(|| "null".to_string());
            let fuel = res.turn.as_ref().map(|t| t.fuel_used).unwrap_or(0);
            println!(
                "{{\"init\":\"{}\",\"turn\":{turn},\"fuel\":{fuel},\"orders\":{},\"worst\":{worst},\"value\":{value},\"sound\":{}}}",
                res.init.status.name(),
                res.orders.len(),
                worst == value
            );
            ExitCode::SUCCESS
        }
        _ => {
            eprintln!("usage: judge play|review ...");
            ExitCode::from(2)
        }
    }
}
