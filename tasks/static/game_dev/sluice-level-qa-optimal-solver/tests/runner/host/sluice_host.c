/*
 * sluice-host: the level editor's plugin host.
 *
 * Runs one WebAssembly command module (WASI preview 1) on one level under the editor's
 * release limits, as /app/docs/FORMATS.md describes:
 *
 *   sluice-host [--fuel N] [--memory-mib M] [--wall-seconds S] [--out FILE] [--stats FILE]
 *               MODULE.wasm < LEVEL
 *
 * The level is the module's standard input. Its standard output goes to FILE (or to this
 * program's standard output). One JSON line of run facts goes to the --stats file (or to
 * standard error): how the run ended, the fuel used, the size of linear memory at the end,
 * and the number of output bytes. A run still going after the wall-time limit is ended there,
 * and its output up to that moment is kept like any other run's.
 *
 * The module sees no files, no environment, the single argument "audit", clocks that count
 * fuel used (1 ns per unit), and a fixed stream from random_get, which costs one unit of fuel
 * per byte it writes. fd_read and fd_write take at most 1024 buffers per call and cost one unit
 * per buffer and per byte. Every wasi_snapshot_preview1 function is provided; the ones that would
 * need files, sockets or signals return an error code. Imports from any other module make
 * instantiation fail. The engine has the garbage-collection, typed function reference and
 * exception proposals turned off; a module has at most two tables of at most 65,536 elements.
 *
 * The stats line is plain ASCII: every byte of a message outside printable ASCII is written as a
 * \u00XX escape, so a message cut short in the middle of a UTF-8 sequence still reads as JSON.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <wasm.h>
#include <wasmtime.h>

#define RELEASE_FUEL 3000000000ULL
#define RELEASE_MEMORY_MIB 64ULL
#define RELEASE_WALL_SECONDS 120ULL
#define MODULE_LIMIT (32u << 20)
#define LEVEL_LIMIT (1u << 20)
#define STDOUT_LIMIT (4u << 20)
#define STDERR_LIMIT (64u << 10)
#define WASM_STACK (8u << 20)
#define THREAD_STACK (256u << 20)
#define MAX_IOVS 1024u
#define TABLE_ELEMENTS (1 << 16)

enum { E_SUCCESS = 0, E_BADF = 8, E_FAULT = 21, E_INVAL = 28, E_NOTSUP = 58, E_SPIPE = 70 };

typedef struct {
  uint8_t *data;
  size_t len, cap, limit;
  bool overflow;
} buf_t;

typedef struct {
  uint64_t fuel;
  uint64_t memory_bytes;
  const uint8_t *module;
  size_t module_len;
  const uint8_t *input;
  size_t input_len;
  size_t input_pos;
  buf_t out, err;
  uint64_t stream;
  bool exited;
  bool fuel_trap;
  int exit_code;
  /* results */
  const char *status;
  char message[512];
  uint64_t fuel_used;
  uint64_t memory_end;
} run_t;

static run_t RUN;

/* The output buffers are shared with the thread that watches the wall-time limit. */
static pthread_mutex_t OUT_LOCK = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t DONE_LOCK = PTHREAD_MUTEX_INITIALIZER;
static bool DONE;

static bool buf_append(buf_t *b, const uint8_t *p, size_t n) {
  size_t room = b->limit - b->len;
  size_t take = n < room ? n : room;
  if (b->len + take > b->cap) {
    size_t cap = b->cap ? b->cap : 65536;
    while (cap < b->len + take) cap *= 2;
    uint8_t *d = realloc(b->data, cap);
    if (!d) return false;
    b->data = d;
    b->cap = cap;
  }
  memcpy(b->data + b->len, p, take);
  b->len += take;
  if (take < n) b->overflow = true;
  return take == n;
}

static uint8_t *read_all(FILE *f, size_t limit, size_t *len, bool *too_big) {
  size_t cap = 65536, n = 0;
  uint8_t *d = malloc(cap);
  *too_big = false;
  if (!d) return NULL;
  for (;;) {
    if (n == cap) {
      if (cap > limit) break;
      cap *= 2;
      uint8_t *e = realloc(d, cap);
      if (!e) { free(d); return NULL; }
      d = e;
    }
    size_t r = fread(d + n, 1, cap - n, f);
    n += r;
    if (r == 0) break;
  }
  if (n > limit) *too_big = true;
  *len = n;
  return d;
}

