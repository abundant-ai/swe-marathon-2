//! judge: one sign-off game or one blunder-book position, as JSON on standard output.
//!
//!   judge play --host H --map MAP --seat0 A --seat1 B --seed N [--precompiled]
//!   judge review --host H --bot BOT --pos POS --value V --seed N [--precompiled]
//!
//! With `--precompiled`, the modules are files written by `seat-host --compile` on this machine.
//! Seeds map to the seats' random streams as in `arena` (`arena::seat_seeds`; a review uses seat
//! 0's).
//!
//! `review` plays the position's review turn, takes the orders that stand after validation, and
//! decides by exact search whether the material they guarantee over the position's horizon,
//! against every reply (SIGNOFF.md section 2), is the position's value V. Their guarantee is
//! never above V when V is right: a guarantee above V, or a position too large to search, means
//! the position or its value is wrong (exit status 3).
//!
//! A seat-host that exits, hangs or breaks the protocol, on either seat, is a fault of the
//! machine: exit status 2, and nothing is printed.

mod maximin;

use arena::{parse_position, play, review, seat_seeds, stats_json};
use maximin::Searcher;
use std::process::ExitCode;
use veinfront::parse_map;

/// Most turn resolutions spent checking one position's orders.
const CHECK_STEP_LIMIT: u64 = 50_000_000;

fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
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
            let res = match play(&host, [&a, &b], seat_seeds(seed), &map, false, precompiled) {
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
            let res = match review(&host, &need("--bot"), seat_seeds(seed)[0], &board, &state, horizon, false, precompiled) {
                Ok(r) => r,
                Err(e) => {
                    eprintln!("judge: {e}");
                    return ExitCode::from(2);
                }
            };
            let mut search = Searcher::new(&board, CHECK_STEP_LIMIT);
            let checked = search.at_least(&state, &res.orders, horizon, value).and_then(|sound| {
                if sound {
                    search.at_least(&state, &res.orders, horizon, value + 1).map(|over| (true, over))
                } else {
                    Some((false, false))
                }
            });
            let Some((sound, over)) = checked else {
                eprintln!("judge: the position is too large to check");
                return ExitCode::from(3);
            };
            if over {
                eprintln!("judge: the orders guarantee more than the position's value {value}");
                return ExitCode::from(3);
            }
            let turn = res.turn.as_ref().map(|t| format!("\"{}\"", t.status.name())).unwrap_or_else(|| "null".to_string());
            let fuel = res.turn.as_ref().map(|t| t.fuel_used).unwrap_or(0);
            println!(
                "{{\"init\":\"{}\",\"turn\":{turn},\"fuel\":{fuel},\"orders\":{},\"horizon\":{horizon},\"value\":{value},\"sound\":{sound},\"steps\":{}}}",
                res.init.status.name(),
                res.orders.len(),
                search.steps
            );
            ExitCode::SUCCESS
        }
        _ => {
            eprintln!("usage: judge play|review ...");
            ExitCode::from(2)
        }
    }
}
