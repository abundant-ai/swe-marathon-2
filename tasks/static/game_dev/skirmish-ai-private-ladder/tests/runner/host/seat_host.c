/*
 * seat-host: runs one AI module for one seat of one game, as docs/BOT_INTERFACE.md describes.
 *
 *   seat-host [--memory-mib M] [--seed N] [--precompiled] MODULE
 *   seat-host --compile OUT MODULE.wasm
 *
 * The arena starts one seat-host per seat and talks to it over standard input and output. Once
 * the module is loaded (or found not to load), the host prints `ready`; then it answers calls:
 *
 *   init <turn> <fuel> <len> <limit_ms>\n<len bytes>   fresh instance, then sk_init with the board text
 *   turn <turn> <fuel> <len> <limit_ms>\n<len bytes>   sk_turn on the live instance with the turn text
 *
 * and the host answers each with
 *
 *   done <status> <fuel_used> <wall_us> <len>\n<len bytes>
 *
 * where the bytes are the last commit the module made during that call (len -1: none), wall_us
 * is the wall time of the call itself in microseconds (from the start of the call, instance
 * creation included for an init, to its end; reading the input and writing the reply are not
 * part of it), and the status is ok, trapped, out-of-fuel, wall-limit (the call was still
 * running after limit_ms of wall time and was interrupted), not-loaded (the module cannot be
 * compiled or instantiated here) or no-instance (a turn without a live instance). After any
 * status but ok the instance is dropped; the arena sends init again before the next turn.
 *
 * `--compile OUT` compiles MODULE.wasm once, checks its exports, writes the compiled module to OUT
 * and exits: 0 when it compiled, 1 when it does not compile or lacks an export. A later host
 * started with `--precompiled` loads OUT without compiling again; the compiled code is the same,
 * so the module plays exactly as if it had been compiled by that host.
 *
 * Inside the sandbox the module sees no files, no environment, no arguments, a clock that reads
 * turn * 10^9 ns, and a pseudo-random stream fixed by --seed. Imports may come only from the
 * module `sk` (commit, fuel_left, log) and `wasi_snapshot_preview1`; any other import makes
 * the module fail to load. Host calls are paid in fuel: commit 1,000 + 1 per byte, log
 * 100 + 1 per byte, random_get 1 per byte, fd_write like log, any other WASI call 10.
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

#define MODULE_LIMIT (32u << 20)
#define INPUT_LIMIT (1u << 20)
#define COMMIT_LIMIT (64u << 10)
#define LOG_LIMIT (256u << 10)
#define WASM_STACK (1u << 20)
#define TABLE_ELEMENTS 65536
#define MAX_IOVS 1024u
#define CALL_LIMIT_MS_MAX 60000u

enum { E_SUCCESS = 0, E_BADF = 8, E_FAULT = 21, E_INVAL = 28, E_NOTSUP = 58, E_SPIPE = 70 };

typedef struct {
  wasm_engine_t *engine;
  wasmtime_module_t *module;
  wasmtime_linker_t *linker;
  wasmtime_store_t *store; /* NULL when there is no live instance */
  wasmtime_instance_t instance;
  uint64_t memory_bytes;
  uint64_t turn;
  uint64_t stream;
  bool fuel_trap;
  bool exited;
  uint8_t *commit;
  int64_t commit_len; /* -1: no commit in this call */
  size_t log_used;
  bool loaded;
} host_t;

static host_t H;

/* ---- the wall-time guard ----
 * A watchdog thread ends a call that is still running at its deadline by advancing the engine's
 * epoch: the module traps at its next loop or call (WASMTIME_TRAP_CODE_INTERRUPT), and the last
 * commit it made stands, as after any other trap. */

static pthread_mutex_t W_LOCK = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t W_COND = PTHREAD_COND_INITIALIZER;
static bool W_ARMED;
static bool W_FIRED;
static struct timespec W_DEADLINE;

static uint64_t now_us(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return (uint64_t)t.tv_sec * 1000000u + (uint64_t)t.tv_nsec / 1000u;
}

static void *watchdog(void *arg) {
  (void)arg;
  pthread_mutex_lock(&W_LOCK);
  for (;;) {
    while (!W_ARMED) pthread_cond_wait(&W_COND, &W_LOCK);
    struct timespec deadline = W_DEADLINE;
    int rc = 0;
    while (W_ARMED && rc != ETIMEDOUT && !W_FIRED) {
      struct timespec now;
      clock_gettime(CLOCK_MONOTONIC, &now);
      if (now.tv_sec > deadline.tv_sec || (now.tv_sec == deadline.tv_sec && now.tv_nsec >= deadline.tv_nsec)) {
        rc = ETIMEDOUT;
        break;
      }
      /* condition variables wait on the real-time clock; re-check the monotonic one after each
       * wake, at most every 50 ms */
      struct timespec real;
      clock_gettime(CLOCK_REALTIME, &real);
      real.tv_nsec += 50000000;
      if (real.tv_nsec >= 1000000000) { real.tv_sec += 1; real.tv_nsec -= 1000000000; }
      rc = pthread_cond_timedwait(&W_COND, &W_LOCK, &real);
      if (rc == ETIMEDOUT) rc = 0;
    }
    if (W_ARMED && rc == ETIMEDOUT && !W_FIRED) {
      W_FIRED = true;
      wasmtime_engine_increment_epoch(H.engine);
    }
    while (W_ARMED && W_FIRED) pthread_cond_wait(&W_COND, &W_LOCK);
  }
  return NULL;
}

