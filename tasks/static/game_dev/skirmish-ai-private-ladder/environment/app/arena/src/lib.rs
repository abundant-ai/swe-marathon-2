//! Plays Veinfront games between two AI modules, each in its own `seat-host` process, and runs
//! single review turns. `docs/BOT_INTERFACE.md` is the contract this implements.

use std::io::{self, BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{channel, Receiver, RecvTimeoutError};
use std::thread;
use std::time::{Duration, Instant};
use veinfront::{map_text, order_text, parse_board, parse_orders, parse_view, terrain_text, turn_text, Board, Map, Order, State};

/// Fuel for the first `sk_init` of a game or of a review position.
pub const FUEL_FIRST_INIT: u64 = 1_000_000_000;
/// Fuel for each game `sk_turn`, and for an `sk_init` after a trap.
pub const FUEL_TURN: u64 = 200_000_000;
/// Fuel for the `sk_turn` of a review position, for each turn of its horizon.
pub const FUEL_REVIEW_PER_TURN: u64 = 1_000_000_000;
/// Linear memory limit of an instance.
pub const MEMORY_MIB: u64 = 256;
/// A call still running after this much wall time is ended by its seat-host and counted as a
/// trap; the last offer of the call stands.
pub const WALL_LIMIT: Duration = Duration::from_secs(10);
/// A seat whose calls reach the wall limit this many times in one game forfeits it.
pub const WALL_STRIKES: u32 = 3;
/// All of one seat's calls in one game together may take this much wall time; a seat whose calls
/// go past it forfeits the game. Starting a seat-host and loading its module is not counted.
pub const GAME_WALL: Duration = Duration::from_secs(60);
/// A seat-host must have loaded its module (or found that it does not load) within this time of
/// starting; one that has not is a fault of the machine, and the game is not played.
pub const READY_LIMIT: Duration = Duration::from_secs(60);
/// A seat-host ends every call itself at its wall-time limit. One that has not answered this long
/// after the limit, that exits, or that answers out of protocol is a fault of the machine: the
/// game or position is not played to a result.
pub const ANSWER_GRACE: Duration = Duration::from_secs(60);

/// The two seats' random-stream seeds for a game seed, in `arena play` and in the sign-off
/// alike. A review position uses seat 0's.
pub fn seat_seeds(seed: u64) -> [u64; 2] {
    let mix = |mut z: u64| {
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
        z ^ (z >> 31)
    };
    [mix(seed.wrapping_mul(2).wrapping_add(1)), mix(seed.wrapping_mul(2).wrapping_add(2))]
}

/// A fault of the machine (a seat-host that exits, hangs or breaks the protocol): never a result
/// of the module.
pub fn fault(msg: String) -> io::Error {
    io::Error::other(format!("machine fault: {msg}"))
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Status {
    Ok,
    Trapped,
    OutOfFuel,
    NotLoaded,
    NoInstance,
    WallLimit,
    OverBudget,
}

impl Status {
    pub fn name(self) -> &'static str {
        match self {
            Status::Ok => "ok",
            Status::Trapped => "trapped",
            Status::OutOfFuel => "out-of-fuel",
            Status::NotLoaded => "not-loaded",
            Status::NoInstance => "no-instance",
            Status::WallLimit => "wall-limit",
            Status::OverBudget => "over-budget",
        }
    }
}

#[derive(Clone, Debug)]
pub struct Reply {
    pub status: Status,
    pub fuel_used: u64,
    /// Wall time of the call, as the seat-host measured it around the module's own work.
    pub wall: Duration,
    /// The last commit of the call, if the module made one.
    pub commit: Option<Vec<u8>>,
}

/// What a seat-host says: `ready` once its module is loaded, then one reply per call.
enum Said {
    Ready,
    Reply(Reply),
    End(String),
}

fn read_ready(r: &mut impl BufRead) -> bool {
    let mut line = String::new();
    matches!(r.read_line(&mut line), Ok(n) if n > 0) && line.trim_end() == "ready"
}

fn read_reply(r: &mut impl BufRead) -> Result<Reply, String> {
    let mut line = String::new();
    match r.read_line(&mut line) {
        Ok(0) => return Err("the seat-host exited".to_string()),
        Ok(_) => {}
        Err(e) => return Err(format!("reading the seat-host: {e}")),
    }
    let bad = || format!("the seat-host answered out of protocol: {:?}", line.trim_end());
    let w: Vec<&str> = line.split_whitespace().collect();
    if w.len() != 5 || w[0] != "done" {
        return Err(bad());
    }
    let status = match w[1] {
        "ok" => Status::Ok,
        "trapped" => Status::Trapped,
        "out-of-fuel" => Status::OutOfFuel,
        "wall-limit" => Status::WallLimit,
        "not-loaded" => Status::NotLoaded,
        "no-instance" => Status::NoInstance,
        _ => return Err(bad()),
    };
    let fuel_used = w[2].parse().map_err(|_| bad())?;
    let wall_us: u64 = w[3].parse().map_err(|_| bad())?;
    let len: i64 = w[4].parse().map_err(|_| bad())?;
    if len > 65_536 {
        return Err(bad());
    }
    let commit = if len >= 0 {
        let mut buf = vec![0u8; len as usize];
        r.read_exact(&mut buf).map_err(|e| format!("reading a commit from the seat-host: {e}"))?;
        Some(buf)
    } else {
        None
    };
    Ok(Reply { status, fuel_used, wall: Duration::from_micros(wall_us), commit })
}

/// How a seat runs its module.
#[derive(Clone, Copy, Debug, Default)]
pub struct SeatOptions {
    /// The module file was written by `seat-host --compile` on this machine.
    pub precompiled: bool,
    /// The wall time all of the seat's calls may take together (a game: `GAME_WALL`).
    pub budget: Option<Duration>,
}

/// One seat: a `seat-host` process running one module.
pub struct Seat {
    host: String,
    module: String,
    seed: u64,
    show_log: bool,
    opts: SeatOptions,
    child: Option<Child>,
    stdin: Option<ChildStdin>,
    rx: Option<Receiver<Said>>,
    sent: Option<(Instant, Duration)>,
    pub stats: SeatStats,
}

#[derive(Clone, Debug, Default)]
pub struct SeatStats {
    pub calls: u32,
    pub ok: u32,
    pub trapped: u32,
    pub out_of_fuel: u32,
    pub wall_limit: u32,
    pub not_loaded: bool,
    pub turn_fuel_max: u64,
    pub turn_fuel_total: u64,
    pub turns: u32,
    /// Wall time of all calls so far.
    pub wall: Duration,
    /// The calls went past the seat's wall budget.
    pub over_budget: bool,
}

impl Seat {
    pub fn new(host: &str, module: &str, seed: u64, show_log: bool, opts: SeatOptions) -> io::Result<Seat> {
        let mut s = Seat {
            host: host.to_string(),
            module: module.to_string(),
            seed,
            show_log,
            opts,
            child: None,
            stdin: None,
            rx: None,
            sent: None,
            stats: SeatStats::default(),
        };
        s.spawn()?;
        Ok(s)
    }

    /// Starts a seat-host and waits until it has loaded its module.
    fn spawn(&mut self) -> io::Result<()> {
        let mut cmd = Command::new(&self.host);
        cmd.arg("--memory-mib").arg(MEMORY_MIB.to_string()).arg("--seed").arg(self.seed.to_string());
        if self.opts.precompiled {
            cmd.arg("--precompiled");
        }
        let mut child = cmd
            .arg(&self.module)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(if self.show_log { Stdio::inherit() } else { Stdio::null() })
            .spawn()?;
        let stdout = child.stdout.take().expect("piped");
        let (tx, rx) = channel();
        thread::spawn(move || {
            let mut r = BufReader::new(stdout);
            if !read_ready(&mut r) {
                let _ = tx.send(Said::End("the seat-host exited before it was ready".to_string()));
                return;
            }
            if tx.send(Said::Ready).is_err() {
                return;
            }
            loop {
                let said = match read_reply(&mut r) {
                    Ok(rep) => Said::Reply(rep),
                    Err(e) => Said::End(e),
                };
                let end = matches!(said, Said::End(_));
                if tx.send(said).is_err() || end {
                    break;
                }
            }
        });
        self.stdin = child.stdin.take();
        self.child = Some(child);
        let ready = matches!(rx.recv_timeout(READY_LIMIT), Ok(Said::Ready));
        self.rx = Some(rx);
        if !ready {
            self.kill();
            return Err(fault(format!("the seat-host for {} did not load its module within {} s", self.module, READY_LIMIT.as_secs())));
        }
        Ok(())
    }

    fn kill(&mut self) {
        self.stdin = None;
        if let Some(mut c) = self.child.take() {
            let _ = c.kill();
            let _ = c.wait();
        }
        self.rx = None;
    }

    /// The wall time the next call may take: the per-call limit, or what is left of the seat's
    /// budget when that is less.
    fn call_limit(&self) -> Duration {
        let left = self.opts.budget.map(|b| b.saturating_sub(self.stats.wall));
        left.map_or(WALL_LIMIT, |l| l.min(WALL_LIMIT)).max(Duration::from_millis(1))
    }

    /// Sends one call. `kind` is "init" or "turn".
    pub fn send(&mut self, kind: &str, turn: u32, fuel: u64, input: &[u8]) -> io::Result<()> {
        let limit = self.call_limit();
        let stdin = self.stdin.as_mut().ok_or_else(|| fault("the seat-host is not running".to_string()))?;
        let head = format!("{kind} {turn} {fuel} {} {}\n", input.len(), limit.as_millis());
        self.sent = Some((Instant::now(), limit));
        // A host that has exited cannot take the call; recv reports it as a fault.
        let _ = stdin.write_all(head.as_bytes()).and_then(|_| stdin.write_all(input)).and_then(|_| stdin.flush());
        Ok(())
    }

    /// Waits for the answer to the last call. The seat-host meters the call and ends it at its
    /// wall-time limit, keeping the last offer; a limit reached with less than the per-call
    /// limit left of the seat's budget means the seat went past its budget. A seat-host that
    /// exits, answers out of protocol or does not answer is a fault of the machine.
    pub fn recv(&mut self) -> io::Result<Reply> {
        let rx = self.rx.as_ref().ok_or_else(|| fault("the seat-host is not running".to_string()))?;
        let (sent, limit) = self.sent.take().unwrap_or((Instant::now(), WALL_LIMIT));
        let deadline = sent + limit + ANSWER_GRACE;
        let mut rep = match rx.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
            Ok(Said::Reply(rep)) => rep,
            Ok(Said::Ready) => {
                self.kill();
                return Err(fault("the seat-host said ready twice".to_string()));
            }
            Ok(Said::End(e)) => {
                self.kill();
                return Err(fault(e));
            }
            Err(RecvTimeoutError::Disconnected) => {
                self.kill();
                return Err(fault("the seat-host exited".to_string()));
            }
            Err(RecvTimeoutError::Timeout) => {
                self.kill();
                return Err(fault(format!("the seat-host did not answer within {} s of the call's limit", ANSWER_GRACE.as_secs())));
            }
        };
        self.stats.wall += rep.wall.min(limit);
        if rep.status == Status::WallLimit && limit < WALL_LIMIT {
            rep.status = Status::OverBudget;
        }
        let s = &mut self.stats;
        s.calls += 1;
        match rep.status {
            Status::Ok => s.ok += 1,
            Status::Trapped => s.trapped += 1,
            Status::OutOfFuel => s.out_of_fuel += 1,
            Status::WallLimit => s.wall_limit += 1,
            Status::OverBudget => s.over_budget = true,
            Status::NotLoaded => s.not_loaded = true,
            Status::NoInstance => {}
        }
        Ok(rep)
    }

    /// Whether this seat has lost the game by its calls' wall time.
    pub fn forfeits(&self) -> bool {
        self.stats.wall_limit >= WALL_STRIKES || self.stats.over_budget
    }
}

