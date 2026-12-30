#!/usr/bin/env python3
"""Apply the gold hardening hooks to a Blender 4.3.2 source tree.

Copies hardened.cc into source/creator/ and inserts minimal, explicit hook calls into:
  - source/creator/CMakeLists.txt
  - source/creator/creator.cc
  - source/creator/creator_args.cc
  - source/blender/python/intern/bpy_interface.cc

Every hook is inactive unless the binary starts set-group-id (getegid() != getgid()).
"""
import shutil
import sys
from pathlib import Path


def replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"{path}: expected 1 match for hook anchor, found {count}:\n{old}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit(f"usage: {sys.argv[0]} <blender-src-dir> <hardened.cc>")
    src = Path(sys.argv[1])
    hardened_cc = Path(sys.argv[2])

    shutil.copy2(hardened_cc, src / "source/creator/hardened.cc")

    # 1. source/creator/CMakeLists.txt: compile hardened.cc and expose Python headers
    replace_once(
        src / "source/creator/CMakeLists.txt",
        "if(WITH_PYTHON)\n  list(APPEND INC ../blender/python)\n  add_definitions(-DWITH_PYTHON)\n",
        "if(WITH_PYTHON)\n  list(APPEND INC ../blender/python ${PYTHON_INCLUDE_DIRS} ${PYTHON_INCLUDE_DIR})\n  add_definitions(-DWITH_PYTHON)\n",
    )
    replace_once(
        src / "source/creator/CMakeLists.txt",
        "set(SRC\n  creator.cc\n  creator_args.cc\n  creator_signals.cc\n",
        "set(SRC\n  creator.cc\n  creator_args.cc\n  creator_signals.cc\n  hardened.cc\n",
    )

    # 1b. source/creator/symbols_unix.map: export interposed dlopen() for libpython/shared libs
    replace_once(
        src / "source/creator/symbols_unix.map",
        "global:\n  /* Essential symbols for the program to start and exit. */\n",
        "global:\n  /* Gold hardening: interpose dlopen across shared libraries. */\n  dlopen;\n  /* Essential symbols for the program to start and exit. */\n",
    )

    # 2. source/creator/creator.cc: declare hooks, call early init and post-WM_init lockdown
    replace_once(
        src / "source/creator/creator.cc",
        "#include <cstdlib>\n#include <cstring>\n",
        "#include <cstdlib>\n#include <cstring>\n\n"
        'extern "C" {\n'
        "void gold_hardened_early_init(void);\n"
        "void gold_hardened_post_wm_init(void);\n"
        "}\n",
    )
    replace_once(
        src / "source/creator/creator.cc",
        "  /* Ensure we free data on early-exit. */\n",
        "  gold_hardened_early_init();\n\n  /* Ensure we free data on early-exit. */\n",
    )
    replace_once(
        src / "source/creator/creator.cc",
        "/* OK we are ready for it. */\n#ifndef WITH_PYTHON_MODULE\n"
        "  /* Handles #ARG_PASS_FINAL. */\n"
        "  BLI_args_parse(ba, ARG_PASS_FINAL, main_args_handle_load_file, C);\n"
        "#endif\n",
        "/* OK we are ready for it. */\n"
        "  gold_hardened_post_wm_init();\n"
        "#ifndef WITH_PYTHON_MODULE\n"
        "  /* Handles #ARG_PASS_FINAL. */\n"
        "  BLI_args_parse(ba, ARG_PASS_FINAL, main_args_handle_load_file, C);\n"
        "#endif\n",
    )

    # 3. source/creator/creator_args.cc: block --env-system-* overrides when hardened
    replace_once(
        src / "source/creator/creator_args.cc",
        "static int arg_handle_env_system_set(int argc, const char **argv, void * /*data*/)\n{\n",
        'extern "C" int gold_hardened_is_active(void);\n\n'
        "static int arg_handle_env_system_set(int argc, const char **argv, void * /*data*/)\n{\n"
        "  if (gold_hardened_is_active()) {\n"
        "    return 1;\n"
        "  }\n",
    )

    # 4. source/blender/python/intern/bpy_interface.cc: install Python audit hook right after init
    replace_once(
        src / "source/blender/python/intern/bpy_interface.cc",
        "#include <Python.h>\n#include <frameobject.h>\n",
        "#include <Python.h>\n#include <frameobject.h>\n\n"
        'extern "C" void gold_hardened_python_init(void) __attribute__((weak));\n',
    )
    replace_once(
        src / "source/blender/python/intern/bpy_interface.cc",
        "    if (!has_python_executable) {\n      PySys_SetObject(\"executable\", Py_None);\n    }\n  }\n",
        "    if (!has_python_executable) {\n      PySys_SetObject(\"executable\", Py_None);\n    }\n  }\n\n"
        "  if (gold_hardened_python_init) {\n"
        "    gold_hardened_python_init();\n"
        "  }\n",
    )

    print("Applied gold hardening hooks cleanly to", src)


if __name__ == "__main__":
    main()
