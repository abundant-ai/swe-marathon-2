// Two action heads: where to move, and which tool to use. N_ITEMS items lie on a grid, each of one of
// N_KINDS kinds. An item is finished in two stages; each (kind, stage) needs one tool, fixed for a run by
// the recipe (EnvConfig) and never shown. The right tool advances the item (+0.5, +1 when finished); a
// wrong tool sends it back to its first stage (-0.2); a tool used on an empty cell costs a little. Items
// expire after `ttl` steps. A finished or expired item is replaced at a random cell. An episode ends after
// `n_items` items are finished or expired, or after `max_steps` steps.
// metric: finished items / n_items.
#include "../core.h"

#define N_KINDS          4
#define N_TOOLS          4
#define N_ITEMS          3
#ifndef N_DISC_CHOICES_0
#define N_DISC_CHOICES_0 5              // stay, left, right, up, down
#endif
#ifndef N_DISC_CHOICES_1
#define N_DISC_CHOICES_1 (N_TOOLS + 1)  // no tool, tool 1..N_TOOLS
#endif
#define N_CONT_ACTS      0
#define N_AGENTS_PER_ENV 1
#define N_RANDS          (2 * N_ITEMS)
#ifndef N_RAW_OBS
#define N_RAW_OBS        (3 + N_ITEMS * (4 + N_KINDS))
#endif

typedef struct { i32 size, n_items, max_steps, ttl; f32 idle_cost; i8 recipe[2 * N_KINDS]; } EnvConfig;
typedef struct { i8 x, y, kind, stage; i16 ttl; } Item;
typedef struct { i8 x, y; i16 step; Item item[N_ITEMS]; i8 pad[2]; } EnvObsRam;  // ram sizes: multiples of 4
typedef struct { EnvObsRam obs; i16 used, right; } EnvRam;
#define N_RAM_OBS_BYTES ((i32)sizeof(EnvObsRam))
#define N_RAM_BYTES     ((i32)sizeof(EnvRam))

static inline void place(EnvConfig *config, EnvObsRam *o, i32 i, f32 r_cell, f32 r_kind) {
    i32 n = config->size * config->size, cell = mini((i32)(r_cell * n), n - 1);
    for (i32 k = 0; k < n; k++) {  // the first cell from a random one that holds no item and no agent
        i32 c = (cell + k) % n, x = c % config->size, y = c / config->size, taken = x == o->x && y == o->y;
        for (i32 j = 0; j < N_ITEMS; j++) taken |= j != i && o->item[j].x == x && o->item[j].y == y;
        if (!taken) { cell = c; break; }
    }
    o->item[i].x = cell % config->size;
    o->item[i].y = cell / config->size;
    o->item[i].kind = mini((i32)(r_kind * N_KINDS), N_KINDS - 1);
    o->item[i].stage = 0;
    o->item[i].ttl = config->ttl;
}

static inline void env_reset(EnvConfig *config, EnvRam *ram, f32 *rand) {
    EnvObsRam *o = &ram->obs;
    o->x = o->y = config->size / 2;
    o->step = 0;
    for (i32 i = 0; i < N_ITEMS; i++) o->item[i].x = o->item[i].y = -1;
    for (i32 i = 0; i < N_ITEMS; i++) place(config, o, i, rand[2 * i], rand[2 * i + 1]);
    ram->used = ram->right = 0;
}

static inline void
env_step(EnvConfig *config, EnvRam *ram, f32 *act, f32 *rand, f32 *reward, i8 *done, f32 *metrics) {
    EnvObsRam *o = &ram->obs;
    i32 a = (i32)act[0], tool = (i32)act[1];
    o->x = clampi(o->x + (a == 2) - (a == 1), 0, config->size - 1);
    o->y = clampi(o->y + (a == 4) - (a == 3), 0, config->size - 1);
    reward[0] = 0.f;
    i32 gone[N_ITEMS];
    for (i32 i = 0; i < N_ITEMS; i++) gone[i] = 0;
    if (tool) {
        i32 hit = -1;
        for (i32 i = 0; i < N_ITEMS; i++) if (o->item[i].x == o->x && o->item[i].y == o->y) hit = i;
        if (hit < 0) reward[0] = -config->idle_cost;
        else {
            Item *it = &o->item[hit];
            if (tool == config->recipe[2 * it->kind + it->stage]) {
                it->stage++;
                reward[0] = it->stage == 2 ? 1.f : .5f;
                if (it->stage == 2) { ram->right++; gone[hit] = 1; }
            } else {  // a wrong tool undoes the item's progress
                reward[0] = -.2f;
                it->stage = 0;
            }
        }
    }
    for (i32 i = 0; i < N_ITEMS; i++) {
        if (!gone[i] && --o->item[i].ttl <= 0) gone[i] = 1;
        if (gone[i]) { ram->used++; place(config, o, i, rand[2 * i], rand[2 * i + 1]); }
    }
    o->step++;
    done[0] = ram->used >= config->n_items || o->step >= config->max_steps;
    metrics[0] = done[0] ? (f32)ram->right / config->n_items : NAN;  // finished share
    if (done[0]) env_reset(config, ram, rand);
}

static inline void env_ram_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, f32 *obs) {
    obs[0] = o->x;
    obs[1] = o->y;
    obs[2] = o->step;
    for (i32 i = 0; i < N_ITEMS; i++) {
        f32 *q = obs + 3 + i * (4 + N_KINDS);
        q[0] = o->item[i].x - o->x;
        q[1] = o->item[i].y - o->y;
        q[2] = o->item[i].stage;
        q[3] = o->item[i].ttl;
        for (i32 k = 0; k < N_KINDS; k++) q[4 + k] = o->item[i].kind == k;
    }
}

static inline void env_render(EnvConfig *config, EnvRam *ram) {
    EnvObsRam *o = &ram->obs;
    for (i32 y = 0; y < config->size; y++) {
        for (i32 x = 0; x < config->size; x++) {
            char c = x == o->x && y == o->y ? '@' : '.';
            for (i32 i = 0; i < N_ITEMS; i++)
                if (o->item[i].x == x && o->item[i].y == y) c = (o->item[i].stage ? 'A' : 'a') + o->item[i].kind;
            printf("%c", c);
        }
        printf("\n");
    }
    printf("used %d right %d\n", ram->used, ram->right);
}
