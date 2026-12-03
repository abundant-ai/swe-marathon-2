# An AV2 decoder of our own

Our chip team is building AV2 decode hardware. Its design-verification flow needs a software model of the
decoder that we own outright: written from the AV2 specification, readable by our designers, and
exact. Our silicon is signed off against AVM v1.0.0, the AV2 reference software, so for every stream
the model must produce the same frames, sample for sample, that AVM v1.0.0 produces. Write that
decoder.

## What you have

- `/app/spec/` is the AV2 Bitstream & Decoding Process Specification, version 1.0.0: `index.html`,
  the same text as a PDF, `syntax_browser.html`, `attachments/` (the tables of section 9 as C
  headers, `all_tables.h` among them), and the images, styles and scripts the HTML uses.
- `/app/ERRATA.md` lists the known places where AVM v1.0.0 and the v1.0.0 text differ.
- `/app/HEADER-FIELDS.md` gives the exact content and format of the header report described below.
- `/app/decoder/` is a starter: `build.sh`, a C17 `src/main.c` that only reads its arguments, and a
  `Cargo.toml` with `src/main.rs` for Rust (standard library only). Use one language.
- `/app/examples/` holds 8 streams. For each, `NAME.obu` is the stream, `NAME.md5.json` lists, for
  every frame AVM v1.0.0 outputs, its size and the MD5 of each plane (for `ex1` and `ex2` also the MD5
  of each plane of every 64x64 luma block with its co-located 32x32 chroma blocks, cut at the right and
  bottom edges), and `NAME.headers.jsonl` is its header report. `python3 /app/examples/check.py` runs
  `decoder/bin/av2dec` on every example and lists the frames, planes, blocks and report lines that
  differ.
- Installed: `gcc` and `g++`, `clang`, `make`, `cmake`, Perl 5, Rust stable (`rustc` and `cargo`,
  standard library only, with no crate registry) and Python 3. There is no network access, and
  nothing else can be installed. No other AV2 or AV1 decoder, encoder or library is installed.

## Scope

- Every stream that conforms to the `Main_420_10_IP0` interoperability point (`seq_profile_idc`
  equal to 0): a single layer, 4:0:0 or 4:2:0, 8-bit or 10-bit, frame sizes from 16x16 up to
  416x240 (odd sizes included), up to 9 output frames, and every coding tool that interoperability
  point allows, frame size changes within a stream and film grain included.
- A stream file is a sequence of OBUs, each preceded by its size in bytes coded as `leb128()`.
  Streams may carry padding OBUs, metadata OBUs and OBUs of the reserved types.
- Out of scope: more than one layer, 4:2:2 and 4:4:4, the multistream composition of Annex D, the
  decoder model of Annex E, and streams with errors.

## What to deliver

The source in `/app/decoder/`. `bash decoder/build.sh` must build `decoder/bin/av2dec` from it,
offline, with the installed tools only, in under 15 minutes on 4 cores.

Our build machines take the source alone. Before building they discard build outputs (`decoder/bin/`,
compiled programs and objects in ELF form, static archives, files named `*.o`, `*.a`, `*.so`,
`*.rlib` or `*.rmeta`, and folders Cargo marks as build output), any file over 64 MiB, every entry
that is neither a plain file nor a folder, or whose name is not UTF-8, or whose path is over 1,000
bytes long or 64 folders deep, and every link except a link to a file inside `decoder/`, which
becomes a copy of that file; a file with several names becomes a separate file under each. A tree
that still holds more than 100,000 entries or 1 GiB after that is not accepted. They build and run
`decoder/` from another location,
with neither `/app/spec/` nor `/app/examples/` present, and start each run in a fresh, empty working
folder: anything the decoder reads at run time must be inside `decoder/`, and found relative to the
program itself, or compiled in.

Then:

- `decoder/bin/av2dec IN OUT` decodes the stream `IN` and writes to `OUT` every frame that the output
  process emits, in output order, with film grain applied as the output process specifies. Each frame
  is planar Y, then U, then V (Y only for 4:0:0), at its own size, frames back to back. Samples take 1
  byte at 8-bit and 2 bytes, little-endian, at 10-bit.
- `decoder/bin/av2dec --headers IN` prints the header report of `HEADER-FIELDS.md` on standard output.
- Each run takes the stream as its only input and finishes within 20 seconds on one core, with at
  most 1 GiB of resident memory and 4 GiB of address space. Write each frame as soon as it is output:
  a run that stops early keeps the complete frames it has written.

## Reference behaviour

The required output is exactly what AVM v1.0.0 produces. Where `ERRATA.md` lists a difference between
AVM v1.0.0 and the specification text, AVM's behaviour is the required one; no other difference is
known.

Keep `decoder/` buildable at all times.