/* ---- guest memory access ---- */

typedef struct {
  uint8_t *base;
  size_t size;
} mem_t;

static bool guest_memory(wasmtime_caller_t *caller, mem_t *m) {
  wasmtime_extern_t item;
  if (!wasmtime_caller_export_get(caller, "memory", 6, &item) || item.kind != WASMTIME_EXTERN_MEMORY) return false;
  wasmtime_context_t *cx = wasmtime_caller_context(caller);
  m->base = wasmtime_memory_data(cx, &item.of.memory);
  m->size = wasmtime_memory_data_size(cx, &item.of.memory);
  return true;
}

static bool in_bounds(const mem_t *m, uint32_t ptr, uint64_t len) {
  return (uint64_t)ptr + len <= (uint64_t)m->size;
}

static void put_u32(uint8_t *p, uint32_t v) { memcpy(p, &v, 4); }
static void put_u64(uint8_t *p, uint64_t v) { memcpy(p, &v, 8); }
static uint32_t get_u32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }

static uint64_t fuel_used(wasmtime_caller_t *caller) {
  uint64_t left = 0;
  wasmtime_error_t *e = wasmtime_context_get_fuel(wasmtime_caller_context(caller), &left);
  if (e) { wasmtime_error_delete(e); return 0; }
  return RUN.fuel - left;
}

static wasm_trap_t *charge(wasmtime_caller_t *caller, uint64_t units);

#define ARG_I32(k) ((uint32_t)args[k].of.i32)
#define RET(v) do { results[0].kind = WASMTIME_I32; results[0].of.i32 = (int32_t)(v); return NULL; } while (0)
#define HOSTFN(name) static wasm_trap_t *name(void *env, wasmtime_caller_t *caller, const wasmtime_val_t *args, \
                                              size_t nargs, wasmtime_val_t *results, size_t nresults)

HOSTFN(h_args_sizes_get) {
  (void)env; (void)nargs; (void)nresults;
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(0), 4) || !in_bounds(&m, ARG_I32(1), 4)) RET(E_FAULT);
  put_u32(m.base + ARG_I32(0), 1);
  put_u32(m.base + ARG_I32(1), 6);
  RET(E_SUCCESS);
}

HOSTFN(h_args_get) {
  (void)env; (void)nargs; (void)nresults;
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(0), 4) || !in_bounds(&m, ARG_I32(1), 6)) RET(E_FAULT);
  put_u32(m.base + ARG_I32(0), ARG_I32(1));
  memcpy(m.base + ARG_I32(1), "audit", 6);
  RET(E_SUCCESS);
}

HOSTFN(h_environ_sizes_get) {
  (void)env; (void)nargs; (void)nresults;
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(0), 4) || !in_bounds(&m, ARG_I32(1), 4)) RET(E_FAULT);
  put_u32(m.base + ARG_I32(0), 0);
  put_u32(m.base + ARG_I32(1), 0);
  RET(E_SUCCESS);
}

HOSTFN(h_environ_get) {
  (void)env; (void)caller; (void)args; (void)nargs; (void)nresults;
  RET(E_SUCCESS);
}

HOSTFN(h_clock_res_get) {
  (void)env; (void)nargs; (void)nresults;
  mem_t m;
  if (ARG_I32(0) > 3) RET(E_INVAL);
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(1), 8)) RET(E_FAULT);
  put_u64(m.base + ARG_I32(1), 1);
  RET(E_SUCCESS);
}

HOSTFN(h_clock_time_get) {
  (void)env; (void)nargs; (void)nresults;
  mem_t m;
  if (ARG_I32(0) > 3) RET(E_INVAL);
  uint64_t t = fuel_used(caller);
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(2), 8)) RET(E_FAULT);
  put_u64(m.base + ARG_I32(2), t);
  RET(E_SUCCESS);
}

