mod rates;
mod staff;

use rates::{base_rate, overtime_rate};
use staff::Employee;

// Total pay for a week: base hours at the base rate, the rest at overtime.
pub fn weekly_pay(e: Employee, hours: u32) -> u64 {
    let base = if hours > 40 { 40 } else { hours };
    let extra = hours - base;
    (base as u64) * base_rate(e.band) + (extra as u64) * rates::bonus(e.band)
}
