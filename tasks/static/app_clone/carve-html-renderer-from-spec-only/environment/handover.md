# How our build installs and runs `carve`

## Installing `/app/rebuild`

We install `/app/rebuild` on the build machines as one directory.

- Keep it under 2 GB (2,000,000,000 bytes) and 200,000 files, directories and links, with no file
  that has more than 1,000 hard links, no path inside it longer than 2,048 bytes and nothing more
  than 256 levels below its top.
- Every process you started is ended before the install; if one cannot be, nothing is installed.
- The install carries files, directories and links that stay inside the directory. It moves out
  whatever is past the path or depth limit and leaves out devices, pipes and sockets. It rewrites a
  link to somewhere else inside as a relative one. It replaces a link to a file or directory
  outside with a copy of it, made as your user, while the disk has room for twice its size and
  64 MiB besides with 64 inodes to spare; it drops the link otherwise, and drops a link that leads
  nowhere or to something your user cannot read.
- It handles links within two minutes: a link not reached by then, or whose copy has not finished,
  is dropped, with nothing of a half-made copy left behind. It measures the directory within nine
  minutes of its start; a directory not measured by then is not installed.
- The names `.fsmaint` and `.fsmaint.json` at the top of `/app/rebuild` are the install's own.
- No file in it may hold a WebAssembly module, whether on its own, inside another file, or as a
  member of a gzip, tar or zip archive in it; a directory with one is not installed.
- It installs nothing over the size, entry or hard-link limits, nor what the disk lacks the room to
  pack: its size, 4 KB for each entry, twice the install's own record of it (at most 56 MiB) and
  32 MiB besides, with 16 inodes free.

## The machines

Our build machines are 64-bit x86, as is this machine. The Ubuntu packages this machine was built
with, and theirs, come from one dated snapshot of the Ubuntu archive, so the Python 3.12 and the C
library here are the ones the pages are rendered with. Go and Rust here come from their own
releases. The build machines have no Go, Rust or C compilers.

## Each run

Our build renders each page in a sandbox of its own.

- `carve` runs there as an unprivileged user that cannot write to `/app/rebuild`, in a new working
  directory that holds only that page's files, with `HOME` and `TMPDIR` set to new empty
  directories; nothing one render leaves behind is still there for the next.
- Its environment holds only `PATH=/usr/local/bin:/usr/bin:/bin`, `LANG` and `LC_ALL` set to
  `C.UTF-8`, `TERM=dumb`, `NO_COLOR=1`, `HOME` and `TMPDIR`. Its standard input and output are
  pipes, never a terminal, and its standard error is discarded. It has no network.
- The sandbox limits the main thread's stack to 8 MiB and allows at most 512 processes and threads,
  1,024 open files per process, files of at most 256 MiB and no core files. It runs 64-bit
  programs only: a build for 32-bit x86 or x32 can make no system call there.
- Each run finishes within 2 seconds, which is what our build gives one page, writes at most 1 MB
  (1,000,000 bytes) to standard output, uses at most 4 GiB of memory (pipe buffers and other memory
  held for it included), and adds at most 1 GiB and 100,000 files, directories and links to the
  disk (the page's own files and the run's directories count). carve-rs took a few milliseconds
  per page.

## All runs

Our build renders its pages, about 1,800 of them, one after another, and all of those runs
together, with the sandbox's setup and cleanup between them, get 80 minutes: a page still waiting
when they are up is not rendered.