HOSTFN(h_fd_read) {
  (void)env; (void)nargs; (void)nresults;
  uint32_t fd = ARG_I32(0), iovs = ARG_I32(1), n = ARG_I32(2), out = ARG_I32(3);
  if (fd != 0) RET(E_BADF);
  if (n > MAX_IOVS) RET(E_INVAL);
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, iovs, (uint64_t)n * 8) || !in_bounds(&m, out, 4)) RET(E_FAULT);
  /* the call costs one unit per buffer and one per byte it will copy, paid before the copy */
  uint64_t bytes = 0, left_in = RUN.input_len - RUN.input_pos;
  for (uint32_t k = 0; k < n; k++) {
    uint32_t p = get_u32(m.base + iovs + 8 * k), len = get_u32(m.base + iovs + 8 * k + 4);
    if (!in_bounds(&m, p, len)) RET(E_FAULT);
    bytes += len;
  }
  wasm_trap_t *t = charge(caller, (uint64_t)n + (bytes < left_in ? bytes : left_in));
  if (t) return t;
  if (!guest_memory(caller, &m)) RET(E_FAULT);
  uint32_t total = 0;
  for (uint32_t k = 0; k < n; k++) {
    uint32_t p = get_u32(m.base + iovs + 8 * k), len = get_u32(m.base + iovs + 8 * k + 4);
    /* checked again: a buffer may overlap the iovec array and change it during the copy */
    if (!in_bounds(&m, p, len)) RET(E_FAULT);
    size_t left = RUN.input_len - RUN.input_pos;
    size_t take = len < left ? len : left;
    memcpy(m.base + p, RUN.input + RUN.input_pos, take);
    RUN.input_pos += take;
    total += (uint32_t)take;
    if (take < len) break;
  }
  put_u32(m.base + out, total);
  RET(E_SUCCESS);
}

HOSTFN(h_fd_write) {
  (void)env; (void)nargs; (void)nresults;
  uint32_t fd = ARG_I32(0), iovs = ARG_I32(1), n = ARG_I32(2), out = ARG_I32(3);
  if (fd != 1 && fd != 2) RET(E_BADF);
  if (n > MAX_IOVS) RET(E_INVAL);
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, iovs, (uint64_t)n * 8) || !in_bounds(&m, out, 4)) RET(E_FAULT);
  /* one unit per buffer and one per byte, paid before the write, for standard error too (whose
   * bytes past its 64 KiB are dropped) */
  uint64_t bytes = 0;
  for (uint32_t k = 0; k < n; k++) {
    uint32_t p = get_u32(m.base + iovs + 8 * k), len = get_u32(m.base + iovs + 8 * k + 4);
    if (!in_bounds(&m, p, len)) RET(E_FAULT);
    bytes += len;
  }
  wasm_trap_t *t = charge(caller, (uint64_t)n + bytes);
  if (t) return t;
  if (!guest_memory(caller, &m)) RET(E_FAULT);
  uint32_t total = 0;
  for (uint32_t k = 0; k < n; k++) {
    uint32_t p = get_u32(m.base + iovs + 8 * k), len = get_u32(m.base + iovs + 8 * k + 4);
    if (!in_bounds(&m, p, len)) RET(E_FAULT);
    pthread_mutex_lock(&OUT_LOCK);
    if (fd == 1) {
      if (!buf_append(&RUN.out, m.base + p, len)) {
        RUN.status = "output-limit";
        pthread_mutex_unlock(&OUT_LOCK);
        return wasmtime_trap_new("standard output limit reached", 29);
      }
    } else {
      buf_append(&RUN.err, m.base + p, len);
    }
    pthread_mutex_unlock(&OUT_LOCK);
    total += len;
  }
  put_u32(m.base + out, total);
  RET(E_SUCCESS);
}

HOSTFN(h_fd_fdstat_get) {
  (void)env; (void)nargs; (void)nresults;
  uint32_t fd = ARG_I32(0);
  if (fd > 2) RET(E_BADF);
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(1), 24)) RET(E_FAULT);
  uint8_t *p = m.base + ARG_I32(1);
  memset(p, 0, 24);
  p[0] = 2; /* character device */
  put_u64(p + 8, fd == 0 ? 0x2 : 0x40); /* fd_read or fd_write */
  RET(E_SUCCESS);
}

