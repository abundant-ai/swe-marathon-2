//! Veinfront: the board, the pieces, the rules of one turn and the text formats that the
//! game and its AI modules exchange. `docs/RULES.md` and `docs/BOT_INTERFACE.md` describe the
//! same things in prose; where the two differ, the documents are the contract.
//!
//! The crate uses the standard library only and builds both natively and for wasm32-wasip1.

pub mod board;
pub mod rules;
pub mod text;

pub use board::{hex_distance, Board, Map, Terrain, DIRS, DIR_NAMES};
pub use rules::{
    material, material_diff, EndReason, Kind, Order, Outcome, Piece, State, HEARTH_INCOME, NEUTRAL,
    START_ORE, SUPPLY_CAP, TURN_LIMIT,
};
pub use text::{
    format_orders, map_text, order_text, parse_board, parse_map, parse_orders, parse_view,
    terrain_text, turn_text, View,
};
