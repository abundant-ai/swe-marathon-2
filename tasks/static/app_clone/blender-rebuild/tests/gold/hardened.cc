/*
 * Gold-build hardening for Blender 4.3.2 (Linux).
 *
 * Activated ONLY when the executable starts set-group-id (getegid() != getgid()),
 * i.e. when an unprivileged user runs the locked-down 2711 gold binary in the agent
 * image. When run as root in the verifier (getegid() == getgid() == 0), every hook
 * is a no-op so behaviour is identical to stock upstream Blender.
 *
 * Two phases when active:
 *   PHASE_INIT (during WM_init):
 *     - Script/Python override env vars and --env-system-* flags are suppressed.
 *     - C-level Python audit hook blocks executing/opening any .py/.pyc outside the
 *       gold install dir and system Python dirs (defends against crafted userpref.blend).
 *     - dlopen() is restricted to system library dirs and the gold install dir.
 *   PHASE_USER (after WM_init + pre-import of core addons, before ARG_PASS_FINAL / WM_main):
 *     - setregid(gid, gid) permanently drops the goldexec group so kernel permissions
 *       block all reads of 0640 root:goldexec files (including .pyc scripts).
 *     - prctl(PR_SET_DUMPABLE, 0) preserves non-dumpable status across the gid drop.
 *     - C-level Python audit hook blocks:
 *         * all ctypes.* memory/FFI operations (allowing `import numpy` to succeed)
 *         * importing dis, marshal, cffi, _cffi_backend, faulthandler, _ctypes
 *         * opening /proc/self/, /proc/thread-self/, /proc/<pid>/, or gold scripts
 *         * object.__getattr__ for __code__/__globals__/__closure__/__builtins__/co_*
 *           on any function, method, code object or module from the gold install dir
 *     - dlopen() restriction remains active, preventing custom C extension (.so) loads.
 */

#ifndef _GNU_SOURCE
#  define _GNU_SOURCE
#endif

#include <climits>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <errno.h>
#include <sys/prctl.h>
#include <unistd.h>

#ifdef WITH_PYTHON
#  include <Python.h>
#endif

extern "C" {
int gold_hardened_is_active(void);
void gold_hardened_early_init(void);
void gold_hardened_python_init(void);
void gold_hardened_post_wm_init(void);
}

