//! Replays plans against a level with the Sluice rules.
//!
//! `sluice-replay LEVEL --report FILE` reads a report (the last complete line of FILE, in the
//! format of FORMATS.md) and replays its plan and every feature witness.
//!
//! `sluice-replay LEVEL --plans FILE` replays each line of FILE as one plan.
//!
//! Each replayed plan prints one JSON line:
//! `{"plan":"main","legal":true,"applied":31,"won":true,"length":31,"touched":["blue-plate"]}`
//! where `plan` is `main` for the report's plan, the feature label for a witness, or the line
//! number in `--plans` mode. A report that cannot be read prints one line with `"error"`.

use sluice_sim::{replay, Level};
use std::collections::BTreeMap;
use std::process::ExitCode;

#[derive(Debug, Clone)]
enum Json {
    Null,
    Bool,
    Num,
    Str(String),
    Arr,
    Obj(BTreeMap<String, Json>),
}

struct Parser<'a> {
    b: &'a [u8],
    i: usize,
    depth: usize,
}

impl<'a> Parser<'a> {
    fn ws(&mut self) {
        while self.i < self.b.len() && matches!(self.b[self.i], b' ' | b'\t' | b'\n' | b'\r') {
            self.i += 1;
        }
    }

    fn eat(&mut self, c: u8) -> Result<(), String> {
        self.ws();
        if self.b.get(self.i) == Some(&c) {
            self.i += 1;
            Ok(())
        } else {
            Err(format!("expected `{}` at byte {}", c as char, self.i))
        }
    }

    fn value(&mut self) -> Result<Json, String> {
        self.ws();
        self.depth += 1;
        if self.depth > 64 {
            return Err("nested too deeply".into());
        }
        let v = match self.b.get(self.i) {
            Some(b'{') => {
                self.i += 1;
                let mut m = BTreeMap::new();
                self.ws();
                if self.b.get(self.i) == Some(&b'}') {
                    self.i += 1;
                } else {
                    loop {
                        self.ws();
                        let k = match self.value()? {
                            Json::Str(s) => s,
                            _ => return Err("object keys must be strings".into()),
                        };
                        self.eat(b':')?;
                        let v = self.value()?;
                        m.insert(k, v);
                        self.ws();
                        match self.b.get(self.i) {
                            Some(b',') => self.i += 1,
                            Some(b'}') => {
                                self.i += 1;
                                break;
                            }
                            _ => return Err(format!("expected `,` or `}}` at byte {}", self.i)),
                        }
                    }
                }
                Json::Obj(m)
            }
            Some(b'[') => {
                self.i += 1;
                self.ws();
                if self.b.get(self.i) == Some(&b']') {
                    self.i += 1;
                } else {
                    loop {
                        self.value()?;
                        self.ws();
                        match self.b.get(self.i) {
                            Some(b',') => self.i += 1,
                            Some(b']') => {
                                self.i += 1;
                                break;
                            }
                            _ => return Err(format!("expected `,` or `]` at byte {}", self.i)),
                        }
                    }
                }
                Json::Arr
            }
            Some(b'"') => Json::Str(self.string()?),
            Some(b't') => self.word("true", Json::Bool)?,
            Some(b'f') => self.word("false", Json::Bool)?,
            Some(b'n') => self.word("null", Json::Null)?,
            Some(c) if *c == b'-' || c.is_ascii_digit() => {
                let start = self.i;
                while self.i < self.b.len() && matches!(self.b[self.i], b'-' | b'+' | b'.' | b'e' | b'E' | b'0'..=b'9') {
                    self.i += 1;
                }
                std::str::from_utf8(&self.b[start..self.i])
                    .ok()
                    .and_then(|s| s.parse::<f64>().ok())
                    .ok_or_else(|| format!("bad number at byte {}", start))?;
                Json::Num
            }
            _ => return Err(format!("unexpected input at byte {}", self.i)),
        };
        self.depth -= 1;
        Ok(v)
    }

    fn word(&mut self, w: &str, v: Json) -> Result<Json, String> {
        if self.b[self.i..].starts_with(w.as_bytes()) {
            self.i += w.len();
            Ok(v)
        } else {
            Err(format!("unexpected input at byte {}", self.i))
        }
    }

    fn string(&mut self) -> Result<String, String> {
        self.i += 1;
        let mut out = String::new();
        loop {
            let c = *self.b.get(self.i).ok_or("unterminated string")?;
            self.i += 1;
            match c {
                b'"' => return Ok(out),
                b'\\' => {
                    let e = *self.b.get(self.i).ok_or("unterminated string")?;
                    self.i += 1;
                    match e {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{8}'),
                        b'f' => out.push('\u{c}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let hex = self.b.get(self.i..self.i + 4).ok_or("short \\u escape")?;
                            let s = std::str::from_utf8(hex).map_err(|_| "bad \\u escape")?;
                            let v = u32::from_str_radix(s, 16).map_err(|_| "bad \\u escape")?;
                            self.i += 4;
                            out.push(char::from_u32(v).unwrap_or('\u{fffd}'));
                        }
                        _ => return Err("bad escape".into()),
                    }
                }
                c if c < 0x20 => return Err("control character in string".into()),
                _ => {
                    let start = self.i - 1;
                    let mut end = self.i;
                    while end < self.b.len() && self.b[end] != b'"' && self.b[end] != b'\\' && self.b[end] >= 0x20 {
                        end += 1;
                    }
                    out.push_str(std::str::from_utf8(&self.b[start..end]).map_err(|_| "string is not UTF-8")?);
                    self.i = end;
                }
            }
        }
    }
}

