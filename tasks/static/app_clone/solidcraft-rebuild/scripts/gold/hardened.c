/* Early ELF constructor linked into agent-side gold SolidCraft binaries.
 * Runs before Rust std/main initialization:
 *   1. Strips dangerous dynamic-loader, Vulkan layer, and plugin-override env vars.
 *   2. Permanently drops any setgid (goldexec) effective/saved GID back to real GID.
 *   3. Marks the process non-dumpable (PR_SET_DUMPABLE=0) to block ptrace & /proc/<pid>/{maps,mem,exe}.
 */
#define _GNU_SOURCE
#include <stdlib.h>
#include <sys/prctl.h>
#include <unistd.h>

__attribute__((constructor(101))) static void solidcraft_gold_harden(void) {
    static const char *const kStripVars[] = {
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "LD_AUDIT",
        "LD_DEBUG",
        "LD_PROFILE",
        "VK_LAYER_PATH",
        "VK_ADD_LAYER_PATH",
        "VK_INSTANCE_LAYERS",
        "VK_LOADER_LAYERS_ENABLE",
        "EGL_DRIVER",
        "LIBGL_DRIVERS_PATH",
        "MESA_LOADER_DRIVER_OVERRIDE",
        "SOLIDCRAFT_KERNEL",
        "SOLIDCRAFT_KERNEL_PROFILE",
    };
    for (size_t i = 0; i < sizeof(kStripVars) / sizeof(kStripVars[0]); ++i) {
        unsetenv(kStripVars[i]);
    }
    gid_t rgid = getgid();
    if (setresgid(rgid, rgid, rgid) != 0) {
        _exit(126);
    }
    (void)prctl(PR_SET_DUMPABLE, 0, 0, 0, 0);
}
