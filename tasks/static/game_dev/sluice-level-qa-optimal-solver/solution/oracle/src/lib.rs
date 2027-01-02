//! A level checker for Sluice: verdict, par plan and teaching checks for one level.
//!
//! The par search is A* over positions after each push, guided by a slide-aware assignment
//! bound (bound.rs) and pruned only by rules that hold under every mechanic: a position is
//! dropped when no assignment of crates to targets is possible in the relaxed rules, counting
//! crates that can never move again. The same search, kept away from a feature's cells, answers
//! each teaching check: a plan found is the witness, and an exhausted search proves the feature
//! is needed.

pub mod board;
pub mod bound;
pub mod search;

use board::{Board, Forbid, FeatureKind, Key, DIRS, NONE, T_GATE, T_WALL, T_WATER};
use bound::Bound;
use search::{Guide, Options, Outcome, Search};

pub fn full_options() -> Options {
    Options {
        guide: Guide::Matching,
        prune: true,
        frozen: true,
        max_expansions: u64::MAX,
        max_positions: 5_000_000,
        exhaust: false,
        weight: 1,
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Answer {
    Unknown,
    Needed,
    Skippable(String),
}

#[derive(Clone, Debug)]
pub struct Report {
    pub verdict: &'static str,
    pub plan: Option<String>,
    pub features: Vec<(String, Answer)>,
}

impl Report {
    pub fn unknown(b: &Board) -> Report {
        Report {
            verdict: "unknown",
            plan: None,
            features: b.features.iter().map(|(l, _)| (l.clone(), Answer::Unknown)).collect(),
        }
    }

    pub fn to_json(&self) -> String {
        let mut s = format!("{{\"verdict\":\"{}\"", self.verdict);
        if let Some(p) = &self.plan {
            s.push_str(&format!(",\"plan\":\"{}\"", p));
        }
        s.push_str(",\"features\":{");
        for (i, (label, a)) in self.features.iter().enumerate() {
            if i > 0 {
                s.push(',');
            }
            match a {
                Answer::Unknown => s.push_str(&format!("\"{}\":{{\"answer\":\"unknown\"}}", label)),
                Answer::Needed => s.push_str(&format!("\"{}\":{{\"answer\":\"needed\"}}", label)),
                Answer::Skippable(p) => {
                    s.push_str(&format!("\"{}\":{{\"answer\":\"skippable\",\"plan\":\"{}\"}}", label, p))
                }
            }
        }
        s.push_str("}}");
        s
    }
}

/// Whether a plan, replayed from the start, ever touches the cells a constraint keeps away from.
pub fn plan_touches(b: &Board, plan: &[u8], forbid: &Forbid) -> bool {
    let mut key = b.start;
    let touches = |k: &Key| {
        forbid.occupy.get(k.player as usize) || k.crates().iter().any(|&c| forbid.occupy.get(c as usize))
    };
    if touches(&key) {
        return true;
    }
    let none = Forbid::default();
    for &m in plan {
        let k = DIRS.iter().position(|d| d.2 == m).expect("plan letters are udlr");
        let q = b.nbr[key.player as usize][k];
        if q == NONE {
            return true;
        }
        let occ = b.occupancy(&key);
        if occ.get(q as usize) {
            let before = key.water;
            key = match b.push(&key, &occ, key.player as usize, k, &none) {
                Some(n) => n,
                None => return true,
            };
            if key.water != before {
                let changed = before ^ key.water;
                for (i, &c) in b.water_cells.iter().enumerate() {
                    if (changed >> (2 * i)) & 3 != 0 && forbid.sink.get(c as usize) {
                        return true;
                    }
                }
            }
        } else {
            let q = q as usize;
            if b.tile[q] == T_WALL || (b.tile[q] == T_WATER && b.depth(&key, q) > 0) {
                return true;
            }
            if b.tile[q] == T_GATE {
                let pressed = b.crate_pressed(&key)
                    | if b.tile[key.player as usize] == board::T_PLATE { 1 << b.colour[key.player as usize] } else { 0 };
                if pressed >> b.colour[q] & 1 == 0 {
                    return true;
                }
            }
            key.player = q as u16;
        }
        if touches(&key) {
            return true;
        }
    }
    false
}

/// Checks one level. `emit` receives each improved report as soon as it is known.
pub fn check(text: &str, opts: &Options, emit: &mut dyn FnMut(&Report)) -> Result<Report, String> {
    let b = Board::parse(text)?;
    let bound = Bound::new(&b);
    let mut report = Report::unknown(&b);
    emit(&report);
    let mut main = Search::new(&b, &bound, Forbid::default(), opts.clone());
    let par_plan = match main.run() {
        Outcome::Solved { plan, .. } => {
            report.verdict = "solvable";
            let p = String::from_utf8(plan.clone()).unwrap();
            report.plan = Some(p);
            emit(&report);
            Some(plan)
        }
        Outcome::Unsolvable => {
            report.verdict = "unsolvable";
            for f in report.features.iter_mut() {
                f.1 = Answer::Needed;
            }
            emit(&report);
            return Ok(report);
        }
        Outcome::GaveUp => None,
    };
    let kinds: Vec<FeatureKind> = b.features.iter().map(|(_, k)| k.clone()).collect();
    for (i, kind) in kinds.iter().enumerate() {
        let forbid = b.forbid_for(kind);
        if let Some(p) = &par_plan {
            if !plan_touches(&b, p, &forbid) {
                report.features[i].1 = Answer::Skippable(String::from_utf8(p.clone()).unwrap());
                emit(&report);
                continue;
            }
        }
        // any valid plan that avoids the feature is a witness, so this search need not be shortest
        let mut wopts = opts.clone();
        wopts.weight = 4;
        let mut s = Search::new(&b, &bound, forbid, wopts);
        match s.run() {
            Outcome::Solved { plan, .. } => {
                report.features[i].1 = Answer::Skippable(String::from_utf8(plan).unwrap());
            }
            Outcome::Unsolvable => report.features[i].1 = Answer::Needed,
            Outcome::GaveUp => {}
        }
        emit(&report);
    }
    Ok(report)
}