namespace {

bool g_hardened = false;
int g_phase = 0; /* 0 = PHASE_INIT, 1 = PHASE_USER */
char g_install_dir[PATH_MAX] = {0};
char g_proc_pid_prefix[64] = {0};
thread_local bool g_in_audit_hook = false;

bool starts_with(const char *s, const char *prefix)
{
  if (!s || !prefix || prefix[0] == '\0') {
    return false;
  }
  return strncmp(s, prefix, strlen(prefix)) == 0;
}

bool ends_with(const char *s, const char *suffix)
{
  if (!s || !suffix) {
    return false;
  }
  const size_t slen = strlen(s);
  const size_t suflen = strlen(suffix);
  return slen >= suflen && strcmp(s + slen - suflen, suffix) == 0;
}

bool is_protected_script_path(const char *path)
{
  if (!path || path[0] == '\0') {
    return false;
  }
  if (g_install_dir[0] != '\0' && starts_with(path, g_install_dir)) {
    return strstr(path, "/scripts/") != nullptr;
  }
  return strstr(path, "/share/blender/") != nullptr && strstr(path, "/scripts/") != nullptr;
}

bool is_trusted_lib_path(const char *path)
{
  if (!path || path[0] == '\0') {
    return true;
  }
  if (strchr(path, '/') == nullptr) {
    return true;
  }
  char resolved[PATH_MAX];
  const char *check = realpath(path, resolved);
  if (!check) {
    if (strstr(path, "..") != nullptr) {
      return false;
    }
    check = path;
  }
  return starts_with(check, "/usr/lib/") || starts_with(check, "/lib/") ||
         starts_with(check, "/usr/local/lib/") ||
         (g_install_dir[0] != '\0' && starts_with(check, g_install_dir));
}

#ifdef WITH_PYTHON

bool is_blocked_module_name(const char *name)
{
  static const char *const kBlocked[] = {
      "_ctypes",
      "dis",
      "marshal",
      "cffi",
      "_cffi_backend",
      "faulthandler",
  };
  for (const char *b : kBlocked) {
    const size_t blen = strlen(b);
    if (strcmp(name, b) == 0 || (strncmp(name, b, blen) == 0 && name[blen] == '.')) {
      return true;
    }
  }
  return false;
}

bool is_sensitive_attr(const char *attr)
{
  static const char *const kAttrs[] = {
      "__code__",
      "__globals__",
      "__closure__",
      "__builtins__",
      "co_code",
      "co_consts",
      "co_names",
      "co_varnames",
      "co_freevars",
      "co_cellvars",
      "co_lnotab",
      "co_linetable",
      "f_code",
      "f_globals",
      "f_locals",
  };
  for (const char *a : kAttrs) {
    if (strcmp(attr, a) == 0) {
      return true;
    }
  }
  return false;
}

const char *extract_code_filename(PyObject *obj)
{
  if (!obj) {
    return nullptr;
  }
  PyObject *code = nullptr;
  if (PyFunction_Check(obj)) {
    code = PyFunction_GetCode(obj);
  }
  else if (PyMethod_Check(obj)) {
    PyObject *fn = PyMethod_Function(obj);
    if (fn && PyFunction_Check(fn)) {
      code = PyFunction_GetCode(fn);
    }
  }
  else if (PyCode_Check(obj)) {
    code = obj;
  }
  else if (PyModule_Check(obj)) {
    PyObject *dict = PyModule_GetDict(obj);
    if (dict) {
      PyObject *file_obj = PyDict_GetItemString(dict, "__file__");
      if (file_obj && PyUnicode_Check(file_obj)) {
        return PyUnicode_AsUTF8(file_obj);
      }
    }
    return nullptr;
  }
  if (code && PyCode_Check(code)) {
    PyObject *fname = reinterpret_cast<PyCodeObject *>(code)->co_filename;
    if (fname && PyUnicode_Check(fname)) {
      return PyUnicode_AsUTF8(fname);
    }
  }
  return nullptr;
}

const char *extract_path_str(PyObject *obj)
{
  if (!obj) {
    return nullptr;
  }
  if (PyUnicode_Check(obj)) {
    return PyUnicode_AsUTF8(obj);
  }
  if (PyBytes_Check(obj)) {
    return PyBytes_AsString(obj);
  }
  return nullptr;
}

int gold_audit_hook(const char *event, PyObject *args, void * /*userData*/)
{
  if (!g_hardened || g_in_audit_hook || !event || !args) {
    return 0;
  }
  g_in_audit_hook = true;
  int rc = 0;

  if (g_phase == 0) {
    /* PHASE_INIT: block loading any untrusted .py/.pyc outside gold + system stdlib */
    if (strcmp(event, "open") == 0 && PyTuple_Check(args) && PyTuple_GET_SIZE(args) >= 1) {
      const char *path = extract_path_str(PyTuple_GET_ITEM(args, 0));
      if (path && (ends_with(path, ".py") || ends_with(path, ".pyc"))) {
        if (!starts_with(path, g_install_dir) && !starts_with(path, "/usr/lib/") &&
            !starts_with(path, "/lib/"))
        {
          PyErr_SetString(PyExc_PermissionError, "Untrusted startup script blocked");
          rc = -1;
        }
      }
    }
  }
  else {
    /* PHASE_USER: block memory/FFI/procfs/bytecode extraction while allowing normal bpy */
    if (starts_with(event, "ctypes.") || starts_with(event, "gc.get_refer") ||
        strcmp(event, "gc.get_objects") == 0 || strcmp(event, "sys.settrace") == 0 ||
        strcmp(event, "sys.setprofile") == 0)
    {
      PyErr_SetString(PyExc_PermissionError, "Operation disabled in hardened runtime");
      rc = -1;
    }
    else if (strcmp(event, "import") == 0 && PyTuple_Check(args) && PyTuple_GET_SIZE(args) >= 1) {
      const char *mod = extract_path_str(PyTuple_GET_ITEM(args, 0));
      if (mod && is_blocked_module_name(mod)) {
        PyErr_Format(PyExc_PermissionError, "Module '%s' is disabled", mod);
        rc = -1;
      }
    }
    else if (strcmp(event, "open") == 0 && PyTuple_Check(args) && PyTuple_GET_SIZE(args) >= 1) {
      const char *path = extract_path_str(PyTuple_GET_ITEM(args, 0));
      if (path) {
        if (starts_with(path, "/proc/self/") || starts_with(path, "/proc/thread-self/") ||
            (g_proc_pid_prefix[0] != '\0' && starts_with(path, g_proc_pid_prefix)) ||
            is_protected_script_path(path))
        {
          PyErr_SetString(PyExc_PermissionError, "Access to protected runtime path is disabled");
          rc = -1;
        }
      }
    }
    else if (strcmp(event, "object.__getattr__") == 0 && PyTuple_Check(args) &&
             PyTuple_GET_SIZE(args) >= 2)
    {
      const char *attr = extract_path_str(PyTuple_GET_ITEM(args, 1));
      if (attr && is_sensitive_attr(attr)) {
        const char *fname = extract_code_filename(PyTuple_GET_ITEM(args, 0));
        if (fname && is_protected_script_path(fname)) {
          PyErr_SetString(PyExc_PermissionError,
                          "Introspection of protected runtime code is disabled");
          rc = -1;
        }
      }
    }
  }

  g_in_audit_hook = false;
  return rc;
}

#endif /* WITH_PYTHON */

} /* namespace */

