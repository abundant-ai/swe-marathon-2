Bin : { label : Str, counted : I64, expected : I64 }

variance : Bin -> I64
variance = |bin| bin.counted - bin.expected

flagged : List(Bin) -> List(Bin)
flagged = |bins| bins.keep_if(|b| variance(b).abs() > 2)

audit_line : Bin -> Str
audit_line = |bin| {
    diff = variance(bin)
    sign = if diff > 0 "+" else ""
    "${bin.label}: ${sign}${diffs.to_str()}"
}

main! = |_args| {
    bins = [{ label: "A-01", counted: 48, expected: 50 }, { label: "A-02", counted: 12, expected: 4 }]
    for b in flagged(bins) {
        echo!(audit_line(b))
    }
    Ok({})
}