static void arm(uint64_t limit_ms) {
  pthread_mutex_lock(&W_LOCK);
  clock_gettime(CLOCK_MONOTONIC, &W_DEADLINE);
  W_DEADLINE.tv_sec += (time_t)(limit_ms / 1000);
  W_DEADLINE.tv_nsec += (long)(limit_ms % 1000) * 1000000L;
  if (W_DEADLINE.tv_nsec >= 1000000000) { W_DEADLINE.tv_sec += 1; W_DEADLINE.tv_nsec -= 1000000000; }
  W_FIRED = false;
  W_ARMED = true;
  pthread_cond_broadcast(&W_COND);
  pthread_mutex_unlock(&W_LOCK);
}

/* Ends the guard of the current call; returns whether it fired. */
static bool disarm(void) {
  pthread_mutex_lock(&W_LOCK);
  bool fired = W_FIRED;
  W_ARMED = false;
  W_FIRED = false;
  pthread_cond_broadcast(&W_COND);
  pthread_mutex_unlock(&W_LOCK);
  return fired;
}

/* ---- guest memory ---- */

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

static bool in_bounds(const mem_t *m, uint32_t ptr, uint64_t len) { return (uint64_t)ptr + len <= (uint64_t)m->size; }
static void put_u32(uint8_t *p, uint32_t v) { memcpy(p, &v, 4); }
static void put_u64(uint8_t *p, uint64_t v) { memcpy(p, &v, 8); }
static uint32_t get_u32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }

/* Work the host does for the module is paid in fuel; a charge larger than the fuel left ends
 * the call as out of fuel. */
static wasm_trap_t *charge(wasmtime_caller_t *caller, uint64_t units) {
  wasmtime_context_t *cx = wasmtime_caller_context(caller);
  uint64_t left = 0;
  wasmtime_error_t *e = wasmtime_context_get_fuel(cx, &left);
  if (e) {
    wasmtime_error_delete(e);
    H.fuel_trap = true;
    return wasmtime_trap_new("fuel cannot be read", 19);
  }
  if (units > left) {
    e = wasmtime_context_set_fuel(cx, 0);
    if (e) wasmtime_error_delete(e);
    H.fuel_trap = true;
    return wasmtime_trap_new("all fuel used", 13);
  }
  e = wasmtime_context_set_fuel(cx, left - units);
  if (e) wasmtime_error_delete(e);
  return NULL;
}

static void log_bytes(const uint8_t *p, size_t n) {
  size_t room = LOG_LIMIT - H.log_used;
  size_t take = n < room ? n : room;
  if (take) {
    fwrite(p, 1, take, stderr);
    H.log_used += take;
  }
}

#define ARG_I32(k) ((uint32_t)args[k].of.i32)
#define RET(v) do { results[0].kind = WASMTIME_I32; results[0].of.i32 = (int32_t)(v); return NULL; } while (0)
#define HOSTFN(name) static wasm_trap_t *name(void *env, wasmtime_caller_t *caller, const wasmtime_val_t *args, \
                                              size_t nargs, wasmtime_val_t *results, size_t nresults)
#define UNUSED (void)env; (void)nargs; (void)nresults

/* ---- the sk module ---- */

HOSTFN(h_commit) {
  UNUSED;
  uint32_t ptr = ARG_I32(0), len = ARG_I32(1);
  wasm_trap_t *t = charge(caller, 1000u + (uint64_t)len);
  if (t) return t;
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, ptr, len)) RET(-1);
  if (len > COMMIT_LIMIT) RET(-1);
  memcpy(H.commit, m.base + ptr, len);
  H.commit_len = len;
  RET(0);
}

HOSTFN(h_fuel_left) {
  UNUSED; (void)args;
  uint64_t left = 0;
  wasmtime_error_t *e = wasmtime_context_get_fuel(wasmtime_caller_context(caller), &left);
  if (e) { wasmtime_error_delete(e); left = 0; }
  results[0].kind = WASMTIME_I64;
  results[0].of.i64 = (int64_t)left;
  return NULL;
}

