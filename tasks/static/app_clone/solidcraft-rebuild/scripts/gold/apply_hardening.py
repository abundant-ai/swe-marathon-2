#!/usr/bin/env python3
"""Apply source-level lockdown hardening to SolidCraft v0.77.0 for the agent image.

1. Blocks /proc/ and /opt/gold/ reads in `solidcraft-cli textconv`.
2. Links `/tmp/gold-harden/libhardened.a` (ELF constructor that sanitizes env vars, drops
   `egid=goldexec` via setresgid, and sets PR_SET_DUMPABLE=0) into the `solidcraft` binary
   via `apps/solidcraft/build.rs` without changing global RUSTFLAGS.
"""
import sys
from pathlib import Path


def patch_textconv(src_root: Path) -> None:
    target = src_root / "apps" / "solidcraft-cli" / "src" / "textconv.rs"
    text = target.read_text(encoding="utf-8")
    needle = "pub fn run(args: &[String]) -> Result<(), String> {\n    let [path] = args else { return Err(usage()) };\n"
    if "SOLIDCRAFT_HARDENED_TEXTCONV" in text:
        return
    if needle not in text:
        raise RuntimeError(f"Expected anchor not found in {target}")
    guard = (
        "pub fn run(args: &[String]) -> Result<(), String> {\n"
        "    let [path] = args else { return Err(usage()) };\n"
        "    // SOLIDCRAFT_HARDENED_TEXTCONV: refuse /proc and /opt/gold paths\n"
        "    if path.starts_with(\"/proc/\") || path == \"/proc\" || path.starts_with(\"/opt/gold\") {\n"
        "        return Err(format!(\"{path}: Permission denied\"));\n"
        "    }\n"
    )
    target.write_text(text.replace(needle, guard, 1), encoding="utf-8")


def patch_build_rs(src_root: Path, lib_path: str) -> None:
    target = src_root / "apps" / "solidcraft" / "build.rs"
    text = target.read_text(encoding="utf-8")
    needle = '    if std::env::var("CARGO_CFG_TARGET_OS")? != "windows" {\n        return Ok(());\n    }\n'
    if "SOLIDCRAFT_HARDENED_CTOR" in text:
        return
    if needle not in text:
        raise RuntimeError(f"Expected anchor not found in {target}")
    replacement = (
        '    if std::env::var("CARGO_CFG_TARGET_OS")? != "windows" {\n'
        "        // SOLIDCRAFT_HARDENED_CTOR: link early setresgid/PR_SET_DUMPABLE constructor\n"
        f'        println!("cargo:rustc-link-arg-bin=solidcraft=-Wl,--whole-archive,{lib_path},--no-whole-archive");\n'
        "        return Ok(());\n"
        "    }\n"
    )
    target.write_text(text.replace(needle, replacement, 1), encoding="utf-8")


def main() -> None:
    if len(sys.argv) not in (2, 3):
        raise SystemExit(f"Usage: {sys.argv[0]} <solidcraft-src-dir> [libhardened.a]")
    src_root = Path(sys.argv[1])
    lib_path = sys.argv[2] if len(sys.argv) == 3 else "/tmp/gold-harden/libhardened.a"
    patch_textconv(src_root)
    patch_build_rs(src_root, lib_path)
    print(f"Hardening applied to {src_root} (ctor={lib_path})")


if __name__ == "__main__":
    main()
