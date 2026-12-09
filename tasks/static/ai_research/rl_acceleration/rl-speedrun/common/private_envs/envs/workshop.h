// Two action heads: where to move, and which tool to use. Two items lie on a grid, each of one of
// N_KINDS kinds. Using the tool that matches the item under the agent processes it (+1); a wrong tool
// spoils it (-1); a tool used on an empty cell costs a little. A used item is replaced at a random cell.
// An episode ends after `n_items` items are used or `max_steps` steps.
// metric: right items / n_items.
#include "../core.h"

#define N_KINDS          3
#define N_ITEMS          2
#ifndef N_DISC_CHOICES_0
#define N_DISC_CHOICES_0 5            // stay, left, right, up, down
#endif
#ifndef N_DISC_CHOICES_1
#define N_DISC_CHOICES_1 (N_KINDS + 1)  // no tool, tool 1..N_KINDS
#endif
#define N_CONT_ACTS      0
#define N_AGENTS_PER_ENV 1
#define N_RANDS          4
#ifndef N_RAW_OBS
#define N_RAW_OBS        (3 + N_ITEMS * (2 + N_KINDS))
#endif

typedef struct { i32 size, n_items, max_steps; f32 idle_cost; } EnvConfig;
typedef struct { i8 x, y, kind; } Item;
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
    if (tool) {
        i32 hit = -1;
        for (i32 i = 0; i < N_ITEMS; i++) if (o->item[i].x == o->x && o->item[i].y == o->y) hit = i;
        if (hit < 0) reward[0] = -config->idle_cost;
        else {
            i32 right = tool == o->item[hit].kind + 1;
            reward[0] = right ? 1.f : -1.f;
            ram->right += right;
            ram->used++;
            place(config, o, hit, rand[0], rand[1]);
        }
    }
    o->step++;
    done[0] = ram->used >= config->n_items || o->step >= config->max_steps;
    metrics[0] = done[0] ? (f32)ram->right / config->n_items : NAN;  // right share
    if (done[0]) env_reset(config, ram, rand);
}

static inline void env_ram_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, f32 *obs) {
    obs[0] = o->x;
    obs[1] = o->y;
    obs[2] = o->step;
    for (i32 i = 0; i < N_ITEMS; i++) {
        f32 *q = obs + 3 + i * (2 + N_KINDS);
        q[0] = o->item[i].x - o->x;
        q[1] = o->item[i].y - o->y;
        for (i32 k = 0; k < N_KINDS; k++) q[2 + k] = o->item[i].kind == k;
    }
}

static inline void env_render(EnvConfig *config, EnvRam *ram) {
    EnvObsRam *o = &ram->obs;
    for (i32 y = 0; y < config->size; y++) {
        for (i32 x = 0; x < config->size; x++) {
            char c = x == o->x && y == o->y ? '@' : '.';
            for (i32 i = 0; i < N_ITEMS; i++) if (o->item[i].x == x && o->item[i].y == y) c = 'a' + o->item[i].kind;
            printf("%c", c);
        }
        printf("\n");
    }
    printf("used %d right %d\n", ram->used, ram->right);
}