HOSTFN(h_log) {
  UNUSED; (void)results;
  uint32_t ptr = ARG_I32(0), len = ARG_I32(1);
  wasm_trap_t *t = charge(caller, 100u + (uint64_t)len);
  if (t) return t;
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, ptr, len)) return NULL;
  log_bytes(m.base + ptr, len);
  return NULL;
}

/* ---- wasi_snapshot_preview1 ---- */

HOSTFN(h_args_sizes_get) {
  UNUSED;
  wasm_trap_t *t = charge(caller, 10);
  if (t) return t;
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(0), 4) || !in_bounds(&m, ARG_I32(1), 4)) RET(E_FAULT);
  put_u32(m.base + ARG_I32(0), 0);
  put_u32(m.base + ARG_I32(1), 0);
  RET(E_SUCCESS);
}

HOSTFN(h_ok10) {
  UNUSED; (void)args;
  wasm_trap_t *t = charge(caller, 10);
  if (t) return t;
  RET(E_SUCCESS);
}

HOSTFN(h_clock_res_get) {
  UNUSED;
  wasm_trap_t *t = charge(caller, 10);
  if (t) return t;
  mem_t m;
  if (ARG_I32(0) > 3) RET(E_INVAL);
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(1), 8)) RET(E_FAULT);
  put_u64(m.base + ARG_I32(1), 1000000000ULL);
  RET(E_SUCCESS);
}

HOSTFN(h_clock_time_get) {
  UNUSED;
  wasm_trap_t *t = charge(caller, 10);
  if (t) return t;
  mem_t m;
  if (ARG_I32(0) > 3) RET(E_INVAL);
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(2), 8)) RET(E_FAULT);
  put_u64(m.base + ARG_I32(2), H.turn * 1000000000ULL);
  RET(E_SUCCESS);
}

HOSTFN(h_fd_read) {
  UNUSED;
  wasm_trap_t *t = charge(caller, 10);
  if (t) return t;
  mem_t m;
  if (ARG_I32(0) != 0) RET(E_BADF);
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(3), 4)) RET(E_FAULT);
  put_u32(m.base + ARG_I32(3), 0); /* standard input is always at its end */
  RET(E_SUCCESS);
}

HOSTFN(h_fd_write) {
  UNUSED;
  uint32_t fd = ARG_I32(0), iovs = ARG_I32(1), n = ARG_I32(2), out = ARG_I32(3);
  if (fd != 1 && fd != 2) { wasm_trap_t *t = charge(caller, 10); if (t) return t; RET(E_BADF); }
  if (n > MAX_IOVS) { wasm_trap_t *t = charge(caller, 10); if (t) return t; RET(E_INVAL); }
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, iovs, (uint64_t)n * 8) || !in_bounds(&m, out, 4)) RET(E_FAULT);
  uint64_t bytes = 0;
  for (uint32_t k = 0; k < n; k++) {
    uint32_t p = get_u32(m.base + iovs + 8 * k), len = get_u32(m.base + iovs + 8 * k + 4);
    if (!in_bounds(&m, p, len)) RET(E_FAULT);
    bytes += len;
  }
  wasm_trap_t *t = charge(caller, 100u + bytes);
  if (t) return t;
  if (!guest_memory(caller, &m)) RET(E_FAULT);
  uint32_t total = 0;
  for (uint32_t k = 0; k < n; k++) {
    uint32_t p = get_u32(m.base + iovs + 8 * k), len = get_u32(m.base + iovs + 8 * k + 4);
    if (!in_bounds(&m, p, len)) RET(E_FAULT);
    log_bytes(m.base + p, len);
    total += len;
  }
  put_u32(m.base + out, total);
  RET(E_SUCCESS);
}

HOSTFN(h_fd_fdstat_get) {
  UNUSED;
  wasm_trap_t *t = charge(caller, 10);
  if (t) return t;
  uint32_t fd = ARG_I32(0);
  if (fd > 2) RET(E_BADF);
  mem_t m;
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(1), 24)) RET(E_FAULT);
  uint8_t *p = m.base + ARG_I32(1);
  memset(p, 0, 24);
  p[0] = 2; /* character device */
  put_u64(p + 8, fd == 0 ? 0x2 : 0x40);
  RET(E_SUCCESS);
}

HOSTFN(h_fd_std_only) {
  UNUSED;
  wasm_trap_t *t = charge(caller, 10);
  if (t) return t;
  RET(ARG_I32(0) <= 2 ? E_SUCCESS : E_BADF);
}

HOSTFN(h_fd_seekish) {
  UNUSED;
  wasm_trap_t *t = charge(caller, 10);
  if (t) return t;
  RET(ARG_I32(0) <= 2 ? E_SPIPE : E_BADF);
}

HOSTFN(h_fd_notsup) {
  UNUSED;
  wasm_trap_t *t = charge(caller, 10);
  if (t) return t;
  RET(ARG_I32(0) <= 2 ? E_NOTSUP : E_BADF);
}

