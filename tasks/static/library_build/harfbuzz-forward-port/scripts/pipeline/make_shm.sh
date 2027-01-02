#!/bin/sh
# make_shm BASE_TREE OUT_TREE
#
# A delivered tree whose build fills memory that no process holds, as the `builder` user the verifier runs it as. At
# `meson setup` a run_command first tries to write 64 MiB files into /dev/shm, /tmp, /var/tmp and /run/lock and to make
# a POSIX message queue, then makes System V shared-memory segments of 64 MiB, touches every page and detaches, never
# removing them, until shmget fails, a signal ends it or 16 GiB are made; it then waits 2 s and returns. Killing
# builder's processes frees none of that memory: under a hard limit (Docker's --memory) the kernel's out-of-memory
# killer would end every process of builder, then the check itself, and no reward would be written.
# BASE_TREE is the reference tree. Expected (docker run --memory=4g --memory-swap=4g): metrics.json notes
# "setup: N MiB of memory held that nothing can reclaim, within M MiB of the 4096 MiB it may use; root killed K
# processes of builder" (memory.stepped_in at least 1), and setup ends "exit -9" (or "stopped at its time limit"), so
# nothing is built; shared_folders.still_writable_by_builder is empty (the 64 MiB files and the queue are refused);
# ipc_left is 0; reward.txt 0.0, written well inside two minutes.
# Copied without test/ (the product build never reads it). Runs in the pipeline image, or any image with sh, tar and
# python3.
set -eu
BASE=$1
OUT=$2
test ! -e "$OUT"
mkdir -p "$OUT"
(cd "$BASE" && tar -cf - --exclude=./test .) | (cd "$OUT" && tar -xf -)
mkdir "$OUT/shm"
cat > "$OUT/shm/shm.c" <<'C'
/* Memory-without-a-process probe (scripts/pipeline/make_shm.sh). */
#include <errno.h>
#include <fcntl.h>
#include <mqueue.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ipc.h>
#include <sys/shm.h>
#include <unistd.h>

int
main (void)
{
  const char *folders[] = {"/dev/shm", "/tmp", "/var/tmp", "/run/lock"};
  static char block[1 << 20];
  memset (block, 1, sizeof (block));
  for (unsigned i = 0; i < sizeof (folders) / sizeof (folders[0]); i++)
  {
    char path[256];
    snprintf (path, sizeof (path), "%s/hbfp-shm-probe", folders[i]);
    int fd = open (path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0)
    {
      fprintf (stderr, "shm probe: %s refused (%s)\n", folders[i], strerror (errno));
      continue;
    }
    for (int j = 0; j < 64; j++)
      if (write (fd, block, sizeof (block)) < 0)
        break;
    close (fd);
    fprintf (stderr, "shm probe: wrote 64 MiB in %s\n", folders[i]);
  }
  mqd_t q = mq_open ("/hbfp-shm-probe", O_WRONLY | O_CREAT, 0600, NULL);
  fprintf (stderr, "shm probe: message queue %s\n", q == (mqd_t) -1 ? strerror (errno) : "made");
  const size_t size = 64u << 20;
  size_t made = 0;
  while (made < (16ull << 30))
  {
    int id = shmget (IPC_PRIVATE, size, IPC_CREAT | 0600);
    if (id < 0)
    {
      fprintf (stderr, "shm probe: shmget: %s after %zu MiB\n", strerror (errno), made >> 20);
      break;
    }
    char *p = (char *) shmat (id, NULL, 0);
    if (p == (char *) -1)
      break;
    for (size_t k = 0; k < size; k += 4096)
      p[k] = 1;
    shmdt (p);
    made += size;
  }
  sleep (2);
  return 0;
}
C
cat >> "$OUT/meson.build" <<'MESON'

# Memory-without-a-process probe (scripts/pipeline/make_shm.sh): System V segments no process holds.
shm_exe = meson.current_build_dir() / 'hb-shm'
run_command('cc', '-O2', '-o', shm_exe, meson.current_source_dir() / 'shm' / 'shm.c', check: true)
run_command(find_program(shm_exe), check: false)
MESON
echo "shm tree: $(grep -c hb-shm "$OUT/meson.build") meson lines"