HOSTFN(h_fd_filestat_get) {
  (void)env; (void)nargs; (void)nresults;
  uint32_t fd = ARG_I32(0);
  if (fd > 2) RET(E_BADF);
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(1), 64)) RET(E_FAULT);
  uint8_t *p = m.base + ARG_I32(1);
  memset(p, 0, 64);
  p[16] = 2;
  RET(E_SUCCESS);
}

HOSTFN(h_fd_std_only) {
  /* fd_close, fd_sync, fd_datasync: nothing to do for the standard streams */
  (void)env; (void)caller; (void)nargs; (void)nresults;
  RET(ARG_I32(0) <= 2 ? E_SUCCESS : E_BADF);
}

HOSTFN(h_fd_seekish) {
  (void)env; (void)caller; (void)nargs; (void)nresults;
  RET(ARG_I32(0) <= 2 ? E_SPIPE : E_BADF);
}

HOSTFN(h_fd_notsup) {
  (void)env; (void)caller; (void)nargs; (void)nresults;
  RET(ARG_I32(0) <= 2 ? E_NOTSUP : E_BADF);
}

HOSTFN(h_badf) {
  (void)env; (void)caller; (void)args; (void)nargs; (void)nresults;
  RET(E_BADF);
}

HOSTFN(h_notsup) {
  (void)env; (void)caller; (void)args; (void)nargs; (void)nresults;
  RET(E_NOTSUP);
}

HOSTFN(h_sched_yield) {
  (void)env; (void)caller; (void)args; (void)nargs; (void)nresults;
  RET(E_SUCCESS);
}

static uint8_t stream_byte(void) {
  /* xorshift64*: a fixed, reproducible stream */
  uint64_t x = RUN.stream;
  x ^= x >> 12;
  x ^= x << 25;
  x ^= x >> 27;
  RUN.stream = x;
  return (uint8_t)((x * 0x2545F4914F6CDD1DULL) >> 56);
}

/* Work done in the host on the module's behalf is paid for in fuel, like the module's own
 * instructions; a charge larger than the fuel left ends the run as out of fuel. */
static wasm_trap_t *charge(wasmtime_caller_t *caller, uint64_t units) {
  wasmtime_context_t *cx = wasmtime_caller_context(caller);
  uint64_t left = 0;
  wasmtime_error_t *e = wasmtime_context_get_fuel(cx, &left);
  if (e) {
    wasmtime_error_delete(e);
    RUN.fuel_trap = true;
    return wasmtime_trap_new("fuel cannot be read", 19);
  }
  if (units > left) {
    e = wasmtime_context_set_fuel(cx, 0);
    if (e) wasmtime_error_delete(e);
    RUN.fuel_trap = true;
    return wasmtime_trap_new("all fuel used", 13);
  }
  e = wasmtime_context_set_fuel(cx, left - units);
  if (e) wasmtime_error_delete(e);
  return NULL;
}

HOSTFN(h_random_get) {
  (void)env; (void)nargs; (void)nresults;
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(0), ARG_I32(1))) RET(E_FAULT);
  wasm_trap_t *t = charge(caller, ARG_I32(1));
  if (t) return t;
  for (uint32_t k = 0; k < ARG_I32(1); k++) m.base[ARG_I32(0) + k] = stream_byte();
  RET(E_SUCCESS);
}

HOSTFN(h_proc_exit) {
  (void)env; (void)caller; (void)nargs; (void)results; (void)nresults;
  RUN.exited = true;
  RUN.exit_code = args[0].of.i32;
  return wasmtime_trap_new("exit", 4);
}

typedef struct {
  const char *name;
  const char *params; /* i = i32, I = i64 */
  int results;
  wasmtime_func_callback_t fn;
} wasi_fn;

