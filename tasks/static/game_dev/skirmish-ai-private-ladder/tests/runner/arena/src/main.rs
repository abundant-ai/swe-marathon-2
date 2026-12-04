//! arena: plays one Veinfront game between two AI modules, or runs one review turn.
//!
//!   arena play A.wasm B.wasm --map MAP [--seed N] [--replay FILE] [--log] [--json]
//!   arena review BOT.wasm POSITION [--seed N] [--log]
//!
//! A plays seat 0 and B seat 1. Each module runs in its own seat-host under the sign-off limits.
//! `--seed` fixes both seats' random streams (default 1). `--log` shows what the modules write
//! with `sk.log` and to standard output or error.

use arena::{parse_position, play, review, stats_json, SeatStats, GAME_WALL};
use std::path::PathBuf;
use std::process::ExitCode;
use veinfront::{format_orders, parse_map};

fn usage() -> ExitCode {
    eprintln!("usage: arena play A.wasm B.wasm --map MAP [--seed N] [--replay FILE] [--log] [--json]");
    eprintln!("       arena review BOT.wasm POSITION [--seed N] [--log]");
    ExitCode::from(2)
}

fn host_path() -> String {
    if let Ok(exe) = std::env::current_exe() {
        let beside: PathBuf = exe.with_file_name("seat-host");
        if beside.is_file() {
            return beside.to_string_lossy().into_owned();
        }
    }
    "/usr/local/bin/seat-host".to_string()
}

/// The two seats' stream seeds for a game seed.
fn seat_seeds(seed: u64) -> [u64; 2] {
    let mix = |mut z: u64| {
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
        z ^ (z >> 31)
    };
    [mix(seed.wrapping_mul(2).wrapping_add(1)), mix(seed.wrapping_mul(2).wrapping_add(2))]
}

fn describe(s: &SeatStats) -> String {
    if s.not_loaded {
        return "the module did not load; it held every turn".to_string();
    }
    format!(
        "{} turns, traps {}, out of fuel {}, wall limit {}, most fuel in a turn {}, mean {}, wall time {:.1} s of {} s{}",
        s.turns,
        s.trapped,
        s.out_of_fuel,
        s.wall_limit,
        s.turn_fuel_max,
        if s.turns > 0 { s.turn_fuel_total / s.turns as u64 } else { 0 },
        s.wall.as_secs_f64(),
        GAME_WALL.as_secs(),
        if s.over_budget { " (over: forfeited)" } else { "" }
    )
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let mut pos = Vec::new();
    let (mut map, mut seed, mut replay, mut log, mut json) = (None, 1u64, None, false, false);
    let mut k = 0;
    while k < args.len() {
        match args[k].as_str() {
            "--map" if k + 1 < args.len() => {
                map = Some(args[k + 1].clone());
                k += 1;
            }
            "--seed" if k + 1 < args.len() => {
                match args[k + 1].parse() {
                    Ok(v) => seed = v,
                    Err(_) => return usage(),
                }
                k += 1;
            }
            "--replay" if k + 1 < args.len() => {
                replay = Some(args[k + 1].clone());
                k += 1;
            }
            "--log" => log = true,
            "--json" => json = true,
            a if a.starts_with("--") => return usage(),
            a => pos.push(a.to_string()),
        }
        k += 1;
    }
    let host = host_path();
    match pos.first().map(String::as_str) {
        Some("play") if pos.len() == 3 => {
            let Some(map_path) = map else { return usage() };
            let text = match std::fs::read_to_string(&map_path) {
                Ok(t) => t,
                Err(e) => {
                    eprintln!("arena: cannot read {map_path}: {e}");
                    return ExitCode::from(2);
                }
            };
            let map = match parse_map(&text) {
                Ok(m) => m,
                Err(e) => {
                    eprintln!("arena: {map_path}: {e}");
                    return ExitCode::from(2);
                }
            };
            let res = match play(&host, [&pos[1], &pos[2]], seat_seeds(seed), &map, log, false) {
                Ok(r) => r,
                Err(e) => {
                    eprintln!("arena: {e}");
                    return ExitCode::from(2);
                }
            };
            if let Some(p) = replay {
                if let Err(e) = std::fs::write(&p, &res.replay) {
                    eprintln!("arena: cannot write {p}: {e}");
                    return ExitCode::from(2);
                }
            }
            if json {
                let w = res.winner.map(|s| s.to_string()).unwrap_or_else(|| "null".to_string());
                println!(
                    "{{\"winner\":{w},\"reason\":\"{}\",\"turns\":{},\"seats\":[{},{}]}}",
                    res.reason,
                    res.turns,
                    stats_json(&res.stats[0]),
                    stats_json(&res.stats[1])
                );
            } else {
                match res.winner {
                    Some(s) => println!("result: seat {s} ({}) wins ({}) after {} turns", pos[1 + s as usize], res.reason, res.turns),
                    None => println!("result: draw ({}) after {} turns", res.reason, res.turns),
                }
                println!("seat 0: {}", describe(&res.stats[0]));
                println!("seat 1: {}", describe(&res.stats[1]));
            }
            ExitCode::SUCCESS
        }
        Some("review") if pos.len() == 3 => {
            let text = match std::fs::read_to_string(&pos[2]) {
                Ok(t) => t,
                Err(e) => {
                    eprintln!("arena: cannot read {}: {e}", pos[2]);
                    return ExitCode::from(2);
                }
            };
            let (board, state, horizon) = match parse_position(&text) {
                Ok(p) => p,
                Err(e) => {
                    eprintln!("arena: {}: {e}", pos[2]);
                    return ExitCode::from(2);
                }
            };
            let res = match review(&host, &pos[1], seat_seeds(seed)[0], &board, &state, horizon, log, false) {
                Ok(r) => r,
                Err(e) => {
                    eprintln!("arena: {e}");
                    return ExitCode::from(2);
                }
            };
            println!("init: {} (fuel {})", res.init.status.name(), res.init.fuel_used);
            if let Some(t) = &res.turn {
                println!("turn: {} (fuel {})", t.status.name(), t.fuel_used);
                if t.commit.is_none() {
                    println!("no commit; every piece holds");
                }
            }
            println!("orders after validation:");
            print!("{}", format_orders(&board, &res.orders));
            ExitCode::SUCCESS
        }
        _ => usage(),
    }
}
