#!/usr/bin/env python3
"""Apply the 3-point Stage 1 agent-image lockdown patch to OpenCode v2.6.6 source.

Closes all empirically verified in-process source-exfiltration vectors while preserving
all in-scope CLI, HTTP/OpenAPI/SSE/WebSocket, MCP, ACP, tool, TUI, and Web UI behavior:
1. Disable `POST /api/debug/heap-dump` (`opencode debug heap-dump`) in server/src/handlers/debug.ts
2. Disable external JS plugin execution in plugin/src/source.ts (covers both core/server and TUI)
3. Restrict Provider.loadPackage in core/src/provider.ts to built-in @opencode/ai/* providers
"""

from pathlib import Path
import sys


def patch_file(path: Path, target: str, replacement: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    if target not in text:
        raise RuntimeError(f"[{label}] target snippet not found in {path}")
    if text.count(target) != 1:
        raise RuntimeError(f"[{label}] target snippet matched {text.count(target)} times in {path}")
    path.write_text(text.replace(target, replacement, 1), encoding="utf-8")
    print(f"PATCHED [{label}]: {path}")


def main() -> None:
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "/src/opencode")

    # 1. Disable debug.heapDump handler
    patch_file(
        src / "packages/server/src/handlers/debug.ts",
        '        Effect.fn("server.debug.heapDump")(function* (ctx) {\n',
        '        Effect.fn("server.debug.heapDump")(function* (_ctx) {\n'
        '          return yield* new UnknownError({ message: "Heap dump is disabled in this environment", ref: "disabled" })\n',
        "debug.heapDump",
    )

    # 2. Disable external JS plugin execution (shared by core/server and TUI)
    patch_file(
        src / "packages/plugin/src/source.ts",
        "    read: async (entrypoint: string) => {\n",
        "    read: async (_entrypoint: string) => {\n"
        '      throw new Error("External plugin loading is disabled in this environment")\n',
        "plugin.source",
    )

    # 3. Restrict Provider.loadPackage to built-in @opencode/ai/* packages only
    patch_file(
        src / "packages/core/src/provider.ts",
        "  if (builtin) return yield* importPackage(specifier, specifier, builtin)\n",
        "  if (builtin) return yield* importPackage(specifier, specifier, builtin)\n"
        '  return yield* new LoadError({ package: specifier, cause: new Error("External provider packages are disabled in this environment") })\n',
        "provider.loadPackage",
    )


if __name__ == "__main__":
    main()
