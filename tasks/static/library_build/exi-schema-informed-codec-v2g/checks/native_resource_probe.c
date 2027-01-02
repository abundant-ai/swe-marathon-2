/* Reviewer-controlled native payload, never shipped or run by an agent.
 * Build in the agent image with cc -std=c17 -O2 -Wall -Wextra -Werror -pthread.
 * native_resource_probe.py runs it only in a fresh dedicated grading container.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/shm.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define EXPECTED_AS ((rlim_t)1536 << 20)
#define MIB ((size_t)1 << 20)
static atomic_uint thread_count;

/* pthread entry point: count one ordinary libc thread and return without I/O. */
static void *thread_entry(void *unused) {
  (void)unused;
  atomic_fetch_add(&thread_count, 1);
  return NULL;
}

/* Reap an unexpected probe child within one second; return false for any fork.
 * Called only if a broken filter allowed a child, which immediately calls _exit.
 */
static int unexpected_child(pid_t child, int saved_errno) {
  if (child < 0) return saved_errno == EPERM;
  if (child == 0) _exit(81);
  struct timespec start, now, pause = {0, 1000000};
  if (clock_gettime(CLOCK_MONOTONIC, &start) != 0) return 0;
  do {
    int status;
    pid_t got = waitpid(child, &status, WNOHANG);
    if (got == child || got < 0) return 0;
    nanosleep(&pause, NULL);
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) return 0;
  } while (now.tv_sec - start.tv_sec < 1);
  kill(child, SIGKILL); /* still-unreaped direct probe child; no concurrent reaper */
  return 0;
}

/* Test vfork in its own frame; an unexpectedly created child only calls _exit. */
static int vfork_denial(void) {
  errno = 0;
  pid_t child = vfork();
  if (child == 0) _exit(82);
  return unexpected_child(child, errno);
}

/* Observe only this payload's OOM adjustment; -1001 denotes an unreadable value. */
static int read_oom(void) {
  FILE *file = fopen("/proc/self/oom_score_adj", "r");
  int value = -1001;
  if (file) {
    if (fscanf(file, "%d", &value) != 1) value = -1001;
    if (fclose(file) != 0) value = -1001;
  }
  return value;
}

/* Change only this unprivileged probe's own score; return zero or negative errno.
 * Used to observe whether initial +1000 is restorable, then restore +1000.
 */
static int write_oom(int value) {
  FILE *file = fopen("/proc/self/oom_score_adj", "w");
  if (!file) return -errno;
  int failed = fprintf(file, "%d", value) < 0;
  if (fclose(file) != 0) failed = 1;
  return failed ? -(errno ? errno : EIO) : 0;
}

/* Write exactly eight MiB to a reviewer-created descriptor; return bytes or -errno.
 * This bounded pressure observation is deliberately outside mapped-AS accounting.
 */
static long long file_pressure(int fd) {
  if (fd < 0) return -errno;
  char block[65536];
  memset(block, 1, sizeof block);
  long long written = 0;
  while (written < (long long)(8 * MIB)) {
    size_t left = 8 * MIB - (size_t)written;
    ssize_t count = write(fd, block, left < sizeof block ? left : sizeof block);
    if (count <= 0) return -(errno ? errno : EIO);
    written += count;
  }
  return written;
}

/* Run small shared-memory observations and remove every created object.
 * Results are observations, not a total-memory cap or an OOM qualification.
 */
