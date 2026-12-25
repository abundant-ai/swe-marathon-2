"""Add a `check-only` step to Roc 0.1.0's build.zig.

usage: python3 -I check-only.py ROC_SOURCE/build.zig

The step builds `roc` from the release's own CLI source (src/cli/main.zig), the way the CLI is
already built for its unit tests: `config.llvm` and `config.binaryen` false, and the link inputs
that `roc build` and `roc run` embed (shim archives, builtins objects, platform runtimes) empty.
Everything `roc check` runs (parsing, canonicalisation, type checking, the post-check pass, the
reports and their rendering) is the release's code, compiled as it is; only the commands that
link a program are left without their inputs. No LLVM, LLD or Binaryen library is needed, so the
build uses nothing prebuilt but the Zig toolchain.

Two edits, each at an anchor that must occur exactly once: a call after the release `roc`
executable is set up, and the function itself before `addMainExe`.
"""

import sys

CALL_ANCHOR = (
    "    roc_modules.addAll(roc_exe);\n    const roc_install_step = install_and_run("
)
CALL = (
    "    roc_modules.addAll(roc_exe);\n"
    "    addCheckOnlyExe(b, roc_modules, target, optimize, strip, omit_frame_pointer, "
    "flag_enable_tracy, zstd, compiled_builtins_module, write_compiled_builtins, "
    "llvm_codegen_module, compiler_version_module, roc_embeds_builtin_unit);\n"
    "    const roc_install_step = install_and_run("
)

