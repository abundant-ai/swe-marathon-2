result = input |> parse |> List.map(normalize) |> summarize

# This is the same as:
result = summarize(List.map(parse(input), normalize))

main! = |_args| {
    Ok({})
}
