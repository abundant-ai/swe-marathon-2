Attributes : { count : U64, label ?: Str }

labeled : Attributes
labeled = { count: 3, label: "new" }

unlabeled : Attributes
unlabeled = { count: 3 } # This is fine, because label is optional.

main! = |_args| {
    Ok({})
}