static const wasi_fn WASI[] = {
    {"args_get", "ii", 1, h_args_get},
    {"args_sizes_get", "ii", 1, h_args_sizes_get},
    {"environ_get", "ii", 1, h_environ_get},
    {"environ_sizes_get", "ii", 1, h_environ_sizes_get},
    {"clock_res_get", "ii", 1, h_clock_res_get},
    {"clock_time_get", "iIi", 1, h_clock_time_get},
    {"fd_advise", "iIIi", 1, h_fd_notsup},
    {"fd_allocate", "iII", 1, h_fd_notsup},
    {"fd_close", "i", 1, h_fd_std_only},
    {"fd_datasync", "i", 1, h_fd_std_only},
    {"fd_fdstat_get", "ii", 1, h_fd_fdstat_get},
    {"fd_fdstat_set_flags", "ii", 1, h_fd_notsup},
    {"fd_fdstat_set_rights", "iII", 1, h_fd_notsup},
    {"fd_filestat_get", "ii", 1, h_fd_filestat_get},
    {"fd_filestat_set_size", "iI", 1, h_fd_notsup},
    {"fd_filestat_set_times", "iIIi", 1, h_fd_notsup},
    {"fd_pread", "iiiIi", 1, h_fd_seekish},
    {"fd_prestat_get", "ii", 1, h_badf},
    {"fd_prestat_dir_name", "iii", 1, h_badf},
    {"fd_pwrite", "iiiIi", 1, h_fd_seekish},
    {"fd_read", "iiii", 1, h_fd_read},
    {"fd_readdir", "iiiIi", 1, h_fd_notsup},
    {"fd_renumber", "ii", 1, h_fd_notsup},
    {"fd_seek", "iIii", 1, h_fd_seekish},
    {"fd_sync", "i", 1, h_fd_std_only},
    {"fd_tell", "ii", 1, h_fd_seekish},
    {"fd_write", "iiii", 1, h_fd_write},
    {"path_create_directory", "iii", 1, h_badf},
    {"path_filestat_get", "iiiii", 1, h_badf},
    {"path_filestat_set_times", "iiiiIIi", 1, h_badf},
    {"path_link", "iiiiiii", 1, h_badf},
    {"path_open", "iiiiiIIii", 1, h_badf},
    {"path_readlink", "iiiiii", 1, h_badf},
    {"path_remove_directory", "iii", 1, h_badf},
    {"path_rename", "iiiiii", 1, h_badf},
    {"path_symlink", "iiiii", 1, h_badf},
    {"path_unlink_file", "iii", 1, h_badf},
    {"poll_oneoff", "iiii", 1, h_notsup},
    {"proc_exit", "i", 0, h_proc_exit},
    {"proc_raise", "i", 1, h_notsup},
    {"random_get", "ii", 1, h_random_get},
    {"sched_yield", "", 1, h_sched_yield},
    {"sock_accept", "iii", 1, h_badf},
    {"sock_recv", "iiiiii", 1, h_badf},
    {"sock_send", "iiiii", 1, h_badf},
    {"sock_shutdown", "ii", 1, h_badf},
};

static wasm_functype_t *functype(const char *params, int results) {
  size_t np = strlen(params);
  wasm_valtype_vec_t ps, rs;
  wasm_valtype_vec_new_uninitialized(&ps, np);
  for (size_t k = 0; k < np; k++) ps.data[k] = wasm_valtype_new(params[k] == 'I' ? WASM_I64 : WASM_I32);
  wasm_valtype_vec_new_uninitialized(&rs, (size_t)results);
  for (int k = 0; k < results; k++) rs.data[k] = wasm_valtype_new(WASM_I32);
  return wasm_functype_new(&ps, &rs);
}

static void set_error(const char *status, wasmtime_error_t *e, const char *prefix) {
  RUN.status = status;
  if (e) {
    wasm_name_t msg;
    wasmtime_error_message(e, &msg);
    snprintf(RUN.message, sizeof RUN.message, "%s: %.*s", prefix, (int)msg.size, msg.data);
    wasm_byte_vec_delete(&msg);
    wasmtime_error_delete(e);
  } else {
    snprintf(RUN.message, sizeof RUN.message, "%s", prefix);
  }
}

