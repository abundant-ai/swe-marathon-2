// Finally, to register a handler we call the above function as an annotation
// with our handler function.
#[derive_via(derive_do_nothing)]
trait DoNothing {
    fn do_nothing(self);
}

comptime fn derive_do_nothing(s: TypeDefinition) -> Quoted {
    // This is simplified since we don't handle generics or where clauses!
    // In a real example we'd likely also need to introduce each of
    // `s.generics()` as well as a trait constraint for each generic
    // to ensure they also implement the trait.
    let typ = s.as_type();
    quote {
        impl DoNothing for $typ {
            fn do_nothing(self) {
                // Traits can't tell us what to do
                println("something");
            }
        }
    }
}

// Since `DoNothing` is a simple trait which:
// 1. Only has one method
// 2. Does not have any generics on the trait itself
// We can use `std::meta::make_trait_impl` to help us out.
// This helper function will generate our impl for us along with any
// necessary where clauses and still provides a flexible interface
// for us to work on each field on the struct.
comptime fn derive_do_nothing_alt(s: TypeDefinition) -> Quoted {
    let trait_name = quote { DoNothing };
    let method_signature = quote { fn do_nothing(self) };

    // Call `do_nothing` recursively on each field in the struct
    let for_each_field = |field_name| quote { self.$field_name.do_nothing(); };

    // Some traits like Eq want to join each field expression with something like `&`.
    // We don't need that here
    let join_fields_with = quote {};

    // The body function is a spot to insert any extra setup/teardown needed.
    // We'll insert our println here. Since we recur on each field, we should see
    // one println for the struct itself, followed by a println for every field (recursively).
    let body = |body| quote {
        println("something");
        $body
    };
    crate::meta::make_trait_impl(
        s,
        trait_name,
        method_signature,
        for_each_field,
        join_fields_with,
        body,
    )
}
