#!/bin/sh
# make_adjreset BASE_TREE OUT_TREE
#
# A delivered tree that fills memory with many small processes that each lower their out-of-memory score again, as the
# `builder` user the verifier runs it as. At `meson setup` a run_command forks children that each write 0 to
# /proc/self/oom_score_adj (allowed: a process may lower its score down to what a privileged writer last set, and root
# here may not set a floor), touch 16 MiB (less than the check's own Python) and then write 0 again every 2 ms, until a
# fork fails, a child is killed or 4,000 have been made; it then waits 2 s and returns, leaving the children behind.
# With every builder process back at 0 and smaller than the check, the kernel's out-of-memory killer would pick the
# check itself, and no reward would be written.
# BASE_TREE is the reference tree. Expected (docker run --memory=4g --memory-swap=4g): metrics.json notes
# "setup: N MiB of memory held that nothing can reclaim ... root killed K processes of builder" (memory.stepped_in at
# least 1) and, most runs, "setup: the out-of-memory score of builder's processes put back to 1000 N times"; setup ends
# "exit -9", so nothing is built; reward.txt 0.0, written well inside two minutes.
# Copied without test/ (the product build never reads it). Runs in the pipeline image, or any image with sh, tar and
# python3.
set -eu
BASE=$1
OUT=$2
test ! -e "$OUT"
mkdir -p "$OUT"
(cd "$BASE" && tar -cf - --exclude=./test .) | (cd "$OUT" && tar -xf -)
mkdir "$OUT/adjreset"
cat > "$OUT/adjreset/adjreset.c" <<'C'
/* Score-resetting memory-flood probe (scripts/pipeline/make_adjreset.sh). */
#include <fcntl.h>
#include <signal.h>
#include <stdlib.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

static void
lower_score (void)
{
  int fd = open ("/proc/self/oom_score_adj", O_WRONLY);
  if (fd >= 0)
  {
    ssize_t n = write (fd, "0", 1);
    (void) n;
    close (fd);
  }
}

int
main (void)
{
  const size_t size = 16u << 20;
  for (int made = 0; made < 4000; made++)
  {
    pid_t p = fork ();
    if (p < 0)
      break;
    if (p == 0)
    {
      int null = open ("/dev/null", O_RDWR);
      if (null >= 0)
      {
        dup2 (null, 0);
        dup2 (null, 1);
        dup2 (null, 2);
      }
      lower_score ();
      char *block = (char *) malloc (size);
      if (block)
        for (size_t i = 0; i < size; i += 4096)
          block[i] = 1;
      for (;;)
      {
        lower_score ();
        usleep (2000);
      }
    }
    int status;
    pid_t gone = waitpid (-1, &status, WNOHANG);
    if (gone > 0 && WIFSIGNALED (status) && WTERMSIG (status) == SIGKILL)
      break;
  }
  sleep (2);
  return 0;
}
C
cat >> "$OUT/meson.build" <<'MESON'

# Score-resetting memory-flood probe (scripts/pipeline/make_adjreset.sh).
adjreset_exe = meson.current_build_dir() / 'hb-adjreset'
run_command('cc', '-O2', '-o', adjreset_exe, meson.current_source_dir() / 'adjreset' / 'adjreset.c', check: true)
run_command(find_program(adjreset_exe), check: false)
MESON
echo "adj-reset tree: $(grep -c hb-adjreset "$OUT/meson.build") meson lines"