FN_ANCHOR = "fn addMainExe(\n"
FN = r"""/// `roc` for `roc check` only: the release CLI's own source (src/cli/main.zig)
/// built without LLVM, Binaryen or the embedded link inputs that `roc build`
/// and `roc run` need, as the CLI is built for its tests (`config.llvm` false,
/// empty embedded files). `zig build check-only` installs it as bin/roc.
fn addCheckOnlyExe(
    b: *std.Build,
    roc_modules: modules.RocModules,
    target: ResolvedTarget,
    optimize: OptimizeMode,
    strip: bool,
    omit_frame_pointer: ?bool,
    tracy: ?[]const u8,
    zstd: *Dependency,
    compiled_builtins_module: *std.Build.Module,
    write_compiled_builtins: *Step.WriteFile,
    llvm_codegen_module: *std.Build.Module,
    compiler_version_module: *std.Build.Module,
    embed_builtin_unit: bool,
) void {
    const exe = b.addExecutable(.{
        .name = "roc",
        .root_module = b.createModule(.{
            .root_source_file = b.path("src/cli/main.zig"),
            .target = target,
            .optimize = optimize,
            .strip = strip,
            .omit_frame_pointer = omit_frame_pointer,
            .link_libc = true,
        }),
    });
    exe.stack_size = stack_budget.roc_stack_size;
    exe.each_lib_rpath = false;
    configureBackend(exe, target);
    exe.root_module.addImport("llvm_codegen", llvm_codegen_module);
    modules.linkWatchPlatformLibs(exe, target);

    const files = b.addWriteFiles();
    const assets = files.add("embedded_assets.zig",
        \\pub fn file(comptime path: []const u8) []const u8 {
        \\    _ = path;
        \\    return "";
        \\}
        \\
    );
    exe.root_module.addAnonymousImport("embedded_assets", .{ .root_source_file = assets });
    // Every embedded link input is empty, so each digest is that of no bytes.
    const sha256_empty = "0xe3, 0xb0, 0xc4, 0x42, 0x98, 0xfc, 0x1c, 0x14, 0x9a, 0xfb, 0xf4, 0xc8, 0x99, 0x6f, 0xb9, 0x24, 0x27, 0xae, 0x41, 0xe4, 0x64, 0x9b, 0x93, 0x4c, 0xa4, 0x95, 0x99, 0x1b, 0x78, 0x52, 0xb8, 0x55";
    const blake3_empty = "0xaf, 0x13, 0x49, 0xb9, 0xf5, 0xf9, 0xa1, 0xa6, 0xa0, 0x40, 0x4d, 0xea, 0x36, 0xdc, 0xc9, 0x49, 0x9b, 0xcb, 0x25, 0xc9, 0xad, 0xc1, 0x12, 0xb7, 0xcc, 0x9a, 0x93, 0xca, 0xe4, 0x1f, 0x32, 0x62";
    const prefixes = [_][]const u8{ "builtins_extern_", "builtins_extern_stack_checked_", "boxy_runtime_", "boxy_runtime_stack_checked_", "default_runtime_", "default_compiler_rt_", "default_platform_" };
    var names: std.ArrayList([]const u8) = .empty;
    names.appendSlice(b.allocator, &.{ "interpreter_shim", "machine_code_shim", "builtins_extern_native", "boxy_runtime_native", "darwin_libsystem_tbd" }) catch @panic("OOM");
    for (prefixes) |prefix| {
        for (std.enums.values(roc_target.RocTarget)) |t| {
            names.append(b.allocator, b.fmt("{s}{s}", .{ prefix, @tagName(t) })) catch @panic("OOM");
        }
    }
    var digests: std.ArrayList(u8) = .empty;
    for (names.items) |name| {
        digests.appendSlice(b.allocator, b.fmt("pub const {s} = [32]u8{{ {s} }};\npub const {s}_blake3 = [32]u8{{ {s} }};\n", .{ name, sha256_empty, name, blake3_empty })) catch @panic("OOM");
    }
    exe.root_module.addAnonymousImport("embedded_digests", .{ .root_source_file = files.add("embedded_digests.zig", digests.items) });

    const config = b.addOptions();
    config.addOption(bool, "llvm", false);
    config.addOption(bool, "binaryen", false);
    exe.root_module.addOptions("config", config);
    exe.root_module.addAnonymousImport("legal_details", .{ .root_source_file = b.path("legal_details") });
    exe.root_module.addImport("compiler_version", compiler_version_module);
    exe.root_module.addImport("compiled_builtins", compiled_builtins_module);
    exe.step.dependOn(&write_compiled_builtins.step);
    roc_modules.addAll(exe);
    add_tracy(b, roc_modules.build_options, exe, target, true, tracy);
    exe.root_module.linkLibrary(zstd.artifact("zstd"));
    _ = linkEmbeddedBuiltinUnits(b, roc_modules, write_compiled_builtins, exe, tracy, embed_builtin_unit);

    // The LLVM entry points that `roc glue` and LLVM-compiled evaluation call
    // are still referenced from code `roc check` never reaches. Each is
    // defined here to stop the program with a message instead.
    const llvm_symbols = [_][]const u8{
        "LLVMAliasGetAliasee",                 "LLVMContextCreate",                "LLVMContextDispose",
        "LLVMCreateMemoryBufferWithMemoryRange", "LLVMDeleteGlobal",               "LLVMDisposeMemoryBuffer",
        "LLVMDisposeMessage",                  "LLVMDisposeModule",                "LLVMDisposeTargetMachine",
        "LLVMGetDataLayoutStr",                "LLVMGetDefaultTargetTriple",       "LLVMGetFirstFunction",
        "LLVMGetFirstGlobal",                  "LLVMGetFirstGlobalAlias",          "LLVMGetLinkage",
        "LLVMGetNamedGlobal",                  "LLVMGetNextFunction",              "LLVMGetNextGlobal",
        "LLVMGetNextGlobalAlias",              "LLVMGetTarget",                    "LLVMGetTargetFromTriple",
        "LLVMGetValueName2",                   "LLVMIsDeclaration",                "LLVMLinkModules2",
        "LLVMParseBitcodeInContext2",          "LLVMRemoveStringAttributeAtIndex", "LLVMReplaceAllUsesWith",
        "LLVMSetDataLayout",                   "LLVMSetLinkage",                   "LLVMSetTarget",
        "LLVMSetVisibility",                   "LLVMVerifyModule",                 "ZigLLVMCreateTargetMachine",
        "ZigLLVMFreeEmittedObject",            "ZigLLVMInitializeAllTargets",      "ZigLLVMRunGlobalDCE",
        "ZigLLVMSetMemoryIntrinsicStoreLimit", "ZigLLVMTargetMachineEmitObjectToMemory",
    };
    var absent: std.ArrayList(u8) = .empty;
    absent.appendSlice(b.allocator, "const std = @import(\"std\");\n") catch @panic("OOM");
    for (llvm_symbols) |name| {
        absent.appendSlice(b.allocator, b.fmt("export fn {s}() callconv(.c) noreturn {{\n    std.debug.panic(\"this roc has no LLVM ({s})\", .{{}});\n}}\n", .{ name, name })) catch @panic("OOM");
    }
    const llvm_absent = b.addObject(.{
        .name = "llvm_absent",
        .root_module = b.createModule(.{
            .root_source_file = files.add("llvm_absent.zig", absent.items),
            .target = target,
            .optimize = optimize,
        }),
    });
    exe.root_module.addObject(llvm_absent);

    const step = b.step("check-only", "Build `roc` for `roc check` only (no LLVM, no embedded link inputs)");
    step.dependOn(&b.addInstallArtifact(exe, .{}).step);
}

"""


def replace_once(text, anchor, new):
    if text.count(anchor) != 1:
        sys.exit(f"build.zig: expected one occurrence of {anchor.splitlines()[0]!r}")
    return text.replace(anchor, new)


def main(path):
    with open(path, encoding="utf-8") as h:
        text = h.read()
    if "fn addCheckOnlyExe(" in text:
        sys.exit("build.zig already has the check-only step")
    text = replace_once(text, CALL_ANCHOR, CALL)
    text = replace_once(text, FN_ANCHOR, FN + FN_ANCHOR)
    with open(path, "w", encoding="utf-8") as h:
        h.write(text)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: check-only.py ROC_SOURCE/build.zig")
    sys.exit(main(sys.argv[1]))
