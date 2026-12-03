withdraw = |balance, amount| {
    var $remaining = balance

    expect {
        $remaining = $remaining - amount  # Error: `$remaining` was declared outside this `expect`
        $remaining >= 0
    }

    expect {
        var $left = balance
        $left = $left - amount  # Fine: `$left` was declared inside this `expect`
        $left >= 0
    }

    $remaining - amount
}

main! = |_args| {
    Ok({})
}
