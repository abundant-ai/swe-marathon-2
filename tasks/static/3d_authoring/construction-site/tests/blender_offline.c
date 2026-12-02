#include <errno.h>
#include <seccomp.h>
#include <stdio.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <unistd.h>

/** Launch the system Blender with local sockets only. Blender inherits its CLI
 * arguments and the grader supplies a minimal environment and an unprivileged UID.
 * Return a setup error instead of loading an asset without the filter. */
int main(int argc, char **argv) {
    (void)argc;
    scmp_filter_ctx rules = seccomp_init(SCMP_ACT_ALLOW);
    if (!rules || prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0 ||
        seccomp_rule_add(rules, SCMP_ACT_ERRNO(EPERM), SCMP_SYS(socket), 1,
                         SCMP_A0(SCMP_CMP_NE, AF_UNIX)) != 0 ||
        seccomp_rule_add(rules, SCMP_ACT_ERRNO(EPERM), SCMP_SYS(socketpair), 1,
                         SCMP_A0(SCMP_CMP_NE, AF_UNIX)) != 0 ||
        seccomp_rule_add(rules, SCMP_ACT_ERRNO(EPERM), SCMP_SYS(io_uring_setup), 0) != 0 ||
        seccomp_load(rules) != 0) {
        fputs("Could not isolate Blender's network.\n", stderr);
        return 125;
    }
    seccomp_release(rules);
    argv[0] = "/usr/bin/blender";
    execv(argv[0], argv);
    perror("execv blender");
    return 126;
}
