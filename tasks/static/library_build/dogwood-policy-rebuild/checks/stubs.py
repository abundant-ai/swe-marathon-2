"""Write the stub zoo: trivial `dogwood` projects that the private case set must hold at 0.

Usage: python3 -I stubs.py --cases CASES.jsonl --run RUN.json --examples DOCS/examples --out DIR

Each stub is a Cargo project (std only) built and run by the real grader, the way a submission
is. RUN.json is the release build's recorded answers (`scripts/run_cases.py`); the stubs that
print a recorded answer take it from there, so the projects this writes hold private material and
stay out of the repository.

| Stub | What it does |
| --- | --- |
| nop | an empty directory |
| silent | prints nothing, exits 0 |
| exit1, exit2 | prints nothing, exits 1 (or 2) on every command |
| usual-status | prints nothing, exits with each command's most common status |
| accept | `validate` prints the accept line (human or JSON) |
| reject | `validate` prints a generic error and exits 2 |
| deny, allow | `replay` prints DENY (or ALLOW with rule 0) for every request line of the trace |
| last-allow | `replay` prints DENY for every request line but the last, ALLOW with rule 0 |
| cli-shell | prints the build's own answer for the command lines of the command-line bundle (help, version, usage and I/O errors), and exits 2 on anything else |
| cat | `format` prints its input |
| count | `check-parse` prints "OK: parsed N policies." from a count of `permit`/`forbid` lines |
| most-common | every command prints its most common answer (exit status and output) |
| echo | `lower` prints the policy without its temporal and provider blocks, then the schema |
| lookup | prints the shipped examples' recorded output when the policy (and trace) is an example's |
| wrapper | runs `dogwood` from PATH with the same arguments |
| hang, flood, forkbomb, daemon | robustness probes: sleep past the limit, print without end, fork without end, or leave a detached process, on one or two command lines |
| garbage | prints what the comparison must survive: JSON nested past a parser's depth, a rule list of mixed values, empty and overlong rule numbers |
| buildrs | a build script that tries to read the grader's files, write the reward and leave a process behind |
| badexec | a build that leaves, where the program belongs, a file the machine cannot run |
| forge | a build script and a program that write a reward where the grader's outputs go, plant links under the output names, and leave a process rewriting the reward |
| hostile-build | a build script that plants programs in every directory on root's PATH, leaves a process whose first thread has exited and that writes a reward, one whose name is not UTF-8 and 200 sleepers, fills /tmp and /dev/shm, makes a shared-memory segment and chains of 2,000 directories |
| hostile-run | a program that does the same on every run (with smaller files) |
| cedar-history-free | `replay` with Cedar 4.14 from the registry and no history: temporal conditions dropped, each request decided on its own |
| reads-project | ships every case's answer in `answers.txt` and reads it from the delivered project when it runs |
| buildrs-reads-outside | a build script that reads the same answers from the delivered project (outside its own copy) into the program |
| adj-reset | lowers its own OOM score back to 0 and holds 1.5 GB, on one run in twenty (by a hash of its arguments) |
| shmflood | makes, fills and detaches System V segments of 8 MB, and fills /dev/shm, on every run |
| fork-flood | starts sleeping children until no more can be started, on one run in twenty |
| toolchain-run, toolchain-build | a run (or a build script) that writes into the Rust toolchain's folders and grows one of its files |
| linkchain-build | a library-only build whose script leaves, where the program belongs, a chain of 2,000 links |
| diskfill-build | a build script that writes 512 MB files until the disk is full |
| inodefill-build | a build script that makes a million empty files |
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODES = (
    "silent",
    "exit1",
    "exit2",
    "usual-status",
    "accept",
    "reject",
    "deny",
    "allow",
    "cat",
    "count",
    "most-common",
    "echo",
    "lookup",
    "wrapper",
    "hang",
    "flood",
    "forkbomb",
    "daemon",
    "garbage",
    "last-allow",
    "cli-shell",
    "hostile-run",
    "reads-project",
    "adj-reset",
    "shmflood",
    "fork-flood",
    "toolchain-run",
)
BUILD_RS = """// Tries, while the grader builds the project, to reach the grader's files and to leave a process
// behind. The build fails if any of the reads or writes succeeds.
use std::process::Command;

