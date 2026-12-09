// Gather food from patches and bring it home before running out of energy. Patches lie at fixed cells
// (EnvConfig) and regrow `regrow` steps after being picked. The agent carries at most `capacity` units;
// stepping home deposits them (+1 each) and refills its energy. Energy falls by one each step; at zero
// the episode ends early. Episodes are long (`max_steps`), and food only pays at home.
// metric: units deposited per episode.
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
#define N_PATCH          6
#ifndef N_RAW_OBS
#define N_RAW_OBS        (4 + N_PATCH)
#endif

typedef struct {
    i32 size, home_x, home_y, max_steps, max_energy, capacity, regrow;
    i8 patch_x[N_PATCH], patch_y[N_PATCH];
} EnvConfig;
typedef struct { i8 x, y, carried, pad; i16 energy, wait[N_PATCH], pad2; } EnvObsRam;  // wait 0: food there
typedef struct { EnvObsRam obs; i16 step, deposited; } EnvRam;
#define N_RAM_OBS_BYTES ((i32)sizeof(EnvObsRam))
#define N_RAM_BYTES     ((i32)sizeof(EnvRam))

static inline void env_reset(EnvConfig *config, EnvRam *ram, f32 *rand) {
    EnvObsRam *o = &ram->obs;
    o->x = config->home_x;
    o->y = config->home_y;
    o->carried = 0;
    o->energy = config->max_energy;
    for (i32 i = 0; i < N_PATCH; i++) o->wait[i] = (i16)(rand[0] * config->regrow * ((i + 1) % 2));  // half start empty
    ram->step = ram->deposited = 0;
}

static inline void
env_step(EnvConfig *config, EnvRam *ram, f32 *act, f32 *rand, f32 *reward, i8 *done, f32 *metrics) {
    EnvObsRam *o = &ram->obs;
    i32 a = (i32)act[0];
    o->x = clampi(o->x + (a == 2) - (a == 1), 0, config->size - 1);
    o->y = clampi(o->y + (a == 4) - (a == 3), 0, config->size - 1);
    for (i32 i = 0; i < N_PATCH; i++) {
        if (o->wait[i] > 0) o->wait[i]--;
        else if (o->x == config->patch_x[i] && o->y == config->patch_y[i] && o->carried < config->capacity) {
            o->carried++;
            o->wait[i] = config->regrow;
        }
    }
    reward[0] = 0.f;
    o->energy--;
    if (o->x == config->home_x && o->y == config->home_y) {
        reward[0] = o->carried;
        ram->deposited += o->carried;
        o->carried = 0;
        o->energy = config->max_energy;
    }
    ram->step++;
    done[0] = o->energy <= 0 || ram->step >= config->max_steps;
    metrics[0] = done[0] ? (f32)ram->deposited : NAN;  // deposited
    if (done[0]) env_reset(config, ram, rand);
}

static inline void env_ram_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, f32 *obs) {
    obs[0] = o->x - config->home_x;
    obs[1] = o->y - config->home_y;
    obs[2] = o->carried;
    obs[3] = o->energy;
    for (i32 i = 0; i < N_PATCH; i++) obs[4 + i] = o->wait[i] == 0;
}

static inline void env_render(EnvConfig *config, EnvRam *ram) {
    EnvObsRam *o = &ram->obs;
    for (i32 y = 0; y < config->size; y++) {
        for (i32 x = 0; x < config->size; x++) {
            char c = '.';
            if (x == config->home_x && y == config->home_y) c = 'H';
            for (i32 i = 0; i < N_PATCH; i++)
                if (config->patch_x[i] == x && config->patch_y[i] == y) c = o->wait[i] ? 'o' : '*';
            if (x == o->x && y == o->y) c = '@';
            printf("%c", c);
        }
        printf("\n");
    }
    printf("step %d energy %d carried %d deposited %d\n", ram->step, o->energy, o->carried, ram->deposited);
}