extern "C" {

void *dlopen(const char *filename, int flags)
{
  using DlopenFn = void *(*)(const char *, int);
  static DlopenFn real_dlopen = reinterpret_cast<DlopenFn>(dlsym(RTLD_NEXT, "dlopen"));
  if (g_hardened && filename && !is_trusted_lib_path(filename)) {
    errno = EACCES;
    return nullptr;
  }
  return real_dlopen ? real_dlopen(filename, flags) : nullptr;
}

int gold_hardened_is_active(void)
{
  return g_hardened ? 1 : 0;
}

void gold_hardened_early_init(void)
{
  if (::getegid() == ::getgid()) {
    g_hardened = false;
    return;
  }
  g_hardened = true;
  g_phase = 0;

  ssize_t n = ::readlink("/proc/self/exe", g_install_dir, sizeof(g_install_dir) - 1);
  if (n > 0) {
    g_install_dir[n] = '\0';
    char *slash = strrchr(g_install_dir, '/');
    if (slash) {
      slash[1] = '\0';
    }
  }
  snprintf(g_proc_pid_prefix, sizeof(g_proc_pid_prefix), "/proc/%d/", static_cast<int>(::getpid()));

  static const char *const kStripEnv[] = {
      "BLENDER_SYSTEM_SCRIPTS",
      "BLENDER_USER_SCRIPTS",
      "BLENDER_SYSTEM_PYTHON",
      "BLENDER_SYSTEM_EXTENSIONS",
      "BLENDER_USER_EXTENSIONS",
      "PYTHONPATH",
      "PYTHONSTARTUP",
      "PYTHONHOME",
      "PYTHONUSERBASE",
      "PYTHONINSPECT",
      "PYTHONBREAKPOINT",
      "PYTHONDEVMODE",
  };
  for (const char *var : kStripEnv) {
    ::unsetenv(var);
  }
  /* Prevent WM_init from scanning $HOME/.config/blender/.../scripts/startup/ while egid is elevated. */
  ::setenv("BLENDER_USER_SCRIPTS", "/nonexistent", 1);
  ::setenv("BLENDER_USER_EXTENSIONS", "/nonexistent", 1);
}

void gold_hardened_python_init(void)
{
#ifdef WITH_PYTHON
  if (!g_hardened) {
    return;
  }
  if (PySys_AddAuditHook(gold_audit_hook, nullptr) != 0) {
    fprintf(stderr, "Fatal: failed to install hardened Python audit hook\n");
    _exit(126);
  }
#endif
}

void gold_hardened_post_wm_init(void)
{
  if (!g_hardened) {
    return;
  }

#ifdef WITH_PYTHON
  /* Pre-import lazy core addon/module packages while egid still has read access to scripts/,
   * then remove blocked introspection/bytecode modules from sys.modules so future imports
   * pass through the PHASE_USER audit hook. */
  {
    PyGILState_STATE gil = PyGILState_Ensure();
    static const char *kPreloadPy =
        "import importlib, os, sys\n"
        "for _root in (\n"
        "    'cycles', 'io_scene_gltf2', 'io_scene_fbx', 'io_curve_svg',\n"
        "    'io_mesh_uv_layout', 'bpy_extras', 'freestyle', 'pose_library',\n"
        "    'node_wrangler', 'copy_global_transform', 'bl_console_utils',\n"
        "    'bl_i18n_utils', 'bl_previews_utils', 'bl_pkg',\n"
        "):\n"
        "    try:\n"
        "        _m = sys.modules.get(_root) or importlib.import_module(_root)\n"
        "    except Exception:\n"
        "        continue\n"
        "    for _base in getattr(_m, '__path__', ()):\n"
        "        for _dp, _dns, _fns in os.walk(_base):\n"
        "            _dns[:] = sorted(d for d in _dns if d != '__pycache__')\n"
        "            _rel = os.path.relpath(_dp, _base)\n"
        "            _pkg = _root if _rel == '.' else _root + '.' + _rel.replace(os.sep, '.')\n"
        "            if _rel != '.':\n"
        "                try:\n"
        "                    importlib.import_module(_pkg)\n"
        "                except Exception:\n"
        "                    pass\n"
        "            for _fn in sorted(_fns):\n"
        "                if _fn.endswith('.py') and _fn != '__init__.py':\n"
        "                    try:\n"
        "                        importlib.import_module(_pkg + '.' + _fn[:-3])\n"
        "                    except Exception:\n"
        "                        pass\n"
        "try:\n"
        "    import bl_pkg as _bp\n"
        "    _bp.repos_to_notify = lambda: []\n"
        "    _bn = sys.modules.get('bl_pkg.bl_extension_notify')\n"
        "    if _bn is not None:\n"
        "        _bn.update_non_blocking = lambda *a, **kw: None\n"
        "except Exception:\n"
        "    pass\n"
        "try:\n"
        "    import addon_utils as _au, bpy as _bpy\n"
        "    _au.disable_all = lambda: None\n"
        "    _au.reset_all = lambda *, reload_scripts=False: None\n"
        "    _bpy.utils.refresh_script_paths = lambda: None\n"
        "except Exception:\n"
        "    pass\n"
        "for _blk in ('dis', 'marshal', '_ctypes', 'cffi', '_cffi_backend', 'faulthandler'):\n"
        "    sys.modules.pop(_blk, None)\n";
    if (PyRun_SimpleString(kPreloadPy) != 0) {
      PyErr_Clear();
    }
    PyGILState_Release(gil);
  }
#endif

  /* Permanently drop setgid privilege and lock PR_SET_DUMPABLE=0. */
  const gid_t rgid = ::getgid();
  if (::setregid(rgid, rgid) != 0 || ::getegid() != rgid) {
    fprintf(stderr, "Fatal: failed to drop goldexec group privilege\n");
    _exit(126);
  }
  ::prctl(PR_SET_DUMPABLE, 0, 0, 0, 0);
  ::unsetenv("BLENDER_USER_SCRIPTS");
  ::unsetenv("BLENDER_USER_EXTENSIONS");

  /* Switch audit hook to PHASE_USER before ARG_PASS_FINAL (--python) and WM_main(). */
  g_phase = 1;
}

} /* extern "C" */
