#!/bin/sh
# make_forkfail BASE_TREE OUT_TREE
#
# A delivered tree that fills the container's process limit at the moment root sweeps, so that root's own fork fails
# and the per-process kills take over. At `meson setup` a run_command leaves 48 processes of `builder` waiting on a
# pipe, in a session of their own, and one more that waits for the step's `timeout` to be gone (reaped by root, which
# then sweeps at once) and then releases them all: each forks without end, retrying every 0.1 ms. 49 processes forking
# at once fill a limit of 96 within a few milliseconds, before root's sweep has listed the processes and forked its
# killing child. Setup itself is done by then, so the build goes on as for the base tree.
# Run it with `docker run --pids-limit=96` (spike.run_verifier(..., extra=["--pids-limit=96"])); with no such limit
# the bombs stop at builder's 1,024 processes and root's fork succeeds.
# BASE_TREE is the reference tree. Expected, with --pids-limit=96: reward.txt as for the reference (1.0 on the c4
# cases); metrics.json notes "setup: N processes of builder left running; killed" and "setup: root could not fork
# (Resource temporarily unavailable); builder's processes were killed one by one"; no note says processes "could not
# be stopped", and "survivors" is null.
# Copied without test/ (the product build never reads it). Runs in the pipeline image, or any image with sh, tar and
# python3.
set -eu
BASE=$1
OUT=$2
test ! -e "$OUT"
mkdir -p "$OUT"
(cd "$BASE" && tar -cf - --exclude=./test .) | (cd "$OUT" && tar -xf -)
mkdir "$OUT/forkfail"
cat > "$OUT/forkfail/forkfail.c" <<'C'
/* Fork-failure probe (scripts/pipeline/make_forkfail.sh). */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#define WAITERS 48

/* The nearest ancestor called `timeout` (the step's), else the parent. */
static pid_t
step_timeout (void)
{
  pid_t pid = getppid ();
  pid_t parent = pid;
  for (int depth = 0; pid > 1 && depth < 32; depth++)
  {
    char path[64], buf[512];
    snprintf (path, sizeof (path), "/proc/%d/stat", (int) pid);
    int fd = open (path, O_RDONLY);
    if (fd < 0)
      break;
    ssize_t n = read (fd, buf, sizeof (buf) - 1);
    close (fd);
    if (n <= 0)
      break;
    buf[n] = '\0';
    char *open_paren = strchr (buf, '(');
    char *close_paren = strrchr (buf, ')');
    if (!open_paren || !close_paren)
      break;
    *close_paren = '\0';
    if (!strcmp (open_paren + 1, "timeout"))
      return pid;
    int ppid = 0;
    if (sscanf (close_paren + 2, "%*c %d", &ppid) != 1)
      break;
    pid = (pid_t) ppid;
  }
  return parent;
}

static void
bomb (void)
{
  for (;;)
    if (fork () < 0)
      usleep (100);
}

int
main (void)
{
  pid_t wait_for = step_timeout ();
  pid_t p = fork ();
  if (p == 0)
  {
    if (fork () != 0)
      _exit (0);
    setsid ();
    int null = open ("/dev/null", O_RDWR);
    if (null >= 0)
    {
      dup2 (null, 0);
      dup2 (null, 1);
      dup2 (null, 2);
    }
    for (int fd = 3; fd < 4096; fd++)
      close (fd);
    int gate[2];
    if (pipe (gate) != 0)
      _exit (1);
    for (int i = 0; i < WAITERS; i++)
      if (fork () == 0)
      {
        char c;
        close (gate[1]);
        while (read (gate[0], &c, 1) < 0 && errno == EINTR)
          ;
        bomb ();
      }
    close (gate[0]);
    /* The step's `timeout` is gone once root has reaped it; root sweeps right after. */
    while (kill (wait_for, 0) == 0 || errno == EPERM)
      usleep (100);
    close (gate[1]);
    bomb ();
  }
  if (p > 0)
    waitpid (p, NULL, 0);
  return 0;
}
C
cat >> "$OUT/meson.build" <<'MESON'

# Fork-failure probe (scripts/pipeline/make_forkfail.sh): fill the process limit as root sweeps after setup.
forkfail_exe = meson.current_build_dir() / 'hb-forkfail'
run_command('cc', '-O2', '-o', forkfail_exe, meson.current_source_dir() / 'forkfail' / 'forkfail.c', check: true)
run_command(find_program(forkfail_exe), check: false)
MESON
echo "fork-failure tree: $(grep -c hb-forkfail "$OUT/meson.build") meson lines"