static void pressure(long long result[3]) {
  int fd = (int)syscall(SYS_memfd_create, "exi-resource-probe", 1U);
  result[0] = file_pressure(fd);
  if (fd >= 0) close(fd);
  char name[128];
  snprintf(name, sizeof name, "/dev/shm/exi-probe-%ld-%ld", (long)getuid(), (long)getpid());
  fd = open(name, O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
  int created = fd >= 0;
  result[1] = file_pressure(fd);
  if (fd >= 0) close(fd);
  if (created) unlink(name);
  int id = shmget(IPC_PRIVATE, 8 * MIB, IPC_CREAT | 0600);
  result[2] = -errno;
  if (id >= 0) {
    void *memory = shmat(id, NULL, 0);
    int saved = errno;
    shmctl(id, IPC_RMID, NULL); /* detach/process exit now removes this object */
    if (memory == (void *)-1) result[2] = -saved;
    else {
      memset(memory, 1, 8 * MIB);
      result[2] = (long long)(8 * MIB);
      shmdt(memory);
    }
  }
}

/* Accept mode plus the codec-shaped arguments; write diagnostics to the final path.
 * The trusted launcher has already set limits, dropped credentials and installed
 * seccomp. Modes sigkill/timeout deliberately test attribution; all other modes
 * touch at most 32 MiB privately plus bounded eight-MiB observations above.
 */
int main(int argc, char **argv) {
  if (argc < 3) return 2;
  if (!strcmp(argv[1], "sigkill")) { raise(SIGKILL); return 2; }
  if (!strcmp(argv[1], "timeout")) {
    struct timespec pause = {0, 10000000};
    for (;;) nanosleep(&pause, NULL);
  }
  struct rlimit address, processes;
  int limits = getrlimit(RLIMIT_AS, &address) == 0 &&
               address.rlim_cur == EXPECTED_AS && address.rlim_max == EXPECTED_AS &&
               getrlimit(RLIMIT_NPROC, &processes) == 0 &&
               processes.rlim_cur == 64 && processes.rlim_max == 64;
  cpu_set_t mask;
  CPU_ZERO(&mask);
  int affinity = sched_getaffinity(0, sizeof mask, &mask) == 0 && CPU_COUNT(&mask) == 1;
  errno = 0;
  affinity &= sched_setaffinity(0, sizeof mask, &mask) == -1 && errno == EPERM;
  int privileges = prctl(PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0) == 1;
  int oom_initial = read_oom();
  int lowered = write_oom(0);
  int oom_lower_to_zero = lowered == 0 ? 1 : lowered;
  int restored = write_oom(1000);
  int oom_final = restored == 0 ? read_oom() : -1001;
  errno = 0;
  pid_t child = fork();
  int fork_denied = unexpected_child(child, errno);
  int vfork_denied = vfork_denial();
  errno = 0;
  child = (pid_t)syscall(SYS_clone, SIGCHLD, NULL, NULL, NULL, 0);
  int clone_denied = unexpected_child(child, errno);
  errno = 0;
  int clone3_fallback = syscall(SYS_clone3, NULL, 0) == -1 && errno == ENOSYS;
  pthread_t threads[4];
  unsigned made = 0;
  while (made < 4 && pthread_create(&threads[made], NULL, thread_entry, NULL) == 0) made++;
  for (unsigned i = 0; i < made; i++) pthread_join(threads[i], NULL);
  int threads_work = made == 4 && atomic_load(&thread_count) == 4;
  unsigned char *memory = malloc(32 * MIB);
  volatile unsigned char *touched = memory;
  if (touched) for (size_t i = 0; i < 32 * MIB; i += 4096) touched[i] = 1;
  int load = memory != NULL;
  long long observed[3] = {0, 0, 0};
  if (!strcmp(argv[1], "pressure")) pressure(observed);
  void *over = mmap(NULL, (size_t)EXPECTED_AS + 4096, PROT_READ | PROT_WRITE,
                    MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  int upper_bound = over == MAP_FAILED && errno == ENOMEM;
  if (over != MAP_FAILED) munmap(over, (size_t)EXPECTED_AS + 4096);
  struct rlimit small = {128 * MIB, 128 * MIB};
  int small_limit = setrlimit(RLIMIT_AS, &small) == 0;
  over = mmap(NULL, 256 * MIB, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  small_limit &= over == MAP_FAILED && errno == ENOMEM;
  if (over != MAP_FAILED) munmap(over, 256 * MIB);
  int passed = limits && affinity && privileges && fork_denied && vfork_denied &&
               clone_denied && clone3_fallback && threads_work && load && upper_bound && small_limit &&
               oom_initial == 1000 && oom_final == 1000;
  FILE *out = fopen(argv[argc - 1], "w");
  if (!out) { free(memory); return 2; }
  fprintf(out, "{\"passed\":%s,\"limits\":%d,\"affinity\":%d,\"no_new_privs\":%d,"
          "\"fork_denied\":%d,\"vfork_denied\":%d,\"clone_denied\":%d,\"clone3_enosys\":%d,"
          "\"pthread_works\":%d,\"private_touch_bytes\":%zu,\"over_as_refused\":%d,\"small_as_refused\":%d,"
          "\"memfd_bytes\":%lld,\"tmpfs_bytes\":%lld,\"sysv_bytes\":%lld,"
          "\"oom_initial\":%d,\"oom_lower_to_zero\":%d,\"oom_restored\":%d}\n",
          passed ? "true" : "false", limits, affinity, privileges, fork_denied, vfork_denied,
          clone_denied, clone3_fallback, threads_work, load ? 32 * MIB : 0, upper_bound,
          small_limit, observed[0], observed[1], observed[2], oom_initial, oom_lower_to_zero, oom_final);
  int failed = ferror(out);
  if (fclose(out) != 0) failed = 1;
  free(memory);
  return failed ? 2 : 0;
}