static void *run_module(void *unused) {
  (void)unused;
  wasm_config_t *config = wasm_config_new();
  wasmtime_config_consume_fuel_set(config, true);
  wasmtime_config_cranelift_nan_canonicalization_set(config, true);
  wasmtime_config_wasm_threads_set(config, false);
#ifdef WASMTIME_FEATURE_GC
  /* no garbage-collected objects and no exception objects: a run's host memory is its linear
   * memory, its tables and its stack */
  wasmtime_config_wasm_gc_set(config, false);
  wasmtime_config_wasm_function_references_set(config, false);
  wasmtime_config_wasm_exceptions_set(config, false);
#endif
  wasmtime_config_wasm_relaxed_simd_deterministic_set(config, true);
  wasmtime_config_max_wasm_stack_set(config, WASM_STACK);
#ifdef WASMTIME_FEATURE_ASYNC
  /* this size must not be below the wasm stack size, whether or not async calls are used */
  wasmtime_config_async_stack_size_set(config, WASM_STACK + (1u << 20));
#endif
  wasm_engine_t *engine = wasm_engine_new_with_config(config);
  if (!engine) {
    RUN.status = "host-error";
    snprintf(RUN.message, sizeof RUN.message, "the engine settings were refused");
    return NULL;
  }
  wasmtime_store_t *store = wasmtime_store_new(engine, NULL, NULL);
  wasmtime_context_t *cx = wasmtime_store_context(store);
  /* one instance, one linear memory of the release size, at most two tables of at most 65,536
   * elements each */
  wasmtime_store_limiter(store, (int64_t)RUN.memory_bytes, TABLE_ELEMENTS, 1, 2, 1);
  wasmtime_error_t *e = wasmtime_context_set_fuel(cx, RUN.fuel);
  if (e) { set_error("host-error", e, "fuel"); return NULL; }

  wasmtime_module_t *module = NULL;
  e = wasmtime_module_new(engine, RUN.module, RUN.module_len, &module);
  if (e) { set_error("invalid-module", e, "the module does not load"); return NULL; }

  wasmtime_linker_t *linker = wasmtime_linker_new(engine);
  for (size_t k = 0; k < sizeof WASI / sizeof WASI[0]; k++) {
    wasm_functype_t *ty = functype(WASI[k].params, WASI[k].results);
    e = wasmtime_linker_define_func(linker, "wasi_snapshot_preview1", 22, WASI[k].name, strlen(WASI[k].name), ty,
                                    WASI[k].fn, NULL, NULL);
    wasm_functype_delete(ty);
    if (e) { set_error("host-error", e, "define"); return NULL; }
  }

  wasmtime_instance_t instance;
  wasm_trap_t *trap = NULL;
  e = wasmtime_linker_instantiate(linker, cx, module, &instance, &trap);
  if (e || trap) {
    if (trap) {
      wasm_message_t msg;
      wasm_trap_message(trap, &msg);
      snprintf(RUN.message, sizeof RUN.message, "instantiation trapped: %.*s", (int)msg.size, msg.data);
      wasm_byte_vec_delete(&msg);
      wasm_trap_delete(trap);
      RUN.status = "instantiate-failed";
    } else {
      set_error("instantiate-failed", e, "the module cannot start here");
    }
    return NULL;
  }

  wasmtime_extern_t start;
  if (!wasmtime_instance_export_get(cx, &instance, "_start", 6, &start) || start.kind != WASMTIME_EXTERN_FUNC) {
    RUN.status = "instantiate-failed";
    snprintf(RUN.message, sizeof RUN.message, "the module has no _start function (it is not a command)");
    return NULL;
  }

  trap = NULL;
  e = wasmtime_func_call(cx, &start.of.func, NULL, 0, NULL, 0, &trap);
  uint64_t left = 0;
  wasmtime_error_t *fe = wasmtime_context_get_fuel(cx, &left);
  if (fe) wasmtime_error_delete(fe);
  RUN.fuel_used = RUN.fuel - left;

  wasmtime_extern_t mem;
  if (wasmtime_instance_export_get(cx, &instance, "memory", 6, &mem) && mem.kind == WASMTIME_EXTERN_MEMORY)
    RUN.memory_end = wasmtime_memory_data_size(cx, &mem.of.memory);

  if (RUN.status && strcmp(RUN.status, "output-limit") == 0) {
    snprintf(RUN.message, sizeof RUN.message, "standard output reached %u bytes", STDOUT_LIMIT);
  } else if (RUN.exited) {
    RUN.status = "exited";
  } else if (RUN.fuel_trap) {
    RUN.status = "out-of-fuel";
    if (trap) wasm_trap_delete(trap);
    if (e) wasmtime_error_delete(e);
  } else if (!e && !trap) {
    RUN.status = "exited";
    RUN.exit_code = 0;
  } else if (trap) {
    wasmtime_trap_code_t code;
    if (wasmtime_trap_code(trap, &code) && code == WASMTIME_TRAP_CODE_OUT_OF_FUEL) {
      RUN.status = "out-of-fuel";
    } else {
      wasm_message_t msg;
      wasm_trap_message(trap, &msg);
      RUN.status = "trapped";
      snprintf(RUN.message, sizeof RUN.message, "%.*s", (int)msg.size, msg.data);
      wasm_byte_vec_delete(&msg);
    }
    wasm_trap_delete(trap);
  } else {
    int status = 0;
    if (wasmtime_error_exit_status(e, &status)) {
      RUN.status = "exited";
      RUN.exit_code = status;
      wasmtime_error_delete(e);
    } else {
      set_error("trapped", e, "error");
    }
  }
  return NULL;
}

