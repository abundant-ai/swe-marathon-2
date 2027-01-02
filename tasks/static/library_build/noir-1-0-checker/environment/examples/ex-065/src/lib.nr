#[assert_field_is_type(quote { i32 }.as_type())]
struct MyStruct {
    my_field: i32,
}

comptime fn assert_field_is_type(s: TypeDefinition, typ: Type) {
    // Assert the first field in `s` has type `typ`
    let fields = s.fields([]);
    assert_eq(fields[0].typ(), typ);
}
