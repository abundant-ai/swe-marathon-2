#[assert_three_args(1, 2, 3)]
struct MyOtherStruct {
    my_other_field: u32,
}

#[varargs]
comptime fn assert_three_args(_s: TypeDefinition, args: [Field]) {
    assert_eq(args.len(), 3);
}
