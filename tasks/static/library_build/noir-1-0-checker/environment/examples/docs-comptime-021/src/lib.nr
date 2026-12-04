#[validate(MyType::check)]
struct MyType {
    x: u32,
}

impl MyType {
    fn check(self) {
        assert(self.x < 100);
    }
}

comptime fn validate(_s: TypeDefinition, method: FunctionDefinition) {
    // `method` is the resolved definition of `MyType::check`, so its signature can be inspected.
    assert(method.parameters().len() == 1);
}
