#[my_struct_attribute]
struct Foo {}

comptime fn my_struct_attribute(s: TypeDefinition) {
    println("Called my_struct_attribute!");
}

#[my_function_attribute]
fn foo() {}

comptime fn my_function_attribute(f: FunctionDefinition) {
    println("Called my_function_attribute!");
}
