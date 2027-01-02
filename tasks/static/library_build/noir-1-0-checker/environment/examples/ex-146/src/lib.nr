trait FieldCount {
    fn field_count() -> u32;
}

#[derive_field_count]
struct Bar {
    x: Field,
    y: [Field; 2],
}

comptime fn derive_field_count(s: TypeDefinition) -> Quoted {
    let typ = s.as_type();
    let field_count = s.fields_as_written().len();
    quote {
        impl FieldCount for $typ {
            fn field_count() -> u32 {
                $field_count
            }
        }
    }
}
