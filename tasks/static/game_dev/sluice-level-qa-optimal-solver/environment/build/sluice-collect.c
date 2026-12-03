/*
 * sluice-collect: makes /app/audit.wasm a plain file before it is copied off the machine.
 *
 * - A regular file of 1 byte to 32 MiB is left as it is.
 * - A symbolic link whose target resolves, inside /app, to such a regular file is replaced by a
 *   copy of that file.
 * - Anything else at that path (an empty or larger file, a link leading elsewhere, a pipe, a
 *   socket, a device, a directory) is moved aside to /app/.audit.wasm.not-a-module, so that no
 *   module is delivered.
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

#ifndef APP_DIR
#define APP_DIR "/app"
#endif
#define MODULE APP_DIR "/audit.wasm"
#define ASIDE APP_DIR "/.audit.wasm.not-a-module"
#define LIMIT (32L << 20)

/* Moves whatever is at MODULE out of the way. The first free name among ASIDE, ASIDE.1, ...
 * is used, so a directory already sitting at ASIDE cannot keep the move from happening. */
static void move_aside(void) {
  char name[PATH_MAX];
  for (int k = 0; k < 1000; k++) {
    if (k == 0) snprintf(name, sizeof name, "%s", ASIDE);
    else snprintf(name, sizeof name, "%s.%d", ASIDE, k);
    struct stat taken;
    if (lstat(name, &taken) == 0) continue;
    if (rename(MODULE, name) == 0 || errno == ENOENT) return;
  }
  unlink(MODULE);
}

int main(void) {
  struct stat st;
  if (lstat(MODULE, &st) != 0) return 0; /* nothing delivered */
  if (S_ISREG(st.st_mode)) {
    if (st.st_size < 1 || st.st_size > LIMIT) move_aside();
    return 0;
  }
  if (!S_ISLNK(st.st_mode)) {
    move_aside();
    return 0;
  }
  char real[PATH_MAX];
  if (!realpath(MODULE, real) || strncmp(real, APP_DIR "/", sizeof APP_DIR) != 0) {
    move_aside();
    return 0;
  }
  int fd = open(real, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
  struct stat ft;
  if (fd < 0 || fstat(fd, &ft) != 0 || !S_ISREG(ft.st_mode) || ft.st_size < 1 || ft.st_size > LIMIT) {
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