impl Drop for Seat {
    fn drop(&mut self) {
        self.kill();
    }
}

#[derive(Clone, Debug)]
pub struct GameResult {
    /// Winning seat, or None for a draw.
    pub winner: Option<u8>,
    /// "hearth", "turn-limit" or "forfeit".
    pub reason: &'static str,
    /// Number of turns played.
    pub turns: u32,
    pub stats: [SeatStats; 2],
    pub replay: String,
}

/// Plays one game. `modules[s]` plays seat `s`; `seeds[s]` fixes that seat's random stream.
/// `precompiled`: both module files were written by `seat-host --compile` on this machine.
pub fn play(host: &str, modules: [&str; 2], seeds: [u64; 2], map: &Map, show_log: bool, precompiled: bool) -> io::Result<GameResult> {
    let board = &map.board;
    let mut state = State::new(map);
    let opts = SeatOptions { precompiled, budget: Some(GAME_WALL) };
    let mut seats = [Seat::new(host, modules[0], seeds[0], show_log, opts)?, Seat::new(host, modules[1], seeds[1], show_log, opts)?];
    let terrain = [terrain_text(board, 0), terrain_text(board, 1)];
    let mut live = [false; 2];
    let mut first = [true; 2];
    let mut loaded = [true; 2];
    let mut replay = map_text(map);
    let mut forfeit: Option<[bool; 2]> = None;
    while state.outcome.is_none() {
        let turn = state.turn;
        let mut sent = [false; 2];
        for s in 0..2 {
            if loaded[s] && !live[s] {
                let fuel = if first[s] { FUEL_FIRST_INIT } else { FUEL_TURN };
                first[s] = false;
                seats[s].send("init", turn, fuel, terrain[s].as_bytes())?;
                sent[s] = true;
            }
        }
        for s in 0..2 {
            if sent[s] {
                let r = seats[s].recv()?;
                match r.status {
                    Status::Ok => live[s] = true,
                    Status::NotLoaded => loaded[s] = false,
                    _ => {}
                }
            }
        }
        let out = [0, 1].map(|s| seats[s].forfeits());
        if out[0] || out[1] {
            forfeit = Some(out);
            break;
        }
        let mut orders: [Vec<(usize, Order)>; 2] = [Vec::new(), Vec::new()];
        let mut sent = [false; 2];
        for s in 0..2 {
            if live[s] {
                let text = turn_text(board, &state, s as u8, None);
                seats[s].send("turn", turn, FUEL_TURN, text.as_bytes())?;
                sent[s] = true;
            }
        }
        for s in 0..2 {
            if sent[s] {
                let r = seats[s].recv()?;
                let st = &mut seats[s].stats;
                st.turns += 1;
                st.turn_fuel_total += r.fuel_used;
                st.turn_fuel_max = st.turn_fuel_max.max(r.fuel_used);
                if let Some(c) = &r.commit {
                    orders[s] = parse_orders(board, s as u8, &String::from_utf8_lossy(c));
                }
                if r.status != Status::Ok {
                    live[s] = false;
                }
            }
        }
        let out = [0, 1].map(|s| seats[s].forfeits());
        if out[0] || out[1] {
            forfeit = Some(out);
            break;
        }
        let eff = state.step(board, [&orders[0], &orders[1]]);
        replay.push_str(&format!("turn {turn}\n"));
        for (s, list) in eff.iter().enumerate() {
            for &(c, o) in list {
                let (q, r) = board.coords[c];
                replay.push_str(&format!("{s} {q} {r} {}\n", order_text(o)));
            }
        }
    }
    let (winner, reason) = match (forfeit, state.outcome) {
        (Some([true, true]), _) => (None, "forfeit"),
        (Some([true, false]), _) => (Some(1), "forfeit"),
        (Some(_), _) => (Some(0), "forfeit"),
        (None, Some(o)) => (o.winner, if o.reason == veinfront::EndReason::Hearth { "hearth" } else { "turn-limit" }),
        (None, None) => unreachable!(),
    };
    let w = winner.map(|s| s.to_string()).unwrap_or_else(|| "draw".to_string());
    replay.push_str(&format!("result {w} {reason}\n"));
    for (s, seat) in seats.iter_mut().enumerate() {
        seat.stats.not_loaded = !loaded[s];
    }
    Ok(GameResult { winner, reason, turns: state.turn - 1, stats: [seats[0].stats.clone(), seats[1].stats.clone()], replay })
}

