//! Separate-image extension of the ordinary single-move game API.

#[path = "lib.rs"]
mod rules;
pub use rules::*;
mod validation;
pub use validation::{replay, Replay};