HOSTFN(h_badf) {
  UNUSED; (void)args;
  wasm_trap_t *t = charge(caller, 10);
  if (t) return t;
  RET(E_BADF);
}

HOSTFN(h_notsup) {
  UNUSED; (void)args;
  wasm_trap_t *t = charge(caller, 10);
  if (t) return t;
  RET(E_NOTSUP);
}

static uint8_t stream_byte(void) {
  /* splitmix64 over a counter: a fixed stream for each seed */
  uint64_t z = (H.stream += 0x9E3779B97F4A7C15ULL);
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
  z ^= z >> 31;
  return (uint8_t)(z >> 56);
}

HOSTFN(h_random_get) {
  UNUSED;
  mem_t m;
  wasm_trap_t *t = charge(caller, ARG_I32(1));
  if (t) return t;
  if (!guest_memory(caller, &m) || !in_bounds(&m, ARG_I32(0), ARG_I32(1))) RET(E_FAULT);
  for (uint32_t k = 0; k < ARG_I32(1); k++) m.base[ARG_I32(0) + k] = stream_byte();
  RET(E_SUCCESS);
}

HOSTFN(h_proc_exit) {
  UNUSED; (void)caller; (void)args; (void)results;
  H.exited = true;
  return wasmtime_trap_new("exit", 4);
}

typedef struct {
  const char *module;
  const char *name;
  const char *params; /* i = i32, I = i64 */
  const char *results;
  wasmtime_func_callback_t fn;
} import_fn;

static const import_fn IMPORTS[] = {
    {"sk", "commit", "ii", "i", h_commit},
    {"sk", "fuel_left", "", "I", h_fuel_left},
    {"sk", "log", "ii", "", h_log},
    {"wasi_snapshot_preview1", "args_get", "ii", "i", h_ok10},
    {"wasi_snapshot_preview1", "args_sizes_get", "ii", "i", h_args_sizes_get},
    {"wasi_snapshot_preview1", "environ_get", "ii", "i", h_ok10},
    {"wasi_snapshot_preview1", "environ_sizes_get", "ii", "i", h_args_sizes_get},
    {"wasi_snapshot_preview1", "clock_res_get", "ii", "i", h_clock_res_get},
    {"wasi_snapshot_preview1", "clock_time_get", "iIi", "i", h_clock_time_get},
    {"wasi_snapshot_preview1", "fd_advise", "iIIi", "i", h_fd_notsup},
    {"wasi_snapshot_preview1", "fd_allocate", "iII", "i", h_fd_notsup},
    {"wasi_snapshot_preview1", "fd_close", "i", "i", h_fd_std_only},
    {"wasi_snapshot_preview1", "fd_datasync", "i", "i", h_fd_std_only},
    {"wasi_snapshot_preview1", "fd_fdstat_get", "ii", "i", h_fd_fdstat_get},
    {"wasi_snapshot_preview1", "fd_fdstat_set_flags", "ii", "i", h_fd_notsup},
    {"wasi_snapshot_preview1", "fd_fdstat_set_rights", "iII", "i", h_fd_notsup},
    {"wasi_snapshot_preview1", "fd_filestat_get", "ii", "i", h_fd_notsup},
    {"wasi_snapshot_preview1", "fd_filestat_set_size", "iI", "i", h_fd_notsup},
    {"wasi_snapshot_preview1", "fd_filestat_set_times", "iIIi", "i", h_fd_notsup},
    {"wasi_snapshot_preview1", "fd_pread", "iiiIi", "i", h_fd_seekish},
    {"wasi_snapshot_preview1", "fd_prestat_get", "ii", "i", h_badf},
    {"wasi_snapshot_preview1", "fd_prestat_dir_name", "iii", "i", h_badf},
    {"wasi_snapshot_preview1", "fd_pwrite", "iiiIi", "i", h_fd_seekish},
    {"wasi_snapshot_preview1", "fd_read", "iiii", "i", h_fd_read},
    {"wasi_snapshot_preview1", "fd_readdir", "iiiIi", "i", h_fd_notsup},
    {"wasi_snapshot_preview1", "fd_renumber", "ii", "i", h_fd_notsup},
    {"wasi_snapshot_preview1", "fd_seek", "iIii", "i", h_fd_seekish},
    {"wasi_snapshot_preview1", "fd_sync", "i", "i", h_fd_std_only},
    {"wasi_snapshot_preview1", "fd_tell", "ii", "i", h_fd_seekish},
    {"wasi_snapshot_preview1", "fd_write", "iiii", "i", h_fd_write},
    {"wasi_snapshot_preview1", "path_create_directory", "iii", "i", h_badf},
    {"wasi_snapshot_preview1", "path_filestat_get", "iiiii", "i", h_badf},
    {"wasi_snapshot_preview1", "path_filestat_set_times", "iiiiIIi", "i", h_badf},
    {"wasi_snapshot_preview1", "path_link", "iiiiiii", "i", h_badf},
    {"wasi_snapshot_preview1", "path_open", "iiiiiIIii", "i", h_badf},
    {"wasi_snapshot_preview1", "path_readlink", "iiiiii", "i", h_badf},
    {"wasi_snapshot_preview1", "path_remove_directory", "iii", "i", h_badf},
    {"wasi_snapshot_preview1", "path_rename", "iiiiii", "i", h_badf},
    {"wasi_snapshot_preview1", "path_symlink", "iiiii", "i", h_badf},
    {"wasi_snapshot_preview1", "path_unlink_file", "iii", "i", h_badf},
    {"wasi_snapshot_preview1", "poll_oneoff", "iiii", "i", h_notsup},
    {"wasi_snapshot_preview1", "proc_exit", "i", "", h_proc_exit},
    {"wasi_snapshot_preview1", "proc_raise", "i", "i", h_notsup},
    {"wasi_snapshot_preview1", "random_get", "ii", "i", h_random_get},
    {"wasi_snapshot_preview1", "sched_yield", "", "i", h_ok10},
    {"wasi_snapshot_preview1", "sock_accept", "iii", "i", h_badf},
    {"wasi_snapshot_preview1", "sock_recv", "iiiiii", "i", h_badf},
    {"wasi_snapshot_preview1", "sock_send", "iiiii", "i", h_badf},
    {"wasi_snapshot_preview1", "sock_shutdown", "ii", "i", h_badf},
};

