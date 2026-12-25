#include <stdio.h>
#include <string.h>

static int print_version(int argc, char **argv) {
    const char *fmt = "plain";
    for (int i = 2; i < argc; i++) {
        if (strcmp(argv[i], "--format") == 0 && i + 1 < argc) {
            fmt = argv[++i];
        } else if (strcmp(argv[i], "-h") == 0 || strcmp(argv[i], "--help") == 0) {
            puts("Usage: kicad-cli version [--help] [--format VAR]");
            return 0;
        } else {
            fprintf(stderr, "Unknown argument: %s\n", argv[i]);
            return 1;
        }
    }
    if (strcmp(fmt, "plain") == 0) {
        puts("10.0.8");
        return 0;
    }
    if (strcmp(fmt, "full") == 0 || strcmp(fmt, "about") == 0) {
        puts("10.0.8");
        return 0;
    }
    fprintf(stderr, "Invalid format: %s\n", fmt);
    return 1;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "Usage: kicad-cli [--help] [--version] {fp,jobset,pcb,sch,sym,version}\n");
        return 1;
    }
    if (strcmp(argv[1], "-v") == 0 || strcmp(argv[1], "--version") == 0) {
        puts("10.0.8");
        return 0;
    }
    if (strcmp(argv[1], "-h") == 0 || strcmp(argv[1], "--help") == 0) {
        puts("Usage: kicad-cli [--help] [--version] {fp,jobset,pcb,sch,sym,version}");
        return 0;
    }
    if (strcmp(argv[1], "version") == 0) {
        return print_version(argc, argv);
    }
    fprintf(stderr, "Command not implemented in partial control: %s\n", argv[1]);
    return 2;
}
