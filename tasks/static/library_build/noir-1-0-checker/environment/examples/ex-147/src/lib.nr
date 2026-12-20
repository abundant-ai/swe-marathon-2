// Builder chains: methods return the builder so calls can be chained.
pub struct Query {
    pub limit: u32,
    pub offset: u32,
}

impl Query {
    pub fn new() -> Query {
        Query { limit: 10, offset: 0 }
    }

    pub fn limit(self, n: u32) -> Query {
        Query { limit: n, offset: self.offset }
    }

    pub fn skip(self, n: u32) -> Query {
        Query { limit: self.limit, offset: self.offset + n }
    }
}

pub fn page(n: u32) -> Query {
    Query::new().limit(n, 5).skip(n * 2)
}

pub fn page2(n: u32) -> Query {
    Query::new().limit(n).skip()
}

pub fn first_page() -> u32 {
    let q = Query::new();
    let total = q.limit + q.offset;
    q.limit(3).limit
}