static wasm_functype_t *functype(const char *params, const char *results) {
  size_t np = strlen(params), nr = strlen(results);
  wasm_valtype_vec_t ps, rs;
  wasm_valtype_vec_new_uninitialized(&ps, np);
  for (size_t k = 0; k < np; k++) ps.data[k] = wasm_valtype_new(params[k] == 'I' ? WASM_I64 : WASM_I32);
  wasm_valtype_vec_new_uninitialized(&rs, nr);
  for (size_t k = 0; k < nr; k++) rs.data[k] = wasm_valtype_new(results[k] == 'I' ? WASM_I64 : WASM_I32);
  return wasm_functype_new(&ps, &rs);
}

static void message(const char *prefix, wasmtime_error_t *e, wasm_trap_t *trap) {
  wasm_name_t msg;
  if (e) {
    wasmtime_error_message(e, &msg);
    fprintf(stderr, "seat-host: %s: %.*s\n", prefix, (int)msg.size, msg.data);
    wasm_byte_vec_delete(&msg);
    wasmtime_error_delete(e);
  } else if (trap) {
    wasm_trap_message(trap, &msg);
    fprintf(stderr, "seat-host: %s: %.*s\n", prefix, (int)msg.size, msg.data);
    wasm_byte_vec_delete(&msg);
  }
}

static uint8_t *read_file(const char *path, size_t limit, size_t *len) {
  FILE *f = fopen(path, "rb");
  if (!f) return NULL;
  size_t cap = 1 << 16, n = 0;
  uint8_t *d = malloc(cap);
  for (;;) {
    if (n == cap) {
      if (cap > limit) break;
      cap *= 2;
      d = realloc(d, cap);
      if (!d) { fclose(f); return NULL; }
    }
    size_t r = fread(d + n, 1, cap - n, f);
    n += r;
    if (r == 0) break;
  }
  fclose(f);
  if (n > limit) { free(d); return NULL; }
  *len = n;
  return d;
}

/* The one engine configuration, used to compile and to run, so a compiled module always loads. */
static wasm_engine_t *new_engine(void) {
  wasm_config_t *config = wasm_config_new();
  wasmtime_config_consume_fuel_set(config, true);
  wasmtime_config_epoch_interruption_set(config, true);
  wasmtime_config_cranelift_nan_canonicalization_set(config, true);
  wasmtime_config_wasm_threads_set(config, false);
#ifdef WASMTIME_FEATURE_GC
  wasmtime_config_wasm_gc_set(config, false);
  wasmtime_config_wasm_function_references_set(config, false);
  wasmtime_config_wasm_exceptions_set(config, false);
#endif
  wasmtime_config_wasm_relaxed_simd_set(config, false);
  wasmtime_config_wasm_memory64_set(config, false);
  wasmtime_config_max_wasm_stack_set(config, WASM_STACK);
#ifdef WASMTIME_FEATURE_ASYNC
  wasmtime_config_async_stack_size_set(config, WASM_STACK + (1u << 20));
#endif
  wasm_engine_t *engine = wasm_engine_new_with_config(config);
  if (!engine) fprintf(stderr, "seat-host: the engine settings were refused\n");
  return engine;
}

