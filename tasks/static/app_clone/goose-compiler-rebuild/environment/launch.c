/* /usr/local/bin/goose: starts the installed compiler, /opt/goose/goose, which only the goose group may run. This
   program is set-group-id goose, so a user starts the compiler through it with that group; started any way that drops
   the set-group-id (under a tracer, with no_new_privs, in a user namespace), it cannot start the compiler. */
#include <stdio.h>
#include <unistd.h>

int main(int argc, char **argv) {
    (void)argc;
    argv[0] = "/opt/goose/goose";
    execv("/opt/goose/goose", argv);
    perror("goose");
    return 127;
}
