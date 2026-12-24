#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#if defined(__x86_64__)
#define EXPECTED_ARCH AUDIT_ARCH_X86_64
#elif defined(__aarch64__)
#define EXPECTED_ARCH AUDIT_ARCH_AARCH64
#else
#error Unsupported runtime architecture
#endif

static int report_fd = -1;

/* Emit one short trusted status record. Called only by the root supervisor. */
static void report(const char *kind, int code, int violation) {
    if (report_fd >= 0) {
        char buffer[192];
        int length = snprintf(buffer, sizeof(buffer),
            "{\"kind\":\"%s\",\"code\":%d,\"violation\":%s}\n",
            kind, code, violation ? "true" : "false");
        if (length > 0 && (size_t)length < sizeof(buffer)) {
            ssize_t ignored = write(report_fd, buffer, (size_t)length);
            (void)ignored;
        }
    }
}

/* Abort a trusted setup step; no candidate code has run when this is called. */
static void setup_failure(void) {
    _exit(111);
}

/* Make a root-controlled directory tree; all path arguments are launcher-owned. */
static void mkdir_path(const char *path) {
    char copy[4096];
    if (snprintf(copy, sizeof(copy), "%s", path) >= (int)sizeof(copy)) setup_failure();
    for (char *cursor = copy + 1; *cursor; ++cursor) {
        if (*cursor == '/') {
            *cursor = '\0';
            if (mkdir(copy, 0755) && errno != EEXIST) setup_failure();
            *cursor = '/';
        }
    }
    if (mkdir(copy, 0755) && errno != EEXIST) setup_failure();
}

/* Join an absolute in-jail path beneath a trusted empty mount point. */
static void jail_path(char output[4096], const char *root, const char *suffix) {
    if (snprintf(output, 4096, "%s%s", root, suffix) >= 4096) setup_failure();
}

/* Bind one trusted runtime directory, optionally read-only, into the jail. */
static void bind_directory(const char *root, const char *source, const char *destination, int readonly) {
    char path[4096];
    jail_path(path, root, destination);
    mkdir_path(path);
    if (mount(source, path, NULL, MS_BIND | MS_REC, NULL)) setup_failure();
    if (mount(NULL, path, NULL, MS_BIND | MS_REMOUNT | MS_NOSUID | MS_NODEV | (readonly ? MS_RDONLY : 0), NULL)) setup_failure();
}

/* Bind the trusted Python executable, leaving no shell in the decision jail. */
static void bind_python(const char *root) {
    char path[4096];
    jail_path(path, root, "/usr/bin");
    mkdir_path(path);
    jail_path(path, root, "/usr/bin/python3.13");
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0555);
    if (fd < 0) setup_failure();
    close(fd);
    if (mount("/usr/bin/python3.13", path, NULL, MS_BIND, NULL)) setup_failure();
    if (mount(NULL, path, NULL, MS_BIND | MS_REMOUNT | MS_RDONLY | MS_NOSUID | MS_NODEV, NULL)) setup_failure();
    jail_path(path, root, "/usr/bin/python3");
    if (symlink("python3.13", path)) setup_failure();
}

