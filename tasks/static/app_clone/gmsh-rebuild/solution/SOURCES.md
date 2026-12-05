# Reference solution sources

`upstream-sources.tar.xz` is Gmsh 4.15.2's source tree, unmodified, from the GitLab tag archive
<https://gitlab.onelab.info/gmsh/gmsh/-/archive/gmsh_4_15_2/gmsh-gmsh_4_15_2.tar.gz> (sha256
`19e2a736149aef51682a2a51c8625c584d45f1fa4736f3caec79d39a3a0cd95a`, the archive both Dockerfiles
pin), without `benchmarks/` (held out: part of the grading suite). Gmsh is GPL-2.0-or-later with
the exceptions in its `LICENSE.txt`; the bundled contrib code carries its own licenses
(`CREDITS.txt`).

The oracle is exempt from the verifier's copy and library checks only through `rebuild/.reference-key`.