fn parse_json(line: &str) -> Result<Json, String> {
    let mut p = Parser { b: line.as_bytes(), i: 0, depth: 0 };
    let v = p.value()?;
    p.ws();
    if p.i != p.b.len() {
        return Err("text after the JSON value".into());
    }
    Ok(v)
}

fn quote(s: &str) -> String {
    let mut o = String::from("\"");
    for ch in s.chars() {
        match ch {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            c if (c as u32) < 0x20 => o.push_str(&format!("\\u{:04x}", c as u32)),
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

fn report_line(level: &Level, name: &str, plan: &str) -> String {
    let r = replay(level, plan);
    let touched: Vec<String> = r.touched.iter().map(|t| quote(t)).collect();
    let mut s = format!(
        "{{\"plan\":{},\"legal\":{},\"applied\":{},\"won\":{},\"length\":{},\"touched\":[{}]",
        quote(name),
        r.legal,
        r.applied,
        r.won,
        r.length,
        touched.join(",")
    );
    if let Some(p) = r.problem {
        s.push_str(&format!(",\"problem\":{}", quote(&p)));
    }
    s.push('}');
    s
}

fn last_complete_line(bytes: &[u8]) -> Option<&[u8]> {
    let end = bytes.iter().rposition(|&b| b == b'\n')?;
    let start = bytes[..end].iter().rposition(|&b| b == b'\n').map(|p| p + 1).unwrap_or(0);
    Some(&bytes[start..end])
}

fn run(args: &[String]) -> Result<(), String> {
    if args.len() != 4 || (args[2] != "--report" && args[2] != "--plans") {
        return Err("usage: sluice-replay LEVEL (--report FILE | --plans FILE)".into());
    }
    let text = std::fs::read_to_string(&args[1]).map_err(|e| format!("{}: {}", args[1], e))?;
    let level = Level::parse(&text).map_err(|e| format!("{}: {}", args[1], e))?;
    let data = std::fs::read(&args[3]).map_err(|e| format!("{}: {}", args[3], e))?;
    if args[2] == "--plans" {
        let text = String::from_utf8(data).map_err(|_| "the plans file is not UTF-8".to_string())?;
        for (i, line) in text.lines().enumerate() {
            println!("{}", report_line(&level, &(i + 1).to_string(), line));
        }
        return Ok(());
    }
    let line = match last_complete_line(&data) {
        Some(l) => l,
        None => {
            println!("{{\"error\":\"no complete line\"}}");
            return Ok(());
        }
    };
    let line = match std::str::from_utf8(line) {
        Ok(l) => l,
        Err(_) => {
            println!("{{\"error\":\"the last line is not UTF-8\"}}");
            return Ok(());
        }
    };
    let report = match parse_json(line) {
        Ok(Json::Obj(m)) => m,
        Ok(_) => {
            println!("{{\"error\":\"the last line is not a JSON object\"}}");
            return Ok(());
        }
        Err(e) => {
            println!("{{\"error\":{}}}", quote(&format!("the last line is not JSON: {}", e)));
            return Ok(());
        }
    };
    match report.get("verdict") {
        Some(Json::Str(v)) if v == "solvable" || v == "unsolvable" || v == "unknown" => {
            println!("{{\"verdict\":{}}}", quote(v))
        }
        _ => println!("{{\"error\":\"verdict must be solvable, unsolvable or unknown\"}}"),
    }
    if let Some(Json::Str(p)) = report.get("plan") {
        println!("{}", report_line(&level, "main", p));
    }
    if let Some(Json::Obj(feats)) = report.get("features") {
        for (label, v) in feats {
            if level.feature(label).is_none() {
                println!("{{\"feature\":{},\"error\":\"the level has no such feature\"}}", quote(label));
                continue;
            }
            if let Json::Obj(f) = v {
                if let Some(Json::Str(a)) = f.get("answer") {
                    println!("{{\"feature\":{},\"answer\":{}}}", quote(label), quote(a));
                }
                if let Some(Json::Str(p)) = f.get("plan") {
                    println!("{}", report_line(&level, label, p));
                }
            }
        }
    }
    Ok(())
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().collect();
    match run(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("sluice-replay: {}", e);
            ExitCode::from(2)
        }
    }
}
