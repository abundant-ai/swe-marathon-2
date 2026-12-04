Student : { name : Str, marks : List(U64) }

average : List(U64) -> U64
average = |marks|
    if marks.is_empty() 0 else marks.sum() // marks.len()

letter : U64 -> Str
letter = |avg|
    if avg >= 90 "A" else if avg >= 80 "B" else if avg >= 70 "C" else "F"

honour_roll : List(Student) -> List(Str)
honour_roll = |students|
    students
        .keep_if(|s| average(s.marks) >= 90)
        .map(|s| s.name)

passing_count : List(Student) -> U64
passing_count = |students| students.count_if(|s| letter(average(s.marks)) != "F")

main! = |_args| {
    students = [
        { name: "Amara", marks: [95, 88, 92] },
        { name: "Luis", marks: [72, 65, 80] },
        { name: "Wen", marks: [55, 61, 58] },
    ]
    echo!("Honour roll: ${Str.join_with(honour_roll(students), ", ")}")
    echo!("Passing: ${passing_count(students)}")
    Ok({})
}
