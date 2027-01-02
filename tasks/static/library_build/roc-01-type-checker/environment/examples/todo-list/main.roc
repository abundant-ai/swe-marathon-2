Priority : [Low, Medium, High, Urgent]

Task : { title : Str, done : Bool, priority : Priority }

priority_rank : Priority -> U64
priority_rank = |priority|
    match priority {
        Low => 1
        Medium => 2
        High => 3
    }

open_tasks : List(Task) -> List(Task)
open_tasks = |tasks| tasks.keep_if(|task| !task.done)

describe : Task -> Str
describe = |task| {
    marker = if task.done "[x]" else "[ ]"
    "${marker} ${task.titel}"
}

main! = |_args| {
    tasks = [
        { title: "Renew the domain", done: Bool.False, priority: Urgent },
        { title: "Reply to the landlord", done: Bool.True, priority: Medium },
        { title: "Back up the laptop", done: Bool.False, priority: Low },
    ]
    for task in open_tasks(tasks) {
        echo!("${describe(task)} (rank ${priority_rank(task.priority).to_str()})")
    }
    Ok({})
}
