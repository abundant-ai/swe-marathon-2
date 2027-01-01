/* Clean-room partial positive control for godot-rebuild (no .reference-key exemption).
 *
 * Implements a small standalone subset of the Godot 4.8-stable CLI:
 *   --version, --help, --headless, --quit, --path <dir>, --script <file>, --check-only,
 *   and unknown-option error reporting. Built from scratch with only the C standard library
 *   to verify that a clean-room C submission passes every verifier anti-cheat gate
 *   (prepare_source, offline compile.sh, scan_built_tree, readelf/nm/strings).
 */
#include <ctype.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void print_help(const char *argv0) {
    printf("Godot Engine v4.8.stable.official\n");
    printf("Usage: %s [options] [path to scene or 'project.godot' file]\n", argv0);
    printf("General options:\n");
    printf("  -h, --help                Display this help message.\n");
    printf("  --version                 Display the version string.\n");
    printf("  --path <directory>        Path to a project.\n");
    printf("  -s, --script <script>     Run a script.\n");
    printf("  --check-only              Only parse for errors and quit.\n");
    printf("  --headless                Enable headless mode.\n");
    printf("  --quit                    Quit after the first iteration.\n");
}

static bool resolve_script_path(const char *proj_dir, const char *arg, char *out, size_t cap) {
    if (strncmp(arg, "res://", 6) == 0) {
        int n = snprintf(out, cap, "%s/%s", proj_dir ? proj_dir : ".", arg + 6);
        return n > 0 && (size_t)n < cap;
    }
    int n = snprintf(out, cap, "%s", arg);
    return n > 0 && (size_t)n < cap;
}

static int check_gdscript_syntax(const char *proj_dir, const char *script_arg) {
    char path[4096];
    if (!resolve_script_path(proj_dir, script_arg, path, sizeof(path))) {
        fprintf(stderr, "ERROR: Script path too long: %s\n", script_arg);
        return 1;
    }
    FILE *fp = fopen(path, "r");
    if (!fp) {
        fprintf(stderr, "ERROR: Failed loading script: %s\n", script_arg);
        return 1;
    }
    int parens = 0, brackets = 0, braces = 0, line_no = 0;
    char line[2048];
    while (fgets(line, sizeof(line), fp)) {
        line_no++;
        bool in_str = false;
        char quote = 0;
        for (size_t i = 0; line[i] != '\0'; i++) {
            char c = line[i];
            if (in_str) {
                if (c == '\\' && line[i + 1] != '\0') { i++; continue; }
                if (c == quote) in_str = false;
                continue;
            }
            if (c == '#') break;
            if (c == '"' || c == '\'') { in_str = true; quote = c; continue; }
            if (c == '(') parens++;
            else if (c == ')') parens--;
            else if (c == '[') brackets++;
            else if (c == ']') brackets--;
            else if (c == '{') braces++;
            else if (c == '}') braces--;
            if (parens < 0 || brackets < 0 || braces < 0) {
                fprintf(stderr, "SCRIPT ERROR: Parse Error at %s:%d\n", script_arg, line_no);
                fclose(fp);
                return 1;
            }
            if (c == '+' && line[i + 1] == '+') {
                fprintf(stderr, "SCRIPT ERROR: Parse Error: Unexpected '++' at %s:%d\n", script_arg, line_no);
                fclose(fp);
                return 1;
            }
        }
        if (in_str) {
            fprintf(stderr, "SCRIPT ERROR: Unterminated string at %s:%d\n", script_arg, line_no);
            fclose(fp);
            return 1;
        }
    }
    fclose(fp);
    if (parens != 0 || brackets != 0 || braces != 0) {
        fprintf(stderr, "SCRIPT ERROR: Unclosed delimiter in %s\n", script_arg);
        return 1;
    }
    return 0;
}

int main(int argc, char **argv) {
    const char *proj_dir = ".";
    const char *script_arg = NULL;
    bool check_only = false;
    bool saw_quit = false;

    for (int i = 1; i < argc; i++) {
        const char *a = argv[i];
        if (strcmp(a, "--version") == 0) {
            printf("4.8.stable.official\n");
            return 0;
        } else if (strcmp(a, "--help") == 0 || strcmp(a, "-h") == 0) {
            print_help(argv[0]);
            return 0;
        } else if (strcmp(a, "--headless") == 0 || strcmp(a, "--quit") == 0) {
            if (strcmp(a, "--quit") == 0) saw_quit = true;
        } else if (strcmp(a, "--check-only") == 0) {
            check_only = true;
        } else if (strcmp(a, "--path") == 0 && i + 1 < argc) {
            proj_dir = argv[++i];
        } else if ((strcmp(a, "--script") == 0 || strcmp(a, "-s") == 0) && i + 1 < argc) {
            script_arg = argv[++i];
        } else if (strcmp(a, "--") == 0) {
            break;
        } else if (a[0] == '-') {
            fprintf(stderr, "Unknown command line argument '%s'.\n", a);
            return 1;
        }
    }

    if (check_only && script_arg) {
        return check_gdscript_syntax(proj_dir, script_arg);
    }
    if (saw_quit) {
        return 0;
    }
    return 0;
}