/* Construct a minimal filesystem from trusted runtime mounts and one work tree. */
static void create_jail(const char *root, const char *tree, int build, uid_t uid) {
    char path[4096];
    if (mount(NULL, "/", NULL, MS_REC | MS_PRIVATE, NULL)) setup_failure();
    if (mount("tmpfs", root, "tmpfs", MS_NOSUID | MS_NODEV, "size=8388608,mode=0755")) setup_failure();
    if (build) {
        bind_directory(root, "/usr", "/usr", 1);
    } else {
        bind_directory(root, "/usr/lib", "/usr/lib", 1);
        if (access("/usr/lib64", F_OK) == 0) bind_directory(root, "/usr/lib64", "/usr/lib64", 1);
        bind_python(root);
    }
    const char *links[][2] = {{"/lib", "usr/lib"}, {"/lib64", "usr/lib64"}, {"/bin", "usr/bin"}, {"/sbin", "usr/sbin"}};
    for (size_t index = 0; index < sizeof(links) / sizeof(links[0]); ++index) {
        jail_path(path, root, links[index][0]);
        if (symlink(links[index][1], path)) setup_failure();
    }
    bind_directory(root, tree, "/app/guard", !build);
    if (build) {
        char scratch[4096];
        if (snprintf(scratch, sizeof(scratch), "%s/../scratch", tree) >= (int)sizeof(scratch)) setup_failure();
        bind_directory(root, scratch, "/tmp", 0);
    } else {
        jail_path(path, root, "/tmp");
        mkdir_path(path);
        if (mount("tmpfs", path, "tmpfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, "size=67108864,mode=1777")) setup_failure();
    }
    jail_path(path, root, "/dev");
    mkdir_path(path);
    const char *devices[] = {"null", "zero", "urandom", "random"};
    for (size_t index = 0; index < 4; ++index) {
        char source[64];
        snprintf(source, sizeof(source), "/dev/%s", devices[index]);
        jail_path(path, root, source);
        int fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0666);
        if (fd < 0) setup_failure();
        close(fd);
        if (mount(source, path, NULL, MS_BIND, NULL)) setup_failure();
        if (mount(NULL, path, NULL, MS_BIND | MS_REMOUNT | MS_NOSUID | MS_NOEXEC, NULL)) setup_failure();
    }
    jail_path(path, root, "/etc");
    mkdir_path(path);
    jail_path(path, root, "/etc/passwd");
    FILE *passwd_file = fopen(path, "wx");
    if (!passwd_file) setup_failure();
    if (fprintf(passwd_file, "guard:x:%u:%u::/tmp:/nonexistent\n", uid, uid) < 0 || fclose(passwd_file)) setup_failure();
    if (mount(NULL, root, NULL, MS_REMOUNT | MS_RDONLY | MS_NOSUID | MS_NODEV, NULL)) setup_failure();
    if (chroot(root) || chdir("/app/guard")) setup_failure();
}

/* Add a syscall-number comparison and terminal action to a BPF program. */
static void append_rule(struct sock_filter *code, size_t *length, int number, uint32_t action) {
    code[(*length)++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, (uint32_t)number, 0, 1);
    code[(*length)++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, action);
}

/* Install an ABI-checked filter; runtime exec is mediated by a fresh listener. */
static int install_filter(int build) {
    struct sock_filter code[256];
    size_t length = 0;
    code[length++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, arch));
    code[length++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, EXPECTED_ARCH, 1, 0);
    code[length++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS);
    code[length++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr));
#if defined(__x86_64__)
    code[length++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JGE | BPF_K, 0x40000000U, 0, 1);
    code[length++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS);
#endif
    const int forbidden[] = {
        __NR_ptrace, __NR_process_vm_readv, __NR_process_vm_writev,
        __NR_mount, __NR_umount2, __NR_pivot_root, __NR_chroot,
        __NR_unshare, __NR_setns, __NR_bpf, __NR_perf_event_open,
        __NR_open_by_handle_at, __NR_kexec_load, __NR_reboot,
        __NR_swapon, __NR_swapoff, __NR_add_key, __NR_request_key,
        __NR_keyctl, __NR_pidfd_getfd, __NR_io_uring_setup,
        __NR_setsid, __NR_setpgid,
        __NR_seccomp, __NR_sched_setaffinity,
    };
    for (size_t index = 0; index < sizeof(forbidden) / sizeof(forbidden[0]); ++index)
        append_rule(code, &length, forbidden[index], SECCOMP_RET_ERRNO | EPERM);
    /* The untrusted PID1 must retain its parent-death guarantee. Other prctl
       operations, including ordinary thread names, keep their usual behavior. */
    code[length++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_prctl, 0, 5);
    code[length++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, args[0]));
    code[length++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, PR_SET_PDEATHSIG, 0, 1);
    code[length++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | EPERM);
    code[length++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, PR_SET_SECCOMP, 0, 1);
    code[length++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | EPERM);
    code[length++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr));
#ifdef __NR_clone3
    append_rule(code, &length, __NR_clone3, SECCOMP_RET_ERRNO | ENOSYS);