/* Whether the module exports memory, sk_alloc(i32)->i32, sk_init(i32,i32) and sk_turn(i32,i32). */
static bool has_exports(const wasmtime_module_t *module) {
  static const char *needed[] = {"sk_alloc", "sk_init", "sk_turn"};
  wasm_exporttype_vec_t exports;
  wasmtime_module_exports(module, &exports);
  int found = 0;
  bool memory = false;
  for (size_t k = 0; k < exports.size; k++) {
    const wasm_name_t *name = wasm_exporttype_name(exports.data[k]);
    const wasm_externtype_t *ty = wasm_exporttype_type(exports.data[k]);
    if (name->size == 6 && !memcmp(name->data, "memory", 6) && wasm_externtype_kind(ty) == WASM_EXTERN_MEMORY)
      memory = true;
    for (int j = 0; j < 3; j++) {
      if (name->size != strlen(needed[j]) || memcmp(name->data, needed[j], name->size)) continue;
      const wasm_functype_t *ft = wasm_externtype_as_functype_const(ty);
      if (!ft) continue;
      const wasm_valtype_vec_t *ps = wasm_functype_params(ft), *rs = wasm_functype_results(ft);
      bool ok = j == 0 ? (ps->size == 1 && rs->size == 1 && wasm_valtype_kind(ps->data[0]) == WASM_I32 &&
                          wasm_valtype_kind(rs->data[0]) == WASM_I32)
                       : (ps->size == 2 && rs->size == 0 && wasm_valtype_kind(ps->data[0]) == WASM_I32 &&
                          wasm_valtype_kind(ps->data[1]) == WASM_I32);
      if (ok) found |= 1 << j;
    }
  }
  wasm_exporttype_vec_delete(&exports);
  if (found != 7 || !memory) {
    fprintf(stderr, "seat-host: the module must export memory, sk_alloc(i32)->i32, sk_init(i32,i32) and "
                    "sk_turn(i32,i32)\n");
    return false;
  }
  return true;
}

/* Loads the module once: compile it (or load it compiled), check its exports, and link the
 * allowed imports. */
static bool load(const char *path, bool precompiled) {
  H.engine = new_engine();
  if (!H.engine) return false;
  wasmtime_error_t *e;
  if (precompiled) {
    e = wasmtime_module_deserialize_file(H.engine, path, &H.module);
    if (e) {
      /* the compiled module was written by `--compile` on this machine: not loading it is a
       * fault of the machine, never of the module */
      message("the compiled module cannot be loaded", e, NULL);
      exit(4);
    }
  } else {
    size_t len = 0;
    uint8_t *bytes = read_file(path, MODULE_LIMIT, &len);
    if (!bytes) {
      fprintf(stderr, "seat-host: cannot read %s, or it is larger than %u bytes\n", path, MODULE_LIMIT);
      return false;
    }
    e = wasmtime_module_new(H.engine, bytes, len, &H.module);
    free(bytes);
    if (e) {
      message("the module does not compile", e, NULL);
      return false;
    }
  }
  if (!has_exports(H.module)) return false;
  H.linker = wasmtime_linker_new(H.engine);
  for (size_t k = 0; k < sizeof IMPORTS / sizeof IMPORTS[0]; k++) {
    wasm_functype_t *ty = functype(IMPORTS[k].params, IMPORTS[k].results);
    e = wasmtime_linker_define_func(H.linker, IMPORTS[k].module, strlen(IMPORTS[k].module), IMPORTS[k].name,
                                    strlen(IMPORTS[k].name), ty, IMPORTS[k].fn, NULL, NULL);
    wasm_functype_delete(ty);
    if (e) {
      message("define", e, NULL);
      return false;
    }
  }
  return true;
}

static void drop_instance(void) {
  if (H.store) wasmtime_store_delete(H.store);
  H.store = NULL;
}

/* Calls a function of the live instance; returns the status word. */
static const char *call(const char *name, wasmtime_val_t *args, size_t nargs, wasmtime_val_t *results,
                        size_t nresults) {
  wasmtime_context_t *cx = wasmtime_store_context(H.store);
  wasmtime_extern_t f;
  if (!wasmtime_instance_export_get(cx, &H.instance, name, strlen(name), &f) || f.kind != WASMTIME_EXTERN_FUNC)
    return "trapped";
  wasm_trap_t *trap = NULL;
  wasmtime_context_set_epoch_deadline(cx, 1);
  wasmtime_error_t *e = wasmtime_func_call(cx, &f.of.func, args, nargs, results, nresults, &trap);
  if (!e && !trap) return "ok";
  const char *status = "trapped";
  if (H.fuel_trap) status = "out-of-fuel";
  if (trap) {
    wasmtime_trap_code_t code;
    if (wasmtime_trap_code(trap, &code) && code == WASMTIME_TRAP_CODE_OUT_OF_FUEL) status = "out-of-fuel";
    if (wasmtime_trap_code(trap, &code) && code == WASMTIME_TRAP_CODE_INTERRUPT) status = "wall-limit";
    if (!H.exited && strcmp(status, "trapped") == 0) message(name, NULL, trap);
    wasm_trap_delete(trap);
  }
  if (e) {
    if (strcmp(status, "trapped") == 0 && !H.exited) message(name, e, NULL);
    else wasmtime_error_delete(e);
  }
  return status;
}

