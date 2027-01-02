describe_with_id : { id : U64, ..others } -> Str where [others.describe : others -> Str]
describe_with_id = |record| "${record.id.to_str()}: ${record.describe()}"

main! = |_args| {
    Ok({})
}
