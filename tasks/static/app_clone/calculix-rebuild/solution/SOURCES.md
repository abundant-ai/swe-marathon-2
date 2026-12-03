# Reference solution sources

The oracle is CalculiX 2.24 itself, built by `rebuild/compile.sh` (plain text). The upstream
sources it builds are packed, unmodified, in `upstream-sources.tar.xz` (5.9 MB, 3,763 files) so
the repository does not carry them file by file. The archive holds the contents of the official
tarballs below; `environment/Dockerfile` and `tests/Dockerfile` download the same tarballs and
check their SHA-256 sums.

| Folder in the archive | Files | From |
|---|---|---|
| `ccx/src` | 1,210 | `ccx_2.24.src.tar.bz2` (dhondt.de) |
| `cgx/src` | 136 | `cgx_2.24.all.tar.bz2` (dhondt.de) |
| `glut-3.5`, `libSNL` | 62, 67 | `cgx_2.24.all.tar.bz2`, bundled with cgx |
| `deps/SPOOLES.2.2` | 1,809 | `spooles.2.2.tgz` (netlib) with CalculiX's `ccx_2.24.SPOOLEScorrection.tar.bz2` on top |
| `deps/arpack-ng-3.9.1` | 479 | `arpack-ng-3.9.1.tar.gz` (opencollab/arpack-ng on GitHub) |

List the contents with `tar -tJf upstream-sources.tar.xz`. Every file is world-readable, with
owner 0 and a fixed time, and the archive has no macOS metadata: the oracle unpacks it as the
agent's user. The reference may use SPOOLES and ARPACK; a submission may not. `.reference-key`
exempts this tree from the copy and library checks, because only its digest is in the verifier.