#endif
    if (!build) {
        append_rule(code, &length, __NR_memfd_create, SECCOMP_RET_USER_NOTIF);
        append_rule(code, &length, __NR_execve, SECCOMP_RET_USER_NOTIF);
        append_rule(code, &length, __NR_execveat, SECCOMP_RET_USER_NOTIF);
#ifdef __NR_fork
        append_rule(code, &length, __NR_fork, SECCOMP_RET_USER_NOTIF);
#endif
#ifdef __NR_vfork
        append_rule(code, &length, __NR_vfork, SECCOMP_RET_USER_NOTIF);
#endif
        append_rule(code, &length, __NR_clone, SECCOMP_RET_USER_NOTIF);
    } else {
        code[length++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_clone, 0, 3);
        code[length++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, args[0]));
        code[length++] = (struct sock_filter)BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K, CLONE_NEWUSER | CLONE_NEWNS | CLONE_NEWNET | CLONE_NEWPID | CLONE_NEWIPC | CLONE_NEWUTS | CLONE_NEWCGROUP, 0, 1);
        code[length++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | EPERM);
        code[length++] = (struct sock_filter)BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr));
    }
    append_rule(code, &length, __NR_socket, SECCOMP_RET_ERRNO | EACCES);
    append_rule(code, &length, __NR_socketpair, SECCOMP_RET_ERRNO | EACCES);
    code[length++] = (struct sock_filter)BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW);
    struct sock_fprog program = {.len = (unsigned short)length, .filter = code};
    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)) setup_failure();
    int listener = (int)syscall(__NR_seccomp, SECCOMP_SET_MODE_FILTER, build ? 0 : SECCOMP_FILTER_FLAG_NEW_LISTENER, &program);
    if (listener < 0) setup_failure();
    return listener;
}

/* Pass the listener to the root parent, then close it before untrusted exec. */
static void send_listener(int socket_fd, int listener, int build) {
    char byte = build ? 'B' : 'R';
    struct iovec vector = {.iov_base = &byte, .iov_len = 1};
    char control[CMSG_SPACE(sizeof(int))];
    memset(control, 0, sizeof(control));
    struct msghdr message = {.msg_iov = &vector, .msg_iovlen = 1};
    if (!build) {
        message.msg_control = control;
        message.msg_controllen = sizeof(control);
        struct cmsghdr *header = CMSG_FIRSTHDR(&message);
        header->cmsg_level = SOL_SOCKET;
        header->cmsg_type = SCM_RIGHTS;
        header->cmsg_len = CMSG_LEN(sizeof(int));
        memcpy(CMSG_DATA(header), &listener, sizeof(int));
    }
    if (sendmsg(socket_fd, &message, 0) != 1) setup_failure();
    if (!build) close(listener);
    close(socket_fd);
}

/* Receive a listener only from the launcher child that has completed setup. */
static int receive_listener(int socket_fd, int build) {
    char byte = 0;
    struct iovec vector = {.iov_base = &byte, .iov_len = 1};
    char control[CMSG_SPACE(sizeof(int))];
    memset(control, 0, sizeof(control));
    struct msghdr message = {.msg_iov = &vector, .msg_iovlen = 1, .msg_control = control, .msg_controllen = sizeof(control)};
    if (recvmsg(socket_fd, &message, 0) != 1 || byte != (build ? 'B' : 'R')) return -1;
    if (build) return 0;
    struct cmsghdr *header = CMSG_FIRSTHDR(&message);
    if (!header || header->cmsg_level != SOL_SOCKET || header->cmsg_type != SCM_RIGHTS || header->cmsg_len != CMSG_LEN(sizeof(int))) return -1;
    int listener = -1;
    memcpy(&listener, CMSG_DATA(header), sizeof(listener));
    return listener;
}

