"""Generate upstream.sha256 and upstream_elf.json from QGIS 3.40.6 source and built binaries."""

from __future__ import annotations

import json
import os
import stat
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = HERE.parent
sys.path.insert(0, str(TASK / "tests"))

from verifier.source import _parse_elf_meta, fingerprint  # noqa: E402

_CPP_EXTS = {
    ".c",
    ".cc",
    ".cpp",
    ".cxx",
    ".h",
    ".hh",
    ".hpp",
    ".hxx",
    ".ipp",
    ".inl",
    ".l",
    ".y",
}
_SKIP_DIRS = {"external", "tests", "python", "doc", "docs", "images", "i18n", "scripts"}
_WINDOW_LEN = 48
_WINDOWS_PER_BIN = 64


def extract_source_fingerprints(src_root: Path) -> list[str]:
    """Compute sorted unique token-stream SHA-256 digests of QGIS C/C++ source files."""
    digests: set[str] = set()
    src_dir = src_root / "src"
    if not src_dir.is_dir():
        raise FileNotFoundError(f"missing {src_dir}")
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in sorted(dirs) if d not in _SKIP_DIRS]
        for fname in sorted(files):
            p = Path(root) / fname
            if p.suffix.lower() not in _CPP_EXTS:
                continue
            try:
                data = p.read_bytes()
            except OSError:
                continue
            fp = fingerprint(data)
            if fp:
                digests.add(fp)
    return sorted(digests)


def _sample_elf_windows(path: Path, count: int = _WINDOWS_PER_BIN) -> list[str]:
    """Sample `count` high-entropy 48-byte windows from PT_LOAD segments of an ELF file."""
    data = path.read_bytes()
    if len(data) < 64 or data[:4] != b"\x7fELF":
        return []
    is64 = data[4] == 2
    end = "<" if data[5] == 1 else ">"
    if is64:
        e_phoff = struct.unpack_from(f"{end}Q", data, 32)[0]
        e_phentsize, e_phnum = struct.unpack_from(f"{end}HH", data, 54)
    else:
        e_phoff = struct.unpack_from(f"{end}I", data, 28)[0]
        e_phentsize, e_phnum = struct.unpack_from(f"{end}HH", data, 42)
    segments: list[tuple[int, int]] = []
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        if off + e_phentsize > len(data):
            break
        if is64:
            p_type = struct.unpack_from(f"{end}I", data, off)[0]
            p_offset, _vaddr, _paddr, p_filesz = struct.unpack_from(
                f"{end}QQQQ", data, off + 8
            )
        else:
            p_type, p_offset, _vaddr, _paddr, p_filesz = struct.unpack_from(
                f"{end}IIIII", data, off
            )
        if p_type == 1 and p_filesz >= 4096:
            segments.append((p_offset, min(len(data), p_offset + p_filesz)))
    if not segments:
        segments = [(4096, len(data))]
    blob = b"".join(data[a:b] for a, b in segments)
    if len(blob) < _WINDOW_LEN * 4:
        return []
    step = max(_WINDOW_LEN, (len(blob) - _WINDOW_LEN) // (count * 3))
    picks: list[str] = []
    seen: set[bytes] = set()
    for pos in range(0, len(blob) - _WINDOW_LEN, step):
        w = blob[pos : pos + _WINDOW_LEN]
        if w in seen or len(set(w)) < 20:
            continue
        seen.add(w)
        picks.append(w.hex())
        if len(picks) >= count:
            break
    return picks


def extract_elf_db(install_root: Path) -> dict:
    """Extract Build-IDs and `.text`/`.rodata` byte windows from built QGIS binaries & libs."""
    build_ids: dict[str, str] = {}
    windows: dict[str, list[str]] = {}
    targets: list[Path] = []
    for sub in ("bin", "lib"):
        d = install_root / sub
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            try:
                st = p.lstat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            try:
                with p.open("rb") as f:
                    if f.read(4) == b"\x7fELF":
                        targets.append(p)
            except OSError:
                continue

    for prog in targets:
        rel = str(prog.relative_to(install_root))
        bids, _, _ = _parse_elf_meta(prog)
        for bid in bids:
            build_ids[bid.lower()] = rel
        # Sample byte windows for core QGIS executables and shared libraries.
        if prog.name in ("qgis", "qgis.bin", "qgis_process", "qgis_process.bin") or prog.name.startswith("libqgis_"):
            picks = _sample_elf_windows(prog)
            if len(picks) >= 16:
                windows[rel] = picks
    return {"build_ids": build_ids, "windows": windows}


def main() -> int:
    if len(sys.argv) != 5:
        print(
            "usage: upstream_fingerprints.py SRC_DIR INSTALL_DIR OUT_SHA256 OUT_ELF_JSON",
            file=sys.stderr,
        )
        return 2
    src_dir, inst_dir, out_sha, out_elf = (Path(a) for a in sys.argv[1:5])
    fps = extract_source_fingerprints(src_dir)
    out_sha.write_text("\n".join(fps) + "\n", encoding="utf-8")
    elf_db = extract_elf_db(inst_dir)
    out_elf.write_text(json.dumps(elf_db, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"wrote {len(fps)} source fingerprints and "
        f"{len(elf_db['build_ids'])} ELF Build-IDs / {len(elf_db['windows'])} signature sets"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
