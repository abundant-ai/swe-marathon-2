// A vector of one environment's instances on CPU threads, for rlspeed.env (ctypes).
// Built by rlspeed.env.build with -DENV_HEADER='"<name>.h"'. Compiled as C++17, as PufferLib compiles
// its environments: <math.h> functions called on floats then take their float overloads.
//
// Seeding: instance n starts with rng = mix32(seed * 0x100000001 + n), where mix32 is the
// splitmix64 finaliser truncated to 32 bits; environments draw every random number from their
// own rng. Instances are created in order until total_agents agents exist; agent slots are
// numbered instance by instance.
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include ENV_HEADER

static const int act_sizes[] = ACT_SIZES;

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    Env* envs;
    int num_envs, total_agents, threads;
    obs_t* obs;
    float* actions;
    float* rewards;
    float* terminals;
    unsigned char* mask;
    Log* first;                 // each instance's log when its first episode finished
    unsigned char* first_done;
    int n_first;
} Vec;

int shim_obs_size(void) { return OBS_SIZE; }
int shim_num_atns(void) { return NUM_ATNS; }
int shim_obs_bytes(void) { return (int)sizeof(obs_t); }
int shim_act_size(int i) { return act_sizes[i]; }

uint32_t shim_mix32(uint64_t x) {
    x += 0x9E3779B97F4A7C15ull;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ull;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBull;
    return (uint32_t)(x ^ (x >> 31));
}

// kwargs: "key=value\n..." from the [env] section.
static void parse_kwargs(Dict* d, const char* kw) {
    char* s = strdup(kw);
    for (char* line = strtok(s, "\n"); line; line = strtok(NULL, "\n")) {
        char* eq = strchr(line, '=');
        if (!eq) continue;
        *eq = 0;
        dict_set(d, line, atof(eq + 1));
    }
    free(s);
}

void* shim_create(int total_agents, const char* kwargs, uint64_t seed, int threads) {
    Vec* v = (Vec*)calloc(1, sizeof(Vec));
    Dict* d = (Dict*)calloc(1, sizeof(Dict));
    parse_kwargs(d, kwargs);
    int n = 0, made = 0;
#ifdef MY_VEC_INIT
    // Environments that build their instances together (shared level sets).
    Dict* vk = (Dict*)calloc(1, sizeof(Dict));
    dict_set(vk, "total_agents", total_agents);
    dict_set(vk, "num_buffers", 1);
    int starts[1] = {0}, counts[1] = {0};
    v->envs = my_vec_init(&n, starts, counts, vk, d);
    for (int i = 0; i < n; i++) {
        v->envs[i].rng = shim_mix32(seed * 0x100000001ull + (uint64_t)i);
        made += v->envs[i].num_agents;
    }
#else
    v->envs = (Env*)calloc(total_agents, sizeof(Env));
    while (made < total_agents) {
        v->envs[n].rng = shim_mix32(seed * 0x100000001ull + (uint64_t)n);
        puf_init(&v->envs[n], d);
        made += v->envs[n].num_agents;
        n++;
    }
#endif
    v->num_envs = n;
    v->total_agents = made;
    v->first = (Log*)calloc(n, sizeof(Log));
    v->first_done = (unsigned char*)calloc(n, 1);
    v->threads = threads;
    v->obs = (obs_t*)calloc((size_t)made * OBS_SIZE, sizeof(obs_t));
    v->actions = (float*)calloc((size_t)made * NUM_ATNS, sizeof(float));
    v->rewards = (float*)calloc(made, sizeof(float));
    v->terminals = (float*)calloc(made, sizeof(float));
    int mask = 0;
    for (int i = 0; i < NUM_ATNS; i++) mask += act_sizes[i];
    v->mask = (unsigned char*)malloc((size_t)made * mask);
    memset(v->mask, 1, (size_t)made * mask);
    int phys = 0;
    for (int e = 0; e < n; e++) {
        for (int s = 0; s < v->envs[e].num_agents; s++, phys++) {
            Agent* a = &v->envs[e].agents[s];
            a->observations = v->obs + (size_t)phys * OBS_SIZE;
            a->actions = v->actions + (size_t)phys * NUM_ATNS;
            a->rewards = v->rewards + phys;
            a->terminals = v->terminals + phys;
            a->action_mask = v->mask + (size_t)phys * mask;
        }
    }
    return v;
}

int shim_total_agents(Vec* v) { return v->total_agents; }
int shim_num_envs(Vec* v) { return v->num_envs; }
obs_t* shim_obs(Vec* v) { return v->obs; }
float* shim_actions(Vec* v) { return v->actions; }
float* shim_rewards(Vec* v) { return v->rewards; }
float* shim_terminals(Vec* v) { return v->terminals; }
unsigned char* shim_mask(Vec* v) { return v->mask; }

void shim_reset(Vec* v) {
    #pragma omp parallel for schedule(static) num_threads(v->threads)
    for (int i = 0; i < v->num_envs; i++) puf_reset(&v->envs[i]);
}

// One step of every instance: rewards and terminals are cleared, then each instance steps with
// the actions in its agents' slots.
void shim_step(Vec* v) {
    memset(v->rewards, 0, v->total_agents * sizeof(float));
    memset(v->terminals, 0, v->total_agents * sizeof(float));
    #pragma omp parallel for schedule(static) num_threads(v->threads)
    for (int i = 0; i < v->num_envs; i++) puf_step(&v->envs[i]);
}

static int shim_report(Log* total, char* keys, float* vals, int n) {
    Dict* out = (Dict*)calloc(1, sizeof(Dict));
    puf_log(total, out);
    int k = 0;
    for (; k < out->size && k < n; k++) {
        strncpy(keys + 64 * k, out->items[k].key, 63);
        vals[k] = (float)out->items[k].value;
    }
    free(out);
    return k;
}

static void shim_add_log(Log* total, Log* src) {
    float* s = (float*)src;
    float* d = (float*)total;
    for (int j = 0; j < (int)(sizeof(Log) / sizeof(float)); j++) d[j] += s[j];
}

// Sum of the instances' logs, as puf_log reports it; fills keys (64 bytes each) and values
// (at most n), returns the count; clears the logs if clear.
int shim_log(Vec* v, char* keys, float* vals, int n, int clear) {
    Log total;
    memset(&total, 0, sizeof(Log));
    for (int i = 0; i < v->num_envs; i++) {
        shim_add_log(&total, &v->envs[i].log);
        if (clear) memset(&v->envs[i].log, 0, sizeof(Log));
    }
    return shim_report(&total, keys, vals, n);
}

// For evaluation, after each step: keeps each instance's log as it stands when its first
// episode has finished (log.n > 0; the logs are cleared before the first step). Returns how
// many instances have finished one.
int shim_track_first(Vec* v) {
    for (int i = 0; i < v->num_envs; i++) {
        if (!v->first_done[i] && v->envs[i].log.n > 0) {
            v->first[i] = v->envs[i].log;
            v->first_done[i] = 1;
            v->n_first++;
        }
    }
    return v->n_first;
}

// The sum of the kept first-episode logs, reported as shim_log does.
int shim_log_first(Vec* v, char* keys, float* vals, int n) {
    Log total;
    memset(&total, 0, sizeof(Log));
    for (int i = 0; i < v->num_envs; i++) if (v->first_done[i]) shim_add_log(&total, &v->first[i]);
    return shim_report(&total, keys, vals, n);
}

#ifdef __cplusplus
}  // extern "C"
#endif
