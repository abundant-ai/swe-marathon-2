parse_request : Str -> Try(Request, [InvalidJson(Str)])
parse_request = Json.parser_camel()

main! = |_args| {
    Ok({})
}
