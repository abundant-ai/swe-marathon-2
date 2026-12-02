/* Enter the read-only Python root before importing any submitted code. */
#define _GNU_SOURCE
#include <errno.h>
#include <grp.h>
#include <sched.h>
#include <seccomp.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <unistd.h>

static void check(int status, const char *operation) {
    /* Abort before the ready handshake if the kernel refused the boundary. */
    if (status < 0) { perror(operation); exit(111); }
}

int main(int argc, char **argv) {
    /* Arguments are the trusted worker root and its unprivileged numeric UID. */
    if (argc != 3) return 111;
    char *end;
    long uid = strtol(argv[2], &end, 10);
    if (*end || uid < 60000 || uid > 65000) return 111;
    check(chroot(argv[1]), "chroot");
    check(chdir("/"), "chdir");
    check(setgroups(0, NULL), "setgroups");
    check(setgid(uid), "setgid");
    check(setuid(uid), "setuid");
    check(prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0), "no_new_privs");
    /* No resource cap is set here. Memory is limited as one total over every
       worker in progress, by the verifier (sessions/memory_pool.py). */
    scmp_filter_ctx filter = seccomp_init(SCMP_ACT_ALLOW);
    if (!filter) return 111;
    /* Child processes, the process group, namespaces and socket families are
       governed by the shared process rules, which the worker installs before
       it imports any store code (process_rules.py). Only the blocks that are
       this task's own remain here. */
    const char *blocked[] = {"io_uring_setup","ptrace","process_vm_readv",
        "process_vm_writev","bpf","mount",
        "open_by_handle_at","name_to_handle_at","keyctl","userfaultfd","pidfd_getfd"};
    for (size_t i=0; i<sizeof(blocked)/sizeof(blocked[0]); i++) {
        int nr=seccomp_syscall_resolve_name(blocked[i]);
        if (nr>=0) check(seccomp_rule_add(filter,SCMP_ACT_ERRNO(EPERM),nr,0),"seccomp rule");
    }
    /* A socket pair is local to the process and its children. Only the Unix
       kind is available, matching the socket rule. */
    check(seccomp_rule_add(filter,SCMP_ACT_ERRNO(EPERM),SCMP_SYS(socketpair),1,
          SCMP_A0(SCMP_CMP_NE,AF_UNIX)),"socketpair");
    check(seccomp_load(filter),"seccomp");
    seccomp_release(filter);
    execl("/opt/venv/bin/python","/opt/venv/bin/python","-I","-B","/opt/worker_main.py",NULL);
    perror("exec python"); return 111;
}
