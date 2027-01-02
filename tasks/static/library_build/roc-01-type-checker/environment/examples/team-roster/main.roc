Member : { name : Str, joined : U64 }

by_name : List(Member) -> List(Member)
by_name = |members| members.sort()

names : List(Member) -> Str
names = |members| Str.join_with(by_name(members).map(|m| m.name), ", ")

main! = |args| {
    echo!(names([{ name: "Ada", joined: args.len() }]))
    Ok({})
}