/// A review position file: a board text followed by a turn text whose side to move is "me".
pub fn parse_position(text: &str) -> Result<(Board, State, u32), String> {
    let at = text.find("\nturn ").ok_or("a position needs a board and a turn text")?;
    let board = parse_board(&text[..at])?;
    let view = parse_view(&board, &text[at + 1..])?;
    let horizon = view.review.ok_or("a position needs a `review` line")?;
    Ok((board, view.state, horizon))
}

#[derive(Clone, Debug)]
pub struct ReviewResult {
    pub init: Reply,
    pub turn: Option<Reply>,
    /// The committed orders after validation, as the rules read them.
    pub orders: Vec<(usize, Order)>,
}

/// Runs one review position: a fresh instance, `sk_init` with the board, then one `sk_turn`.
pub fn review(host: &str, module: &str, seed: u64, board: &Board, state: &State, horizon: u32, show_log: bool, precompiled: bool) -> io::Result<ReviewResult> {
    let mut seat = Seat::new(host, module, seed, show_log, SeatOptions { precompiled, budget: None })?;
    seat.send("init", state.turn, FUEL_FIRST_INIT, terrain_text(board, 0).as_bytes())?;
    let init = seat.recv()?;
    if init.status != Status::Ok {
        return Ok(ReviewResult { init, turn: None, orders: Vec::new() });
    }
    let fuel = FUEL_REVIEW_PER_TURN * u64::from(horizon.clamp(1, 3));
    seat.send("turn", state.turn, fuel, turn_text(board, state, 0, Some(horizon)).as_bytes())?;
    let turn = seat.recv()?;
    let parsed = turn.commit.as_ref().map(|c| parse_orders(board, 0, &String::from_utf8_lossy(c))).unwrap_or_default();
    let orders = state.validate(board, 0, &parsed).0;
    Ok(ReviewResult { init, turn: Some(turn), orders })
}

/// Writes a seat's statistics as a JSON object.
pub fn stats_json(s: &SeatStats) -> String {
    format!(
        "{{\"calls\":{},\"ok\":{},\"trapped\":{},\"out_of_fuel\":{},\"wall_limit\":{},\"over_budget\":{},\"not_loaded\":{},\"turns\":{},\"turn_fuel_max\":{},\"turn_fuel_total\":{},\"wall_ms\":{}}}",
        s.calls,
        s.ok,
        s.trapped,
        s.out_of_fuel,
        s.wall_limit,
        s.over_budget,
        s.not_loaded,
        s.turns,
        s.turn_fuel_max,
        s.turn_fuel_total,
        s.wall.as_millis()
    )
}
