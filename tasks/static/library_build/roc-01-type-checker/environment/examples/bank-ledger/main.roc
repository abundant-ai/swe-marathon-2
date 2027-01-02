Entry : [Deposit(U64), Withdrawal(U64), Fee(U64), Interest(U64)]

apply : I64, Entry -> I64
apply = |balance, entry|
    match entry {
        Deposit(amount) => balance + amount.to_i64()
        Withdrawal(amount) => balance - amount.to_i64()
        Fee(amount) => balance - amount.to_i64()
        Interest(amount) => balance + amount.to_i64()
    }

balance_after : List(Entry) -> I64
balance_after = |entries| entries.fold(0, apply)

overdraft_limit : U64
overdraft_limit = -500

main! = |_args| {
    entries = [Deposit(1000), Withdrawal(250), Fee(15), Interest(4)]
    echo!("Balance: ${balance_after(entries).to_str()}")
    echo!("Limit: ${overdraft_limit.to_str()}")
    Ok({})
}
