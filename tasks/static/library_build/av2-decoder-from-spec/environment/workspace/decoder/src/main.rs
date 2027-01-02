use std::env;
use std::process::exit;

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() == 3 && args[1] == "--headers" {
        eprintln!("av2dec: header report not implemented yet");
        exit(1);
    }
    if args.len() == 3 {
        eprintln!("av2dec: decoding not implemented yet");
        exit(1);
    }
    eprintln!("usage: av2dec IN OUT | av2dec --headers IN");
    exit(2);
}
