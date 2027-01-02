Subscriber : { email : Str, name : Str, active : Bool }

greeting : Subscriber -> Str
greeting = |s| "Dear ${s.name},"

send_all! : List(Subscriber) => List(Str)
send_all! = |subs| subs.map(|s| {
    echo!("sending to ${s.email}")
    s.email
})

active_count : List(Subscriber) -> U64
active_count = |subs| subs.count_if(|s| s.active)

log_count : List(Subscriber) -> U64
log_count = |subs| {
    echo!("counting")
    active_count(subs)
}

main! = |_args| {
    subs = [{ email: "ana@example.org", name: "Ana", active: Bool.True }]
    sent = send_all!(subs)
    echo!("${sent.len().to_str()} sent, ${log_count(subs).to_str()} active")
    Ok({})
}
