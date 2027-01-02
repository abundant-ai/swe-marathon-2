// Fee schedules for a message relay. Two schedules were pasted for the same route.
pub trait Fee {
    fn fee(self) -> u64;
}

pub struct Route {
    pub hops: u64,
}

impl Fee for Route {
    fn fee(self) -> u64 {
        self.hops * 3
    }
}

impl Fee for Route {
    fn fee(self) -> u64 {
        self.hops * 4
    }
}

pub fn quote_fee(r: Route) -> u64 {
    r.fee() + 1
}