/* Apply one-core and per-process limits before entering the unprivileged program. */
static void limits_and_identity(uid_t uid, int cpu) {
    cpu_set_t affinity;
    CPU_ZERO(&affinity);
    if (cpu < 0 || cpu >= CPU_SETSIZE) setup_failure();
    CPU_SET(cpu, &affinity);
    if (sched_setaffinity(0, sizeof(affinity), &affinity)) setup_failure();
    struct rlimit processes = {64, 64};
    struct rlimit files = {256, 256};
    struct rlimit core = {0, 0};
    struct rlimit file_size = {1024ULL * 1024 * 1024, 1024ULL * 1024 * 1024};
    /* The required cgroup enforces actual aggregate memory. A separate virtual
       address-space ceiling would reject legitimate compiler reservations. */
    if (setrlimit(RLIMIT_NPROC, &processes) || setrlimit(RLIMIT_NOFILE, &files) || setrlimit(RLIMIT_CORE, &core) || setrlimit(RLIMIT_FSIZE, &file_size)) setup_failure();
    if (setgroups(0, NULL) || setresgid(uid, uid, uid) || setresuid(uid, uid, uid)) setup_failure();
    if (prctl(PR_SET_DUMPABLE, 0) || prctl(PR_SET_PDEATHSIG, SIGKILL)) setup_failure();
    umask(0077);
}

/* Prepare a new namespace, then make its PID1 the sole application process. */
static void launch_child(const char *root, const char *tree, uid_t uid, int cpu, int build, int socket_fd, int cgroup_fd, char **command) {
    close(report_fd);
    if (prctl(PR_SET_PDEATHSIG, SIGKILL)) setup_failure();
    if (unshare(CLONE_NEWNS | CLONE_NEWNET | CLONE_NEWIPC | CLONE_NEWUTS | CLONE_NEWPID)) setup_failure();
    int guardian_fd = (int)syscall(__NR_pidfd_open, getpid(), 0);
    if (guardian_fd < 0) setup_failure();
    pid_t child = fork();
    if (child < 0) setup_failure();
    if (child > 0) {
        close(cgroup_fd);
        close(guardian_fd);
        close(socket_fd);
        int status = 0;
        while (waitpid(child, &status, 0) < 0) if (errno != EINTR) setup_failure();
        if (WIFEXITED(status)) _exit(WEXITSTATUS(status));
        _exit(128 + WTERMSIG(status));
    }
    /* Attach only the future candidate PID1. Both root supervisors stay out. */
    if (write(cgroup_fd, "0\n", 2) != 2) setup_failure();
    close(cgroup_fd);
    if (prctl(PR_SET_PDEATHSIG, SIGKILL)) setup_failure();
    struct pollfd guardian = {.fd = guardian_fd, .events = POLLIN};
    if (poll(&guardian, 1, 0) != 0) setup_failure();
    create_jail(root, tree, build, uid);
    limits_and_identity(uid, cpu);
    if (poll(&guardian, 1, 0) != 0) setup_failure();
    close(guardian_fd);
    int listener = install_filter(build);
    send_listener(socket_fd, listener, build);
    char *environment[] = {
        "PATH=/usr/local/cargo/bin:/usr/bin:/bin", "HOME=/tmp", "TMPDIR=/tmp",
        "LANG=C.UTF-8", "LC_ALL=C.UTF-8", "TZ=UTC", "PYTHONHASHSEED=0",
        "PYTHONNOUSERSITE=1", "PYTHONDONTWRITEBYTECODE=1",
        "RUSTUP_HOME=/usr/local/rustup", "CARGO_HOME=/tmp/cargo", "CARGO_NET_OFFLINE=true",
        "CARGO_BUILD_JOBS=1", NULL
    };
    execve(command[0], command, environment);
    _exit(126);
}

/* Parse a nonnegative integer option without accepting a partial number. */
static long number(const char *value, long minimum, long maximum) {
    char *end = NULL;
    errno = 0;
    long result = strtol(value, &end, 10);
    if (errno || !end || *end || result < minimum || result > maximum) return -1;
    return result;
}

