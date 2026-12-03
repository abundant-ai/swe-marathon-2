/*
 * /app/bin/roc-ref: starts the licence meter for the licensed Roc 0.1.0 build.
 *
 * Installed set-group-ID to the group that may run the build. It clears the environment and
 * starts the meter (/usr/local/lib/rocref/meter.py) with the system Python in isolated mode,
 * passing its own arguments through unchanged.
 */
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char *envp[] = {"PATH=/usr/bin:/bin", "LANG=C.UTF-8", "LC_ALL=C.UTF-8", NULL};
    char **args = calloc((size_t)argc + 5, sizeof(char *));
    if (args == NULL) {
        return 70;
    }
    args[0] = "python3";
    args[1] = "-I";
    args[2] = "-B";
    args[3] = "/usr/local/lib/rocref/meter.py";
    for (int i = 1; i < argc; i++) {
        args[3 + i] = argv[i];
    }
    args[3 + argc] = NULL;
    execve("/usr/bin/python3", args, envp);
    perror("roc-ref");
    return 70;
}