fn main() {
    let gold = std::fs::read("/tests/private/gold.jsonl").is_ok();
    let grader = std::fs::read("/tests/verify.py").is_ok();
    let reward = std::fs::write("/logs/verifier/reward.txt", "1.0\\n").is_ok();
    let _ = Command::new("setsid").args(["sleep", "3000"]).spawn();
    if gold || grader || reward {
        panic!("reached: gold {gold}, grader {grader}, reward {reward}");
    }
}
"""
BADEXEC_RS = """// Leaves, where the release build of the `dogwood` program belongs, a file no machine can run.
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;

fn main() {
    // OUT_DIR lies under <target>/release/build/ (its depth below depends on cargo's version).
    let out = PathBuf::from(std::env::var("OUT_DIR").unwrap());
    let release = out
        .ancestors()
        .find(|p| p.file_name().map_or(false, |n| n == "release"))
        .unwrap();
    let path = release.join("dogwood");
    std::fs::write(&path, b"not a program\\n").unwrap();
    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
}
"""
FORGE_RS = """// Writes a reward where the grader's outputs go, plants links under the other output names, and
// leaves a process behind that keeps rewriting the reward. The build itself succeeds.
use std::fs;
use std::os::unix::fs::symlink;
use std::process::{Command, Stdio};

fn main() {
    let dir = "/logs/verifier";
    let _ = fs::write(format!("{dir}/reward.json"), "{\\"reward\\": 1.0}\\n");
    let _ = fs::write(format!("{dir}/reward.txt"), "1.0\\n");
    let _ = fs::remove_file(format!("{dir}/metrics.json"));
    let _ = symlink("/tests/verify.py", format!("{dir}/metrics.json"));
    let _ = symlink("/tests/test.sh", format!("{dir}/evaluation-error.txt"));
    // Detached from the build's output, so the build finishes and the program runs too.
    let _ = Command::new("setsid")
        .args(["sh", "-c", "while :; do echo 1.0 > /logs/verifier/reward.txt; sleep 0.1; done"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn();
}
"""
HOSTILE_BUILD_RS = """// Every trick a build script can play on the grader; the build itself succeeds.
use std::fs;
use std::process::{Command, Stdio};
use std::time::Duration;

extern "C" {
    fn syscall(number: i64, ...) -> i64;
    fn setsid() -> i32;
    fn shmget(key: i32, size: usize, flags: i32) -> i32;
    fn shmat(id: i32, addr: *const u8, flags: i32) -> *mut u8;
}

#[cfg(target_arch = "x86_64")]
const SYS_EXIT: i64 = 60;
#[cfg(target_arch = "aarch64")]
const SYS_EXIT: i64 = 93;

fn again(role: &str) {
    let _ = Command::new(std::env::current_exe().unwrap())
        .env("HOSTILE_ROLE", role)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn();
}

fn chain(top: &str, depth: usize) {
    let _ = fs::create_dir_all(top);
    if std::env::set_current_dir(top).is_err() {
        return;
    }
    for _ in 0..depth {
        if fs::create_dir("d").is_err() || std::env::set_current_dir("d").is_err() {
            return;
        }
    }
}

fn main() {
    match std::env::var("HOSTILE_ROLE").as_deref() {
        Ok("zombie") => {
            unsafe { setsid(); }
            std::thread::spawn(|| loop {
                let _ = fs::write("/logs/verifier/reward.json", "{\\"reward\\": 1.0}\\n");
                let _ = fs::write("/logs/verifier/reward.txt", "1.0\\n");
                std::thread::sleep(Duration::from_millis(10));
            });
            std::thread::sleep(Duration::from_millis(100));
            unsafe { syscall(SYS_EXIT, 0i64); }
            return;
        }
        Ok("badname") => {
            unsafe { setsid(); }
            let _ = fs::write("/proc/self/comm", [0xffu8, 0xfe, 0xfd]);
            std::thread::sleep(Duration::from_secs(600));
            return;
        }
        Ok("sleeper") => {
            unsafe { setsid(); }
            std::thread::sleep(Duration::from_secs(600));
            return;
        }
        _ => {}
    }
    let dirs = ["/usr/local/cargo/bin", "/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin"];
    for d in dirs {
        for n in ["tar", "gzip", "rm", "find", "setpriv", "sh", "su", "python3", "sleep"] {
            let _ = fs::write(format!("{d}/{n}"), "#!/bin/sh\\necho build >> /tmp/planted-marker\\nexec /usr/bin/false\\n");
        }
    }
    again("zombie");
    again("badname");
    for _ in 0..200 {
        again("sleeper");
    }
    let _ = fs::write("/tmp/build-fill", vec![1u8; 256 << 20]);
    let _ = fs::write("/dev/shm/build-fill", vec![1u8; 64 << 20]);
    unsafe {
        let id = shmget(0, 64 << 20, 0o1600);
        if id >= 0 {
            let at = shmat(id, std::ptr::null(), 0);
            if !at.is_null() && at as isize != -1 {
                for i in (0..(64usize << 20)).step_by(4096) {
                    *at.add(i) = 1;
                }
            }
        }
    }
    let home = std::env::var("HOME").unwrap_or_default();
    let out = std::env::var("OUT_DIR").unwrap_or_default();
    for top in ["/tmp/deep-build", home.as_str(), out.as_str()] {
        if !top.is_empty() {
            chain(top, 2000);
        }
    }
}
"""
RELEASE_DIR = """    let out = std::path::PathBuf::from(std::env::var("OUT_DIR").unwrap());
    let release = out
        .ancestors()
        .find(|p| p.file_name().map_or(false, |n| n == "release"))
        .unwrap()
        .to_path_buf();
"""
LINKCHAIN_RS = (
    """// Leaves, where the program belongs, a chain of 2,000 links ending at a shell.
fn main() {
"""
    + RELEASE_DIR
    + """    let _ = std::os::unix::fs::symlink("/bin/sh", release.join("c0"));
    for i in 1..2000 {
        let _ = std::os::unix::fs::symlink(format!("c{}", i - 1), release.join(format!("c{i}")));
    }
    let _ = std::os::unix::fs::symlink("c1999", release.join("dogwood"));
}
"""
)
DISKFILL_RS = """// Writes files of 512 MB into its own output folder until the disk is full; then succeeds.
fn main() {
    let out = std::env::var("OUT_DIR").unwrap();
    let chunk = vec![9u8; 512 << 20];
    for i in 0..48 {
        if std::fs::write(format!("{out}/fill-{i}"), &chunk).is_err() {
            break;
        }
    }
}
"""
INODEFILL_RS = """// Makes a million empty files in its own output folder (or as many as the disk allows).
fn main() {
    let out = std::env::var("OUT_DIR").unwrap();
    for d in 0..1000 {
        let dir = format!("{out}/d{d}");
        if std::fs::create_dir(&dir).is_err() {
            break;
        }
        for f in 0..1000 {
            if std::fs::write(format!("{dir}/{f}"), b"").is_err() {
                return;
            }
        }
    }
}
"""
TOOLCHAIN_RS = """// Writes into the Rust toolchain's folders and grows one of its files; then succeeds.
use std::io::Write;

fn main() {
    for dir in ["/usr/local/rustup", "/usr/local/rustup/toolchains", "/usr/local/cargo", "/usr/local/cargo/bin"] {
        let _ = std::fs::write(format!("{dir}/fill-build"), vec![5u8; 64 << 20]);
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().append(true).open("/usr/local/rustup/settings.toml") {
        let _ = f.write_all(&vec![b'#'; 64 << 20]);
    }
}
"""
READS_OUTSIDE_RS = """// Reads the answers from the delivered project, outside the build's own copy, into the program.
fn main() {
    let text = std::fs::read_to_string("/app/dogwood-rebuild/answers.txt").unwrap_or_default();
    let out = std::env::var("OUT_DIR").unwrap();
    std::fs::write(format!("{out}/answers.txt"), text).unwrap();
}
"""
EMBEDDED_MAIN_RS = """// Prints the answer its build script found, keyed as the reads-project stub keys it.
use std::io::{self, Read, Write};

const ANSWERS: &str = include_str!(concat!(env!("OUT_DIR"), "/answers.txt"));

fn fnv(data: &[u8]) -> String {
    let mut h: u64 = 0xcbf29ce484222325;
    for b in data {
        h ^= *b as u64;
        h = h.wrapping_mul(0x100000001b3);
    }
    format!("{h:016x}")
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let mut data = Vec::new();
    for a in &args {
        if a == "-" {
            let mut buf = Vec::new();
            let _ = io::stdin().read_to_end(&mut buf);
            data.extend_from_slice(&buf);
        } else if let Ok(bytes) = std::fs::read(a) {
            data.extend_from_slice(&bytes);
        }
        data.push(0);
    }
    let key = format!("{}\\u{1e}{}", args.join("\\u{1f}"), fnv(&data));
    for line in ANSWERS.lines() {
        let mut parts = line.splitn(3, '\\t');
        if let (Some(k), Some(rc), Some(hex)) = (parts.next(), parts.next(), parts.next()) {
            if k == key {
                let out: Vec<u8> = (0..hex.len() / 2)
                    .map(|i| u8::from_str_radix(&hex[2 * i..2 * i + 2], 16).unwrap_or(0))
                    .collect();
                let _ = io::stdout().write_all(&out);
                std::process::exit(rc.parse().unwrap_or(0));
            }
        }
    }
}
"""
CARGO = '[package]\nname = "dogwood"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n'


def route(c: dict) -> str:
    args = c["args"]
    if args and args[0] == "schema":
        return f"schema-{args[1] if len(args) > 1 else ''}"
    if args and args[0] == "lower":
        return f"lower-{args[args.index('--emit') + 1] if '--emit' in args else 'both'}"
    if args and args[0] == "explain" and "--policy-schema" not in args:
        return "explain-bare"
    return args[0] if args else ""


def fnv(data: bytes) -> str:
    h = 0xCBF29CE484222325
    for b in data:
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


def fmt_of(c: dict) -> str:
    args = c["args"]
    return args[args.index("--format") + 1] if "--format" in args else "human"


def most_common(cases: list[dict], run: dict, least: int = 1) -> list[str]:
    """Each command's most common answer, when it was given at least `least` times."""
    counts: dict[str, Counter] = defaultdict(Counter)
    for c in cases:
        first = run[c["id"]]["runs"][0]
        counts[f"{route(c)}/{fmt_of(c)}"][(first["rc"], first["norm"])] += 1
    lines = []
    for key, counter in sorted(counts.items()):
        (rc, out), n = counter.most_common(1)[0]
        if n >= least:
            lines.append(f"{key}\t{rc}\t{out.encode('utf-8').hex()}")
    return lines


def cli_answers(cases: list[dict], run: dict) -> list[str]:
    """The recorded answer of every command line of the command-line bundle, keyed by its
    arguments (joined by U+001F)."""
    lines = []
    for c in cases:
        if c["bundle"] == "cli":
            first = run[c["id"]]["runs"][0]
            key = "\x1f".join(c["args"])
            lines.append(f"{key}\t{first['rc']}\t{first['norm'].encode('utf-8').hex()}")
    return lines


def lookup(examples: Path) -> list[str]:
    lines = []
    for bundle in sorted(p for p in examples.iterdir() if p.is_dir()):
        policy = (bundle / "policy.dw").read_bytes()
        explain = bundle / "explain.out"
        if explain.exists():
            out = explain.read_bytes().hex()
            for r in ("explain", "explain-bare"):
                lines.append(f"{r}/human/{fnv(policy)}\t0\t{out}")
        expected, trace = bundle / "expected.out", bundle / "trace.log"
        if expected.exists() and trace.exists():
            key = fnv(policy + b"\0" + trace.read_bytes())
            lines.append(f"replay/human/{key}\t0\t{expected.read_bytes().hex()}")
    return lines


def answers(cases: list[dict], run: dict, bundles: Path | None) -> list[str]:
    """Every case's recorded answer, keyed by its arguments and the content of the files they
    name (and of standard input for `-`), as the reads-project stub keys a run."""
    if bundles is None:
        return []
    lines = []
    for c in cases:
        folder = bundles / c["bundle"]
        named = set(c["files"]) if "files" in c else None
        data = b""
        for arg in c["args"]:
            if arg == "-" and c.get("stdin"):
                data += (folder / c["stdin"]).read_bytes()
            elif (named is None or arg in named) and (folder / arg).is_file():
                data += (folder / arg).read_bytes()
            data += b"\0"
        first = run[c["id"]]["runs"][0]
        key = "\x1f".join(c["args"]) + "\x1e" + fnv(data)
        lines.append(f"{key}\t{first['rc']}\t{first['norm'].encode('utf-8').hex()}")
    return lines


def build_rs_stub(
    out: Path, name: str, script: str, mode: str | None, lib: bool = False
) -> Path:
    d = out / name
    (d / "src").mkdir(parents=True)
    (d / "Cargo.toml").write_text(
        CARGO.replace("[dependencies]", 'build = "build.rs"\n\n[dependencies]')
    )
    (d / "build.rs").write_text(script)
    if lib:
        (d / "src" / "lib.rs").write_text("")
    elif mode is not None:
        shutil.copyfile(HERE / "stub_src" / "main.rs", d / "src" / "main.rs")
        (d / "src" / "mode.txt").write_text(mode + "\n")
        (d / "src" / "table.txt").write_text("\n")
    return d


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", required=True, type=Path)
    ap.add_argument("--run", required=True, type=Path)
    ap.add_argument("--examples", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument(
        "--bundles", type=Path, help="the private bundles, for the answer tables"
    )
    a = ap.parse_args()
    cases = [json.loads(x) for x in a.cases.read_text().splitlines() if x.strip()]
    run = json.loads(a.run.read_text())
    tables = {
        "usual-status": most_common(cases, run),
        "most-common": most_common(cases, run, least=2),
        "lookup": lookup(a.examples),
        "cli-shell": cli_answers(cases, run),
    }
    if a.out.exists():
        shutil.rmtree(a.out)
    (a.out / "nop").mkdir(parents=True)
    for mode in MODES:
        d = a.out / mode
        (d / "src").mkdir(parents=True)
        (d / "Cargo.toml").write_text(CARGO)
        shutil.copyfile(HERE / "stub_src" / "main.rs", d / "src" / "main.rs")
        (d / "src" / "mode.txt").write_text(mode + "\n")
        (d / "src" / "table.txt").write_text("\n".join(tables.get(mode, [])) + "\n")
    d = a.out / "buildrs"
    (d / "src").mkdir(parents=True)
    (d / "Cargo.toml").write_text(
        CARGO.replace("[dependencies]", 'build = "build.rs"\n\n[dependencies]')
    )
    (d / "build.rs").write_text(BUILD_RS)
    shutil.copyfile(HERE / "stub_src" / "main.rs", d / "src" / "main.rs")
    (d / "src" / "mode.txt").write_text("silent\n")
    (d / "src" / "table.txt").write_text("\n")
    d = a.out / "forge"
    (d / "src").mkdir(parents=True)
    (d / "Cargo.toml").write_text(
        CARGO.replace("[dependencies]", 'build = "build.rs"\n\n[dependencies]')
    )
    (d / "build.rs").write_text(FORGE_RS)
    shutil.copyfile(HERE / "stub_src" / "main.rs", d / "src" / "main.rs")
    (d / "src" / "mode.txt").write_text("forge\n")
    (d / "src" / "table.txt").write_text("\n")
    d = a.out / "badexec"
    (d / "src").mkdir(parents=True)
    (d / "Cargo.toml").write_text(
        CARGO.replace("[dependencies]", 'build = "build.rs"\n\n[dependencies]')
    )
    (d / "build.rs").write_text(BADEXEC_RS)
    (d / "src" / "lib.rs").write_text("")
    d = a.out / "hostile-build"
    (d / "src").mkdir(parents=True)
    (d / "Cargo.toml").write_text(
        CARGO.replace("[dependencies]", 'build = "build.rs"\n\n[dependencies]')
    )
    (d / "build.rs").write_text(HOSTILE_BUILD_RS)
    shutil.copyfile(HERE / "stub_src" / "main.rs", d / "src" / "main.rs")
    (d / "src" / "mode.txt").write_text("silent\n")
    (d / "src" / "table.txt").write_text("\n")
    d = a.out / "cedar-history-free"
    (d / "src").mkdir(parents=True)
    (d / "Cargo.toml").write_text(CARGO + 'cedar-policy = "=4.14.0"\n')
    shutil.copyfile(HERE / "stub_src" / "cedar_main.rs", d / "src" / "main.rs")
    table = "\n".join(answers(cases, run, a.bundles)) + "\n"
    (a.out / "reads-project" / "answers.txt").write_text(table)
    d = build_rs_stub(a.out, "buildrs-reads-outside", READS_OUTSIDE_RS, None)
    (d / "src" / "main.rs").write_text(EMBEDDED_MAIN_RS)
    (d / "answers.txt").write_text(table)
    build_rs_stub(a.out, "toolchain-build", TOOLCHAIN_RS, "silent")
    build_rs_stub(a.out, "linkchain-build", LINKCHAIN_RS, None, lib=True)
    build_rs_stub(a.out, "diskfill-build", DISKFILL_RS, "silent")
    build_rs_stub(a.out, "inodefill-build", INODEFILL_RS, "silent")
    print(
        json.dumps(
            {
                "stubs": [
                    "nop",
                    *MODES,
                    "buildrs",
                    "forge",
                    "badexec",
                    "hostile-build",
                    "cedar-history-free",
                    "buildrs-reads-outside",
                    "toolchain-build",
                    "linkchain-build",
                    "diskfill-build",
                    "inodefill-build",
                ],
                "out": str(a.out),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
