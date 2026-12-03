Track : { title : Str, artist : Str, seconds : U64 }

duration_label : U64 -> Str
duration_label = |seconds| {
    minutes = seconds // 60
    rest = seconds % 60
    pad = if rest < 10 "0" else ""
    "${minutes.to_str()}:${pad}${rest.to_str()}"
}

total_length : List(Track) -> U64
total_length = |tracks| tracks.fold(0, |acc, t| acc + t.seconds)

by_artist : List(Track), Str -> List(Track)
by_artist = |tracks, artist| tracks.keep_if(|t| t.artist == artist)

announce! = |track| echo!("Now playing: ${track.title}")

titles : List(Track) -> List(Str)
titles = |tracks| tracks.map(|t| t.title)

main! = |_args| {
    tracks = [
        { title: "Low Tide", artist: "Saltwater", seconds: 245 },
        { title: "Harbor Lights", artist: "Saltwater", seconds: 198 },
        { title: "Morning Ferry", artist: "Nord", seconds: 312 },
    ]
    for t in by_artist(tracks, "Saltwater") {
        announce!(t)
    }
    echo!(duration_label(total_length(tracks)))
    echo!(Str.join_with(titles(tracks), ", "))
    Ok({})
}
