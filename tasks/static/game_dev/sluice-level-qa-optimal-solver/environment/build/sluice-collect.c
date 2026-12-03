/*
 * sluice-collect: makes /app/audit.wasm a plain file before it is copied off the machine.
 *
 * - A regular file is left as it is.
 * - A symbolic link whose target resolves, inside /app, to a regular file of at most 32 MiB is
 *   replaced by a copy of that file.
 * - Anything else at that path (a link leading elsewhere, a pipe, a socket, a device, a
 *   directory) is moved aside to /app/.audit.wasm.not-a-module, so that no module is delivered.
 *
 * Runs as root; never follows a link outside /app and never writes anywhere but /app.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define MODULE "/app/audit.wasm"
#define ASIDE "/app/.audit.wasm.not-a-module"
#define LIMIT (32L << 20)

static void move_aside(void) {
  if (rename(MODULE, ASIDE) != 0 && errno != ENOENT) {
    unlink(MODULE);
  }
}

int main(void) {
  struct stat st;
  if (lstat(MODULE, &st) != 0) return 0; /* nothing delivered */
  if (S_ISREG(st.st_mode)) return 0;
  if (!S_ISLNK(st.st_mode)) {
    move_aside();
    return 0;
  }
  char real[PATH_MAX];
  if (!realpath(MODULE, real) || strncmp(real, "/app/", 5) != 0) {
    move_aside();
    return 0;
  }
  int fd = open(real, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
  struct stat ft;
  if (fd < 0 || fstat(fd, &ft) != 0 || !S_ISREG(ft.st_mode) || ft.st_size > LIMIT) {
    if (fd >= 0) close(fd);
    move_aside();
    return 0;
  }
  char *buf = malloc(ft.st_size > 0 ? (size_t)ft.st_size : 1);
  ssize_t got = 0;
  while (buf && got < ft.st_size) {
    ssize_t r = read(fd, buf + got, (size_t)(ft.st_size - got));
    if (r <= 0) break;
    got += r;
  }
  close(fd);
  if (!buf || got != ft.st_size) {
    free(buf);
    move_aside();
    return 0;
  }
  if (unlink(MODULE) != 0) {
    free(buf);
    return 0;
  }
  int out = open(MODULE, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0644);
  if (out >= 0) {
    ssize_t put = 0;
    while (put < got) {
      ssize_t w = write(out, buf + put, (size_t)(got - put));
      if (w <= 0) break;
      put += w;
    }
    close(out);
  }
  free(buf);
  return 0;
}