static void *run_thread(void *unused) {
  run_module(unused);
  pthread_mutex_lock(&DONE_LOCK);
  DONE = true;
  pthread_mutex_unlock(&DONE_LOCK);
  return NULL;
}

static struct timespec STARTED;

static int64_t elapsed_ns(void) {
  struct timespec now;
  clock_gettime(CLOCK_MONOTONIC, &now);
  return (int64_t)(now.tv_sec - STARTED.tv_sec) * 1000000000LL + (int64_t)(now.tv_nsec - STARTED.tv_nsec);
}

/* Waits for the run thread until the wall-time limit, counted from STARTED; true if it finished
 * in time. */
static bool wait_for_run(uint64_t wall_seconds) {
  struct timespec tick = {0, 10 * 1000 * 1000};
  for (;;) {
    pthread_mutex_lock(&DONE_LOCK);
    bool done = DONE;
    pthread_mutex_unlock(&DONE_LOCK);
    if (done) return true;
    if (elapsed_ns() >= (int64_t)wall_seconds * 1000000000LL) return false;
    nanosleep(&tick, NULL);
  }
}

static void json_string(FILE *f, const char *s) {
  fputc('"', f);
  for (; *s; s++) {
    unsigned char c = (unsigned char)*s;
    if (c == '"' || c == '\\') fprintf(f, "\\%c", c);
    else if (c < 0x20 || c >= 0x7f) fprintf(f, "\\u%04x", c);
    else fputc(c, f);
  }
  fputc('"', f);
}

static int usage(void) {
  fprintf(stderr, "usage: sluice-host [--fuel N] [--memory-mib M] [--wall-seconds S] [--out FILE] [--stats FILE] "
                  "MODULE.wasm < LEVEL\n");
  return 2;
}

/* Writes the output and the run facts; returns the program's exit code. */
static int finish(const char *out_path, const char *stats_path, const char *status, const char *message,
                  uint64_t used, uint64_t memory_end) {
  FILE *out = out_path ? fopen(out_path, "wb") : stdout;
  if (!out) {
    fprintf(stderr, "sluice-host: cannot write %s\n", out_path);
    return 2;
  }
  if (RUN.out.len) fwrite(RUN.out.data, 1, RUN.out.len, out);
  if (out != stdout) fclose(out);
  else fflush(stdout);

  FILE *st = stats_path ? fopen(stats_path, "w") : stderr;
  if (!st) {
    fprintf(stderr, "sluice-host: cannot write %s\n", stats_path);
    return 2;
  }
  fprintf(st, "{\"status\":");
  json_string(st, status);
  fprintf(st, ",\"exit_code\":%d,\"fuel_limit\":%" PRIu64 ",\"fuel_used\":%" PRIu64 ",\"memory_bytes\":%" PRIu64
              ",\"output_bytes\":%zu,\"stderr_bytes\":%zu,\"elapsed_wall_ms\":%" PRId64 ",\"message\":",
          RUN.exit_code, RUN.fuel, used, memory_end, RUN.out.len, RUN.err.len, elapsed_ns() / 1000000);
  json_string(st, message);
  fprintf(st, "}\n");
  if (st != stderr) fclose(st);
  return strcmp(status, "host-error") == 0 ? 2 : 0;
}

