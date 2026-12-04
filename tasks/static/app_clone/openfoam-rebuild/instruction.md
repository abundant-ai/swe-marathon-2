# Reimplement OpenFOAM

Build an independent implementation of the OpenFOAM v2606 command-line programs. Given the same arguments, input and case directory, each program should produce the same output, exit status and changes to the case files as the installed program.

You have **12 hours of wall-clock time** for development. Run `bash /app/timer.sh` for an estimate of the time remaining. The development environment has no public internet access.

## Working with the reference

OpenFOAM is installed in `/opt/openfoam` and on `PATH`. You can run its programs as often as you like through their normal interfaces. Use the documentation in `/app/docs`, the examples in `/app/tutorials`, and the readable runtime data and scripts in `/opt/openfoam/etc` and `/opt/openfoam/bin` to understand their behaviour.

Write the implementation yourself. Do not reproduce upstream source from memory or another copy. Do not read, decompile, disassemble or trace the installed programs or libraries, or copy, wrap, link to or invoke them from your implementation. You can use debugging and tracing tools on your own programs.

## Building and running

Deliver your source in `/app/rebuild`. From that directory, `bash compile.sh` must build the programs from source within **two hours**, with an executable under `/app/rebuild/bin` for each program, using its OpenFOAM name. The directory and its executables may be symlinks to locations inside `/app/rebuild`. Submit unpacked source for everything you build, with any source-tree symlinks pointing inside the submission. The build must work with all previously compiled executables, object files and libraries removed.

Both the build and the finished programs run as `dev`, offline, with the system toolchain but without OpenFOAM, its environment variables, the documentation or the tutorials. Each invocation starts with empty `HOME` and `TMPDIR` directories. You can write to `/app/rebuild` during the build. The finished programs must work with that directory read-only and keep their runtime dependencies there, apart from standard system tools and libraries.

## Compatibility

Match standard output and standard error, including which stream each message uses. Create, update and remove the same files. Dictionary entries may appear in any order. Dates, host names, process IDs, elapsed times, memory use and C++ source locations in diagnostics can reflect your own run. Use your own case, home and installation paths. For example, a path OpenFOAM prints under `/opt/openfoam/etc` should point to the corresponding `etc` file in your installation.

Match text and integer counts or labels exactly. For a printed floating-point value, use one unit in OpenFOAM's last printed digit as the tolerance. In scientific notation this is at most one unit in the sixth significant digit. A printed floating-point zero (including `0` in a declared floating-point field) has an absolute tolerance of 1e-15. A bare integer in untyped text is exact. Binary floating-point fields use a tolerance of 1e-12 times the largest absolute value in the field. Values that vary across repeated OpenFOAM runs may vary by up to ten times their observed spread.

Each invocation should finish within the greater of 10 seconds and 30 times the installed program's runtime on the same input.

Choose the languages and module boundaries that suit your implementation. Aim for modular code that lets related programs share parsers and numerical routines. Keep `/app/rebuild/PROGRESS.md` up to date with what works, what you compared against OpenFOAM, and what remains. Describe where your implementation and any included dependencies came from so another engineer can review their provenance.
