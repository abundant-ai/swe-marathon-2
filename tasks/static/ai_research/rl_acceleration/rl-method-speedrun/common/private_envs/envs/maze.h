// A maze with a hidden exit. The walls and the exit are fixed for a run (EnvConfig); each episode starts
// on a random open cell. The agent sees its position, the step count and the four walls around it, never
// the exit. The only reward is +1 at the exit.
#include "../core.h"

#ifndef N_DISC_CHOICES_0
#define N_DISC_CHOICES_0 5  // stay, left, right, up, down
#endif
#ifndef N_DISC_CHOICES_1
#define N_DISC_CHOICES_1 0
#endif
#define N_CONT_ACTS      0
#define N_AGENTS_PER_ENV 1
#define N_RANDS          1
#ifndef N_RAW_OBS
#define N_RAW_OBS        7
#endif
#define MAZE_MAX         32

typedef struct { i32 size, exit_x, exit_y, max_steps; u32 walls[MAZE_MAX]; } EnvConfig;  // walls: bit x of row y
typedef struct { i8 x, y; i16 step; } EnvObsRam;
typedef struct { EnvObsRam obs; } EnvRam;
#define N_RAM_OBS_BYTES ((i32)sizeof(EnvObsRam))
#define N_RAM_BYTES     ((i32)sizeof(EnvRam))

static inline i32 maze_open(EnvConfig *config, i32 x, i32 y) {
    if (x < 0 || y < 0 || x >= config->size || y >= config->size) return 0;
    return !((config->walls[y] >> x) & 1u);
}

static inline void env_reset(EnvConfig *config, EnvRam *ram, f32 *rand) {
    i32 n = config->size * config->size;
    i32 cell = mini((i32)(rand[0] * n), n - 1);
    for (i32 k = 0; k < n; k++) {  // the first open cell from a random one, never the exit
        i32 c = (cell + k) % n, x = c % config->size, y = c / config->size;
        if (maze_open(config, x, y) && !(x == config->exit_x && y == config->exit_y)) { cell = c; break; }
    }
    ram->obs.x = cell % config->size;
    ram->obs.y = cell / config->size;
    ram->obs.step = 0;
}

static inline void
env_step(EnvConfig *config, EnvRam *ram, f32 *act, f32 *rand, f32 *reward, i8 *done, f32 *metrics) {
    EnvObsRam *o = &ram->obs;
    i32 a = (i32)act[0], x = o->x + (a == 2) - (a == 1), y = o->y + (a == 4) - (a == 3);
    if (maze_open(config, x, y)) { o->x = x; o->y = y; }
    o->step++;
    i32 found = o->x == config->exit_x && o->y == config->exit_y;
    done[0] = found || o->step >= config->max_steps;
    reward[0] = found ? 1.f : 0.f;
    metrics[0] = done[0] ? (f32)found : NAN;  // escaped
    if (done[0]) env_reset(config, ram, rand);
}

static inline void env_ram_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, f32 *obs) {
    obs[0] = o->x;
    obs[1] = o->y;
    obs[2] = o->step;
    obs[3] = !maze_open(config, o->x - 1, o->y);
    obs[4] = !maze_open(config, o->x + 1, o->y);
    obs[5] = !maze_open(config, o->x, o->y - 1);
    obs[6] = !maze_open(config, o->x, o->y + 1);
}

static inline void env_render(EnvConfig *config, EnvRam *ram) {
    for (i32 y = 0; y < config->size; y++) {
        for (i32 x = 0; x < config->size; x++) {
            if (x == ram->obs.x && y == ram->obs.y) printf("@");
            else if (x == config->exit_x && y == config->exit_y) printf("E");
            else printf(maze_open(config, x, y) ? "." : "#");
        }
        printf("\n");
    }
}