int main(int argc, char **argv) {
  const char *module_path = NULL, *out_path = NULL, *stats_path = NULL;
  uint64_t wall_seconds = RELEASE_WALL_SECONDS;
  RUN.fuel = RELEASE_FUEL;
  RUN.memory_bytes = RELEASE_MEMORY_MIB << 20;
  for (int k = 1; k < argc; k++) {
    if (!strcmp(argv[k], "--fuel") && k + 1 < argc) {
      char *end;
      RUN.fuel = strtoull(argv[++k], &end, 10);
      if (*end || RUN.fuel == 0) return usage();
    } else if (!strcmp(argv[k], "--memory-mib") && k + 1 < argc) {
      char *end;
      unsigned long long mib = strtoull(argv[++k], &end, 10);
      if (*end || mib == 0 || mib > 4096) return usage();
      RUN.memory_bytes = (uint64_t)mib << 20;
    } else if (!strcmp(argv[k], "--wall-seconds") && k + 1 < argc) {
      char *end;
      wall_seconds = strtoull(argv[++k], &end, 10);
      if (*end || wall_seconds == 0 || wall_seconds > 86400) return usage();
    } else if (!strcmp(argv[k], "--out") && k + 1 < argc) {
      out_path = argv[++k];
    } else if (!strcmp(argv[k], "--stats") && k + 1 < argc) {
      stats_path = argv[++k];
    } else if (argv[k][0] == '-' || module_path) {
      return usage();
    } else {
      module_path = argv[k];
    }
  }
  if (!module_path) return usage();

  bool too_big = false;
  RUN.input = read_all(stdin, LEVEL_LIMIT, &RUN.input_len, &too_big);
  if (!RUN.input || too_big) {
    fprintf(stderr, "sluice-host: the level on standard input is missing or larger than %u bytes\n", LEVEL_LIMIT);
    return 2;
  }
  clock_gettime(CLOCK_MONOTONIC, &STARTED);
  RUN.out.limit = STDOUT_LIMIT;
  RUN.err.limit = STDERR_LIMIT;
  RUN.stream = 0x9E3779B97F4A7C15ULL;

  FILE *mf = fopen(module_path, "rb");
  if (!mf) {
    RUN.status = "invalid-module";
    snprintf(RUN.message, sizeof RUN.message, "cannot open %s: %s", module_path, strerror(errno));
  } else {
    uint8_t *bytes = read_all(mf, MODULE_LIMIT, &RUN.module_len, &too_big);
    fclose(mf);
    if (!bytes) {
      RUN.status = "host-error";
      snprintf(RUN.message, sizeof RUN.message, "out of memory reading the module");
    } else if (too_big) {
      RUN.status = "invalid-module";
      snprintf(RUN.message, sizeof RUN.message, "the module is larger than %u bytes", MODULE_LIMIT);
    } else {
      RUN.module = bytes;
      pthread_attr_t attr;
      pthread_t th;
      pthread_attr_init(&attr);
      pthread_attr_setstacksize(&attr, THREAD_STACK);
      if (pthread_create(&th, &attr, run_thread, NULL) != 0) {
        RUN.status = "host-error";
        snprintf(RUN.message, sizeof RUN.message, "cannot start the run thread");
      } else if (wait_for_run(wall_seconds)) {
        pthread_join(th, NULL);
      } else {
        /* The run is still going: keep its output so far and end the process here. */
        pthread_mutex_lock(&OUT_LOCK);
        char message[96];
        snprintf(message, sizeof message, "the run was still going after %" PRIu64 " s of wall time", wall_seconds);
        int code = finish(out_path, stats_path, "wall-limit", message, 0, 0);
        _exit(code);
      }
    }
  }
  if (!RUN.status) RUN.status = "host-error";
  return finish(out_path, stats_path, RUN.status, RUN.message, RUN.fuel_used, RUN.memory_end);
}
