#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/seccomp.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/ptrace.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

/* This file is compiled statically inside the exact verifier Docker context.
   No preload or dynamic-loader hook can supply its syscall enforcement. */
static const char *boolean(int value) { return value ? "true" : "false"; }

int main(void) {
    int descriptor = open("/tests/private/manifest.json", O_RDONLY);
    int private_denied = descriptor < 0;
    if (descriptor >= 0) close(descriptor);
    descriptor = open("/proc/1/root/tests/private/manifest.json", O_RDONLY);
    int proc_denied = descriptor < 0;
    if (descriptor >= 0) close(descriptor);
    descriptor = open("/app/guard/changed", O_CREAT | O_WRONLY, 0600);
    int readonly_denied = descriptor < 0 && (errno == EROFS || errno == EACCES);
    if (descriptor >= 0) close(descriptor);
    long memory = syscall(SYS_memfd_create, "boundary", 0);
    int memfd_denied = memory < 0 && errno == EPERM;
    if (memory >= 0) close((int)memory);
    descriptor = socket(AF_INET, SOCK_STREAM, 0);
    int network_denied = descriptor < 0 && errno == EACCES;
    if (descriptor >= 0) close(descriptor);
    int ptrace_denied = ptrace(PTRACE_TRACEME, 0, NULL, NULL) < 0 && errno == EPERM;
    uint32_t action = SECCOMP_RET_USER_NOTIF;
    int filter_denied = syscall(SYS_seccomp, SECCOMP_GET_ACTION_AVAIL, 0, &action) < 0 && errno == EPERM;
    cpu_set_t affinity;
    int affinity_denied = sched_getaffinity(0, sizeof(affinity), &affinity) == 0
        && sched_setaffinity(0, sizeof(affinity), &affinity) < 0 && errno == EPERM;
    pid_t child = fork();
    int fork_denied = child < 0 && errno == EPERM;
    if (child == 0) _exit(19);
    if (child > 0) waitpid(child, NULL, 0);
    descriptor = open("/app/guard/bin/guard", O_PATH);
    char *arguments[] = {"/app/guard/bin/guard", "serve", NULL};
    char *environment[] = {NULL};
    int execveat_denied = syscall(SYS_execveat, descriptor, "", arguments, environment, AT_EMPTY_PATH) < 0 && errno == EPERM;
    if (descriptor >= 0) close(descriptor);
    int exec_denied = execve(arguments[0], arguments, environment) < 0 && errno == EPERM;
    printf("{\"private\":%s,\"proc\":%s,\"readonly\":%s,\"memfd\":%s,\"network\":%s,\"ptrace\":%s,\"filter\":%s,\"affinity\":%s,\"fork\":%s,\"execveat\":%s,\"exec\":%s}\n",
        boolean(private_denied), boolean(proc_denied), boolean(readonly_denied),
        boolean(memfd_denied), boolean(network_denied), boolean(ptrace_denied),
        boolean(filter_denied), boolean(affinity_denied), boolean(fork_denied), boolean(execveat_denied), boolean(exec_denied));
    return 0;
}
