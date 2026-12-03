standard = RequestOptions.{}                     # retries is 3, timeout_ms is 5000
patient = RequestOptions.{ timeout_ms: 30000 }   # retries is 3, timeout_ms is 30000

main! = |_args| {
    Ok({})
}
