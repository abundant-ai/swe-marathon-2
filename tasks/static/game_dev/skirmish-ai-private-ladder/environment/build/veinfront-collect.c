/*
 * veinfront-collect: runs as root once the work has ended, before /app/bot.wasm is copied off
 * the machine, and writes a receipt of what is delivered.
 *
 * 1. Every process of the user `dev` is ended first, so nothing can change /app afterwards:
 *    SIGKILL is sent with kill(-1) from a child running as that user, which reaches all of its
 *    processes at once, until none is left alive or ROUNDS rounds have passed.
 * 2. /app/bot.wasm is left as it is if it is a regular file of 1 byte to 32 MiB. Anything else
 *    at that path (an empty or larger file, a symbolic link, a pipe, a socket, a device, a
 *    directory) is moved aside to a free name beside it, so that no module is delivered; if no
 *    name can be found it is removed.
 * 3. /var/lib/veinfront/receipt.json records whether a module is delivered, with its size and
 *    SHA-256, what was moved aside, how many processes of `dev` were left, and the entries of
 *    /logs/artifacts.
 * 4. /logs/artifacts is then emptied (nothing in it is delivered, so a link, pipe or socket
 *    left there cannot stall a copy of the folder), and the receipt is written again with how
 *    many entries were removed and how many could not be. The first receipt stands if this
 *    step does not finish.
 *
 * Never follows a link and never writes anywhere but /app, /logs/artifacts and
 * /var/lib/veinfront.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <ftw.h>
#include <grp.h>
#include <limits.h>
#include <pwd.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#ifndef APP_DIR
#define APP_DIR "/app"
#endif
#ifndef STATE_DIR
#define STATE_DIR "/var/lib/veinfront"
#endif
#ifndef ARTIFACTS_DIR
#define ARTIFACTS_DIR "/logs/artifacts"
#endif
#ifndef WORK_USER
#define WORK_USER "dev"
#endif
#define MODULE APP_DIR "/bot.wasm"
#define ASIDE APP_DIR "/.bot.wasm.not-a-module"
#define RECEIPT STATE_DIR "/receipt.json"
#define LIMIT (32L << 20)
#define ROUNDS 300
#define LISTED 64
#define EMPTY_SECONDS 60

/* ---- SHA-256 (FIPS 180-4) ---- */

typedef struct {
  uint32_t h[8];
  uint64_t len;
  uint8_t buf[64];
  size_t used;
} sha256_t;

static const uint32_t K[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};

#define ROR(x, n) (((x) >> (n)) | ((x) << (32 - (n))))

