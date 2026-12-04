//! Private whole-plan and teaching-witness checks for the separate grading image.

use crate::{Dir, FeatureKind, Game, Level, Push, Tile};

/// Accumulate the features occupied by the current position.
///
/// Called only by replay before the first move and after each legal move.
/// `hit` has one entry per level feature and keeps earlier true entries.
fn mark_touching(game: &Game<'_>, hit: &mut [bool]) {
    let level = game.level();
    let occupied = |cell| game.player() == cell || game.has_crate(cell);
    for (i, feature) in level.features.iter().enumerate() {
        match &feature.kind {
            FeatureKind::Plate(cell) => {
                if occupied(*cell) { hit[i] = true; }
            }
            FeatureKind::Gate(colour) => {
                if (0..level.cells()).any(|cell| level.tile(cell) == Tile::Gate(*colour) && occupied(cell)) {
                    hit[i] = true;
                }
            }
            FeatureKind::Water(_) => {}
        }
    }
}

/// The outcome of replaying a plan from the level's start.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Replay {
    /// Every character was a move and every move was legal.
    pub legal: bool,
    /// Moves applied before the first problem (all of them when `legal`).
    pub applied: usize,
    /// What stopped the replay, if anything.
    pub problem: Option<String>,
    /// The plan is legal and the level is won after its last move.
    pub won: bool,
    /// The number of moves in the plan.
    pub length: usize,
    /// Labels of the level's features the plan touched, in level order.
    pub touched: Vec<String>,
}

/// Replays a plan (a string over `udlr`) from the level's start.
pub fn replay(level: &Level, plan: &str) -> Replay {
    let mut game = Game::new(level);
    let mut hit = vec![false; level.features.len()];
    mark_touching(&game, &mut hit);
    let mut applied = 0;
    let mut problem = None;
    for (i, ch) in plan.chars().enumerate() {
        let dir = match Dir::from_char(ch) {
            Some(d) => d,
            None => {
                problem = Some(format!("character {} is not one of u, d, l, r", i + 1));
                break;
            }
        };
        match game.step(dir) {
            Ok(step) => {
                applied += 1;
                mark_touching(&game, &mut hit);
                if let Some(Push { sank: Some(w), .. }) = step.push {
                    for (k, f) in level.features.iter().enumerate() {
                        if let FeatureKind::Water(cells) = &f.kind {
                            if cells.contains(&w) {
                                hit[k] = true;
                            }
                        }
                    }
                }
            }
            Err(b) => {
                problem = Some(format!("move {} ({}): {}", i + 1, ch, b));
                break;
            }
        }
    }
    let legal = problem.is_none();
    Replay {
        legal,
        applied,
        won: legal && game.is_won(),
        problem,
        length: plan.chars().count(),
        touched: level
            .features
            .iter()
            .zip(hit)
            .filter(|(_, h)| *h)
            .map(|(f, _)| f.label.clone())
            .collect(),
    }
}