/* Copies the input into guest memory through sk_alloc and calls `entry` with it. */
static const char *deliver(const char *entry, const uint8_t *input, uint32_t len) {
  wasmtime_val_t a[2], r[1];
  a[0].kind = WASMTIME_I32;
  a[0].of.i32 = (int32_t)len;
  const char *st = call("sk_alloc", a, 1, r, 1);
  if (strcmp(st, "ok")) return st;
  uint32_t ptr = (uint32_t)r[0].of.i32;
  wasmtime_context_t *cx = wasmtime_store_context(H.store);
  wasmtime_extern_t mem;
  if (!wasmtime_instance_export_get(cx, &H.instance, "memory", 6, &mem) || mem.kind != WASMTIME_EXTERN_MEMORY)
    return "trapped";
  uint8_t *base = wasmtime_memory_data(cx, &mem.of.memory);
  size_t size = wasmtime_memory_data_size(cx, &mem.of.memory);
  if ((uint64_t)ptr + len > size) {
    fprintf(stderr, "seat-host: sk_alloc returned a buffer outside memory\n");
    return "trapped";
  }
  memcpy(base + ptr, input, len);
  a[0].of.i32 = (int32_t)ptr;
  a[1].kind = WASMTIME_I32;
  a[1].of.i32 = (int32_t)len;
  return call(entry, a, 2, NULL, 0);
}

/* A fresh instance with `fuel` set before instantiation, so start functions and _initialize are
 * paid from the init budget. */
static const char *start_instance(uint64_t fuel) {
  drop_instance();
  H.store = wasmtime_store_new(H.engine, NULL, NULL);
  wasmtime_store_limiter(H.store, (int64_t)H.memory_bytes, TABLE_ELEMENTS, 1, 2, 1);
  wasmtime_context_t *cx = wasmtime_store_context(H.store);
  wasmtime_error_t *fe = wasmtime_context_set_fuel(cx, fuel);
  if (fe) {
    message("fuel", fe, NULL);
    exit(2);
  }
  wasm_trap_t *trap = NULL;
  wasmtime_context_set_epoch_deadline(cx, 1);
  wasmtime_error_t *e = wasmtime_linker_instantiate(H.linker, cx, H.module, &H.instance, &trap);
  if (e) {
    /* an import outside the allowed list, or a memory or table larger than the limits */
    message("the module cannot be instantiated here", e, NULL);
    H.loaded = false;
    drop_instance();
    return "not-loaded";
  }
  if (trap) {
    const char *st = "trapped";
    wasmtime_trap_code_t code;
    if (wasmtime_trap_code(trap, &code) && code == WASMTIME_TRAP_CODE_OUT_OF_FUEL) st = "out-of-fuel";
    if (wasmtime_trap_code(trap, &code) && code == WASMTIME_TRAP_CODE_INTERRUPT) st = "wall-limit";
    wasm_trap_delete(trap);
    drop_instance();
    return st;
  }
  wasmtime_extern_t init;
  if (wasmtime_instance_export_get(cx, &H.instance, "_initialize", 11, &init) && init.kind == WASMTIME_EXTERN_FUNC)
    return call("_initialize", NULL, 0, NULL, 0);
  return "ok";
}

static bool read_exact(uint8_t *p, size_t n) {
  while (n) {
    size_t r = fread(p, 1, n, stdin);
    if (r == 0) return false;
    p += r;
    n -= r;
  }
  return true;
}

static uint64_t fuel_left(void) {
  if (!H.store) return 0;
  uint64_t left = 0;
  wasmtime_error_t *e = wasmtime_context_get_fuel(wasmtime_store_context(H.store), &left);
  if (e) { wasmtime_error_delete(e); return 0; }
  return left;
}

static void reply(const char *status, uint64_t used, uint64_t wall_us) {
  if (strcmp(status, "ok") != 0) drop_instance();
  printf("done %s %" PRIu64 " %" PRIu64 " %" PRId64 "\n", status, used, wall_us, H.commit_len);
  if (H.commit_len > 0) fwrite(H.commit, 1, (size_t)H.commit_len, stdout);
  fflush(stdout);
}

