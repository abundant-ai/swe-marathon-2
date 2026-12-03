PageNum := { num : U32 }.{
    range_exclusive_to : PageNum, PageNum -> Range(PageNum)
    range_exclusive_to = |start, end|
        Range.custom({
            lower: start,
            upper: end,
            step: PageNum.{ num: 1 },
            upper_bound: Exclusive,
            direction: To,
            len_if_known: Err(Unknown),
        })
}

pages : Range(PageNum)
pages = first_page..<last_page

main! = |_args| {
    Ok({})
}