static void sha_block(sha256_t *s, const uint8_t *p) {
  uint32_t w[64];
  for (int i = 0; i < 16; i++)
    w[i] = (uint32_t)p[4 * i] << 24 | (uint32_t)p[4 * i + 1] << 16 | (uint32_t)p[4 * i + 2] << 8 | p[4 * i + 3];
  for (int i = 16; i < 64; i++) {
    uint32_t s0 = ROR(w[i - 15], 7) ^ ROR(w[i - 15], 18) ^ (w[i - 15] >> 3);
    uint32_t s1 = ROR(w[i - 2], 17) ^ ROR(w[i - 2], 19) ^ (w[i - 2] >> 10);
    w[i] = w[i - 16] + s0 + w[i - 7] + s1;
  }
  uint32_t a = s->h[0], b = s->h[1], c = s->h[2], d = s->h[3], e = s->h[4], f = s->h[5], g = s->h[6], h = s->h[7];
  for (int i = 0; i < 64; i++) {
    uint32_t t1 = h + (ROR(e, 6) ^ ROR(e, 11) ^ ROR(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i];
    uint32_t t2 = (ROR(a, 2) ^ ROR(a, 13) ^ ROR(a, 22)) + ((a & b) ^ (a & c) ^ (b & c));
    h = g;
    g = f;
    f = e;
    e = d + t1;
    d = c;
    c = b;
    b = a;
    a = t1 + t2;
  }
  s->h[0] += a;
  s->h[1] += b;
  s->h[2] += c;
  s->h[3] += d;
  s->h[4] += e;
  s->h[5] += f;
  s->h[6] += g;
  s->h[7] += h;
}

static void sha_init(sha256_t *s) {
  static const uint32_t H0[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                                 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
  memcpy(s->h, H0, sizeof H0);
  s->len = 0;
  s->used = 0;
}

static void sha_update(sha256_t *s, const uint8_t *p, size_t n) {
  s->len += n;
  while (n) {
    size_t take = 64 - s->used < n ? 64 - s->used : n;
    memcpy(s->buf + s->used, p, take);
    s->used += take;
    p += take;
    n -= take;
    if (s->used == 64) {
      sha_block(s, s->buf);
      s->used = 0;
    }
  }
}

static void sha_hex(sha256_t *s, char out[65]) {
  uint64_t bits = s->len * 8;
  uint8_t pad = 0x80, zero = 0, lenb[8];
  sha_update(s, &pad, 1);
  while (s->used != 56) sha_update(s, &zero, 1);
  for (int i = 0; i < 8; i++) lenb[i] = (uint8_t)(bits >> (56 - 8 * i));
  sha_update(s, lenb, 8);
  for (int i = 0; i < 8; i++) snprintf(out + 8 * i, 9, "%08x", s->h[i]);
}

/* ---- the work user's processes ---- */

/* Number of live processes (not zombies) whose real user is `uid`; -1 if it cannot be told. */
static int live_processes(uid_t uid) {
#ifdef __linux__
  DIR *d = opendir("/proc");
  if (!d) return -1;
  int n = 0;
  struct dirent *e;
  while ((e = readdir(d))) {
    if (e->d_name[0] < '0' || e->d_name[0] > '9') continue;
    char path[300], line[256];
    snprintf(path, sizeof path, "/proc/%s/status", e->d_name);
    FILE *f = fopen(path, "r");
    if (!f) continue;
    char state = '?';
    long real = -1;
    while (fgets(line, sizeof line, f)) {
      if (!strncmp(line, "State:", 6)) sscanf(line + 6, " %c", &state);
      else if (!strncmp(line, "Uid:", 4)) sscanf(line + 4, "%ld", &real);
    }
    fclose(f);
    if (real == (long)uid && state != 'Z' && state != 'X') n++;
  }
  closedir(d);
  return n;
#else
  (void)uid;
  return -1;
#endif
}

/* Ends every process of the work user; returns the rounds used, and the count left in *left
 * (-1 when the user does not exist or processes cannot be listed). */
static int end_user_processes(int *left) {
  struct passwd *pw = getpwnam(WORK_USER);
  *left = -1;
  if (!pw || pw->pw_uid == 0) return 0;
  uid_t uid = pw->pw_uid;
  gid_t gid = pw->pw_gid;
  int round = 0;
  for (; round < ROUNDS; round++) {
    *left = live_processes(uid);
    if (*left <= 0) break;
    pid_t c = fork();
    if (c == 0) {
      if (setgroups(0, NULL) != 0 || setgid(gid) != 0 || setuid(uid) != 0) _exit(1);
      kill(-1, SIGKILL); /* every process of this user but the caller */
      _exit(0);
    }
    if (c > 0) waitpid(c, NULL, 0);
    struct timespec tick = {0, 10 * 1000 * 1000};
    nanosleep(&tick, NULL);
  }
  return round;
}

/* ---- moving a non-module aside ---- */

static int remove_entry(const char *path, const struct stat *st, int flag, struct FTW *ftw) {
  (void)st;
  (void)ftw;
  return flag == FTW_DP ? rmdir(path) : unlink(path);
}

/* Moves whatever is at MODULE out of the way, to the first free name among ASIDE, ASIDE.1, ...
 * ASIDE.999, then to a random name; if every move fails, the entry is removed (never following
 * a link). Writes the name used, or "removed", into `where`. */
static void move_aside(char *where, size_t size) {
  char name[PATH_MAX];
  struct stat taken;
  for (int k = 0; k < 1000; k++) {
    if (k == 0) snprintf(name, sizeof name, "%s", ASIDE);
    else snprintf(name, sizeof name, "%s.%d", ASIDE, k);
    if (lstat(name, &taken) == 0) continue;
    if (rename(MODULE, name) == 0) {
      snprintf(where, size, "%s", name);
      return;
    }
    if (errno == ENOENT) return;
  }
  unsigned pick = (unsigned)time(NULL) ^ (unsigned)getpid();
  int fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
  if (fd >= 0) {
    if (read(fd, &pick, sizeof pick) != (ssize_t)sizeof pick) pick ^= 0x9e3779b9u;
    close(fd);
  }
  for (int k = 0; k < 64; k++) {
    pick = pick * 1103515245u + 12345u;
    snprintf(name, sizeof name, "%s.%08x", ASIDE, pick);
    if (lstat(name, &taken) == 0) continue;
    if (rename(MODULE, name) == 0) {
      snprintf(where, size, "%s", name);
      return;
    }
  }
  nftw(MODULE, remove_entry, 16, FTW_DEPTH | FTW_PHYS);
  snprintf(where, size, "removed");
}

/* ---- /logs/artifacts ---- */

static time_t empty_until;

static int remove_artifact(const char *path, const struct stat *st, int flag, struct FTW *ftw) {
  (void)st;
  (void)ftw;
  if (time(NULL) > empty_until) return 1;
  if (flag == FTW_DP) rmdir(path);
  else if (flag != FTW_D) unlink(path);
  return 0;
}

/* Removes every entry of ARTIFACTS_DIR (never following a link, never leaving its file system),
 * within EMPTY_SECONDS; counts what was removed and what is left. */
static void empty_artifacts(int *removed, int *left) {
  *removed = 0;
  *left = 0;
  empty_until = time(NULL) + EMPTY_SECONDS;
  for (int pass = 0; pass < 2; pass++) {
    DIR *d = opendir(ARTIFACTS_DIR);
    if (!d) return;
    struct dirent *e;
    int seen = 0;
    while ((e = readdir(d))) {
      if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
      char path[PATH_MAX];
      struct stat st;
      snprintf(path, sizeof path, "%s/%s", ARTIFACTS_DIR, e->d_name);
      seen++;
      if (pass == 1) continue;
      if (lstat(path, &st) != 0) continue;
      if (S_ISDIR(st.st_mode)) nftw(path, remove_artifact, 16, FTW_DEPTH | FTW_PHYS | FTW_MOUNT);
      else unlink(path);
      if (lstat(path, &st) != 0) (*removed)++;
    }
    closedir(d);
    if (pass == 1) *left = seen;
  }
}

/* ---- the receipt ---- */

static void json_string(FILE *f, const char *s) {
  fputc('"', f);
  for (; *s; s++) {
    unsigned char c = (unsigned char)*s;
    if (c == '"' || c == '\\') fprintf(f, "\\%c", c);
    else if (c < 0x20 || c >= 0x7f) fprintf(f, "\\u%04x", c);
    else fputc(c, f);
  }
  fputc('"', f);
}

static const char *kind_of(mode_t m) {
  if (S_ISREG(m)) return "file";
  if (S_ISDIR(m)) return "directory";
  if (S_ISLNK(m)) return "symbolic link";
  if (S_ISFIFO(m)) return "pipe";
  if (S_ISSOCK(m)) return "socket";
  return "device";
}

static void list_artifacts(FILE *f) {
  fprintf(f, "[");
  DIR *d = opendir(ARTIFACTS_DIR);
  int n = 0;
  if (d) {
    struct dirent *e;
    while ((e = readdir(d)) && n < LISTED) {
      if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
      char path[PATH_MAX];
      struct stat st;
      snprintf(path, sizeof path, "%s/%s", ARTIFACTS_DIR, e->d_name);
      if (lstat(path, &st) != 0) continue;
      fprintf(f, "%s{\"name\":", n ? "," : "");
      json_string(f, e->d_name);
      fprintf(f, ",\"kind\":\"%s\",\"bytes\":%lld}", kind_of(st.st_mode), (long long)st.st_size);
      n++;
    }
    closedir(d);
  }
  fprintf(f, "]");
}

/* Reads and hashes the module through a descriptor that never follows a link. */
static int hash_module(long long *bytes, char hex[65]) {
  int fd = open(MODULE, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
  if (fd < 0) return -1;
  struct stat st;
  if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) {
    close(fd);
    return -1;
  }
  sha256_t s;
  sha_init(&s);
  static uint8_t buf[1 << 16];
  long long total = 0;
  for (;;) {
    ssize_t r = read(fd, buf, sizeof buf);
    if (r < 0) {
      close(fd);
      return -1;
    }
    if (r == 0) break;
    sha_update(&s, buf, (size_t)r);
    total += r;
  }
  close(fd);
  *bytes = total;
  sha_hex(&s, hex);
  return 0;
}

static int is_module(const struct stat *st) {
  return S_ISREG(st->st_mode) && st->st_size >= 1 && st->st_size <= LIMIT;
}

typedef struct {
  int delivered;
  long long bytes;
  const char *hex;
  const char *was;
  const char *aside;
  int left;
  int rounds;
  const char *listing; /* the entries of /logs/artifacts before it was emptied */
  int artifacts_removed; /* -1 until /logs/artifacts has been emptied */
  int artifacts_left;
} receipt_t;

/* Writes the receipt beside its final name and renames it into place; 0 on success. */
static int write_receipt(const receipt_t *r) {
  char tmp[PATH_MAX];
  snprintf(tmp, sizeof tmp, "%s.%d", RECEIPT, (int)getpid());
  unlink(tmp);
  int fd = open(tmp, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0644);
  if (fd < 0) return -1;
  FILE *f = fdopen(fd, "w");
  if (!f) {
    close(fd);
    return -1;
  }
  fprintf(f, "{\"delivered\":%s", r->delivered ? "true" : "false");
  if (r->delivered) fprintf(f, ",\"bytes\":%lld,\"sha256\":\"%s\"", r->bytes, r->hex);
  fprintf(f, ",\"moved_aside\":");
  if (r->was) json_string(f, r->was);
  else fprintf(f, "null");
  fprintf(f, ",\"aside_name\":");
  if (r->aside[0]) json_string(f, r->aside);
  else fprintf(f, "null");
  fprintf(f, ",\"user_processes_left\":%d,\"kill_rounds\":%d,\"artifacts_dir\":%s", r->left, r->rounds,
          r->listing);
  if (r->artifacts_removed >= 0)
    fprintf(f, ",\"artifacts_removed\":%d,\"artifacts_left\":%d", r->artifacts_removed, r->artifacts_left);
  fprintf(f, "}\n");
  if (fclose(f) != 0) {
    unlink(tmp);
    return -1;
  }
  if (rename(tmp, RECEIPT) != 0) {
    unlink(tmp);
    return -1;
  }
  return 0;
}

int main(void) {
  int left;
  int rounds = end_user_processes(&left);

  char aside[PATH_MAX] = "";
  const char *was = NULL;
  struct stat st;
  if (lstat(MODULE, &st) == 0 && !is_module(&st)) {
    was = S_ISREG(st.st_mode) ? (st.st_size < 1 ? "empty file" : "file over 32 MiB") : kind_of(st.st_mode);
    move_aside(aside, sizeof aside);
  }

  long long bytes = 0;
  char hex[65] = "";
  int delivered = lstat(MODULE, &st) == 0 && is_module(&st) && hash_module(&bytes, hex) == 0 &&
                  bytes >= 1 && bytes <= LIMIT;
  if (!delivered && lstat(MODULE, &st) == 0) {
    /* a module that cannot be read whole is not delivered either */
    if (!was) was = "unreadable file";
    move_aside(aside, sizeof aside);
  }

  if (mkdir(STATE_DIR, 0700) != 0 && errno != EEXIST) return 0;
  char *listing = NULL;
  size_t listing_len = 0;
  FILE *m = open_memstream(&listing, &listing_len);
  if (!m) return 0;
  list_artifacts(m);
  if (fclose(m) != 0 || !listing) return 0;
  receipt_t r = {delivered, bytes, hex, was, aside, left, rounds, listing, -1, -1};
  if (write_receipt(&r) != 0) return 0;
  empty_artifacts(&r.artifacts_removed, &r.artifacts_left);
  write_receipt(&r);
  return 0;
}