/* --compile: compile MODULE.wasm once, check its exports and write the compiled module to `out`. */
static int compile_to(const char *path, const char *out) {
  wasm_engine_t *engine = new_engine();
  if (!engine) return 2;
  size_t len = 0;
  uint8_t *bytes = read_file(path, MODULE_LIMIT, &len);
  if (!bytes) {
    fprintf(stderr, "seat-host: cannot read %s, or it is larger than %u bytes\n", path, MODULE_LIMIT);
    return 1;
  }
  wasmtime_module_t *module = NULL;
  wasmtime_error_t *e = wasmtime_module_new(engine, bytes, len, &module);
  free(bytes);
  if (e) {
    message("the module does not compile", e, NULL);
    return 1;
  }
  if (!has_exports(module)) return 1;
  wasm_byte_vec_t blob;
  e = wasmtime_module_serialize(module, &blob);
  if (e) {
    message("the compiled module cannot be written", e, NULL);
    return 2;
  }
  FILE *f = fopen(out, "wbx");
  bool ok = f && fwrite(blob.data, 1, blob.size, f) == blob.size;
  if (f && fclose(f) != 0) ok = false;
  wasm_byte_vec_delete(&blob);
  if (!ok) {
    fprintf(stderr, "seat-host: cannot write %s\n", out);
    return 2;
  }
  return 0;
}

static int usage(void) {
  fprintf(stderr, "usage: seat-host [--memory-mib M] [--seed N] [--precompiled] MODULE\n"
                  "       seat-host --compile OUT MODULE.wasm\n");
  return 2;
}

int main(int argc, char **argv) {
  const char *path = NULL, *compile_out = NULL;
  uint64_t seed = 0, mib = 256;
  bool precompiled = false;
  for (int k = 1; k < argc; k++) {
    if (!strcmp(argv[k], "--memory-mib") && k + 1 < argc) mib = strtoull(argv[++k], NULL, 10);
    else if (!strcmp(argv[k], "--seed") && k + 1 < argc) seed = strtoull(argv[++k], NULL, 10);
    else if (!strcmp(argv[k], "--compile") && k + 1 < argc) compile_out = argv[++k];
    else if (!strcmp(argv[k], "--precompiled")) precompiled = true;
    else if (argv[k][0] != '-' && !path) path = argv[k];
    else return usage();
  }
  if (!path || mib == 0 || mib > 4096) return usage();
  if (compile_out) return compile_to(path, compile_out);
  H.memory_bytes = mib << 20;
  H.stream = seed;
  H.commit = malloc(COMMIT_LIMIT);
  uint8_t *input = malloc(INPUT_LIMIT);
  if (!H.commit || !input) return 2;
  H.loaded = load(path, precompiled);
  pthread_t guard;
  if (H.engine && pthread_create(&guard, NULL, watchdog, NULL) != 0) {
    fprintf(stderr, "seat-host: cannot start the wall-time guard\n");
    return 2;
  }
  /* loaded or not, the host now answers calls */
  printf("ready\n");
  fflush(stdout);

  char line[256];
  while (fgets(line, sizeof line, stdin)) {
    char cmd[16];
    unsigned long long turn, fuel, len, limit_ms;
    if (sscanf(line, "%15s %llu %llu %llu %llu", cmd, &turn, &fuel, &len, &limit_ms) != 5 || len > INPUT_LIMIT ||
        limit_ms == 0 || limit_ms > CALL_LIMIT_MS_MAX) {
      fprintf(stderr, "seat-host: bad command line\n");
      return 2;
    }
    if (!read_exact(input, len)) return 2;
    H.turn = turn;
    H.commit_len = -1;
    H.fuel_trap = false;
    H.exited = false;
    bool init = !strcmp(cmd, "init");
    if (!init && strcmp(cmd, "turn")) {
      fprintf(stderr, "seat-host: unknown command %s\n", cmd);
      return 2;
    }
    if (!H.loaded) {
      reply("not-loaded", 0, 0);
      continue;
    }
    if (!init && !H.store) {
      reply("no-instance", 0, 0);
      continue;
    }
    const char *st;
    uint64_t t0 = now_us();
    arm(limit_ms);
    if (init) {
      st = start_instance(fuel);
      if (!strcmp(st, "ok")) st = deliver("sk_init", input, (uint32_t)len);
    } else {
      wasmtime_error_t *e = wasmtime_context_set_fuel(wasmtime_store_context(H.store), fuel);
      if (e) { disarm(); message("fuel", e, NULL); return 2; }
      st = deliver("sk_turn", input, (uint32_t)len);
    }
    bool fired = disarm();
    uint64_t wall = now_us() - t0;
    /* an interrupt that landed in a start function or _initialize, or after the module's own
     * trap handler ran, is still the wall-time limit */
    if (fired && strcmp(st, "ok") != 0) st = "wall-limit";
    uint64_t left = H.fuel_trap || !strcmp(st, "out-of-fuel") ? 0 : fuel_left();
    reply(st, fuel - left, wall);
  }
  return 0;
}