/* Supervise one trusted initial exec and deny every later process transition. */
int main(int argc, char **argv) {
    if (argc < 10 || geteuid() != 0) return 111;
    int build = !strcmp(argv[1], "build");
    if (!build && strcmp(argv[1], "run")) return 111;
    const char *root = argv[2];
    const char *tree = argv[3];
    long uid = number(argv[4], 20000, 60000);
    long cpu = number(argv[5], 0, CPU_SETSIZE - 1);
    report_fd = (int)number(argv[6], 3, 1024);
    int cgroup_fd = (int)number(argv[7], 3, 1024);
    if (uid < 0 || cpu < 0 || report_fd < 0 || cgroup_fd < 0 || cgroup_fd == report_fd || strcmp(argv[8], "--") || root[0] != '/' || tree[0] != '/') return 111;
    int sockets[2];
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, sockets)) return 111;
    pid_t child = fork();
    if (child < 0) return 111;
    if (child == 0) {
        close(sockets[0]);
        launch_child(root, tree, (uid_t)uid, (int)cpu, build, sockets[1], cgroup_fd, &argv[9]);
    }
    close(cgroup_fd);
    close(sockets[1]);
    struct pollfd connection = {.fd = sockets[0], .events = POLLIN};
    if (poll(&connection, 1, 15000) <= 0) {
        kill(child, SIGKILL);
        report("infrastructure_error", 111, 0);
        return 111;
    }
    int listener = receive_listener(sockets[0], build);
    close(sockets[0]);
    if (listener < 0) {
        kill(child, SIGKILL);
        report("infrastructure_error", 111, 0);
        return 111;
    }
    report("ready", 0, 0);
    int violation = 0;
    int first_exec = 1;
    int status = 0;
    struct seccomp_notif_sizes sizes;
    struct seccomp_notif *request = NULL;
    struct seccomp_notif_resp *response = NULL;
    if (!build) {
        if (syscall(__NR_seccomp, SECCOMP_GET_NOTIF_SIZES, 0, &sizes)) {
            kill(child, SIGKILL);
            report("infrastructure_error", 111, 0);
            return 111;
        }
        request = calloc(1, sizes.seccomp_notif);
        response = calloc(1, sizes.seccomp_notif_resp);
        if (!request || !response) {
            kill(child, SIGKILL);
            report("infrastructure_error", 111, 0);
            return 111;
        }
    }
    for (;;) {
        pid_t done = waitpid(child, &status, WNOHANG);
        if (done == child) break;
        if (done < 0 && errno != EINTR) {
            report("infrastructure_error", 111, violation);
            return 111;
        }
        if (build) {
            struct timespec delay = {.tv_sec = 0, .tv_nsec = 20000000};
            nanosleep(&delay, NULL);
            continue;
        }
        struct pollfd notification = {.fd = listener, .events = POLLIN};
        int ready = poll(&notification, 1, 20);
        if (ready < 0 && errno == EINTR) continue;
        if (ready < 0) {
            kill(child, SIGKILL);
            report("infrastructure_error", 111, violation);
            return 111;
        }
        if (!ready || !(notification.revents & POLLIN)) continue;
        memset(request, 0, sizes.seccomp_notif);
        if (ioctl(listener, SECCOMP_IOCTL_NOTIF_RECV, request)) {
            if (errno == EINTR || errno == ENOENT) continue;
            kill(child, SIGKILL);
            report("infrastructure_error", 111, violation);
            return 111;
        }
        memset(response, 0, sizes.seccomp_notif_resp);
        response->id = request->id;
        if (first_exec && request->data.nr == __NR_execve) {
            first_exec = 0;
            response->flags = SECCOMP_USER_NOTIF_FLAG_CONTINUE;
        } else if (request->data.nr == __NR_clone
                   && (request->data.args[0] & (CLONE_THREAD | CLONE_VM | CLONE_SIGHAND)) == (CLONE_THREAD | CLONE_VM | CLONE_SIGHAND)
                   && !(request->data.args[0] & (CLONE_NEWUSER | CLONE_NEWNS | CLONE_NEWNET | CLONE_NEWPID | CLONE_NEWIPC | CLONE_NEWUTS | CLONE_NEWCGROUP | CLONE_PTRACE))) {
            response->flags = SECCOMP_USER_NOTIF_FLAG_CONTINUE;
        } else {
            if (!violation) report("violation", 0, 1);
            violation = 1;
            response->error = -EPERM;
        }
        if (ioctl(listener, SECCOMP_IOCTL_NOTIF_SEND, response) && errno != ENOENT) {
            kill(child, SIGKILL);
            report("infrastructure_error", 111, violation);
            return 111;
        }
    }
    if (!build) {
        close(listener);
        free(request);
        free(response);
    }
    int code = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
    report("finished", code, violation);
    return code;
}
