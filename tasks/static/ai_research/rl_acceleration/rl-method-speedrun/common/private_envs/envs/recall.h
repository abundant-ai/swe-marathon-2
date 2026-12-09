// Remember a sequence. The first N_SHOW steps each show one of N_SYMBOLS symbols; then nothing but noise
// for `delay` steps; then N_SHOW query steps, at each of which the agent must name the symbol shown at the
// same position. Each right answer is worth 1 / N_SHOW. Actions outside the query steps do nothing.
#include "../core.h"

#ifndef N_SYMBOLS
#define N_SYMBOLS        4
#endif
#ifndef N_DISC_CHOICES_0
#define N_DISC_CHOICES_0 N_SYMBOLS
#endif
#ifndef N_DISC_CHOICES_1
#define N_DISC_CHOICES_1 0
#endif
#define N_CONT_ACTS      0
#define N_AGENTS_PER_ENV 1
#define MAX_SHOW         6
#define N_NOISE          2
#define N_RANDS          (MAX_SHOW + N_NOISE)
#ifndef N_RAW_OBS
#define N_RAW_OBS        (N_SYMBOLS + 2 + N_NOISE)  // symbol one-hot, showing, asking, noise
#endif

typedef struct { i32 n_show, delay; f32 noise; } EnvConfig;
typedef struct { i8 seq[MAX_SHOW]; i16 t; f32 noise[N_NOISE]; } EnvObsRam;
typedef struct { EnvObsRam obs; i32 n_right; } EnvRam;
#define N_RAM_OBS_BYTES ((i32)sizeof(EnvObsRam))
#define N_RAM_BYTES     ((i32)sizeof(EnvRam))

static inline void draw_noise(EnvConfig *config, EnvObsRam *o, f32 *rand) {
    for (i32 i = 0; i < N_NOISE; i++) o->noise[i] = config->noise * (2.f * rand[MAX_SHOW + i] - 1.f);
}

static inline void env_reset(EnvConfig *config, EnvRam *ram, f32 *rand) {
    for (i32 i = 0; i < MAX_SHOW; i++) ram->obs.seq[i] = mini((i32)(rand[i] * N_SYMBOLS), N_SYMBOLS - 1);
    ram->obs.t = 0;
    ram->n_right = 0;
    draw_noise(config, &ram->obs, rand);
}

static inline void
env_step(EnvConfig *config, EnvRam *ram, f32 *act, f32 *rand, f32 *reward, i8 *done, f32 *metrics) {
    EnvObsRam *o = &ram->obs;
    i32 ask = o->t - config->n_show - config->delay;  // the query index, if >= 0
    reward[0] = 0.f;
    if (ask >= 0) {
        i32 right = (i32)act[0] == o->seq[ask];
        ram->n_right += right;
        reward[0] = right ? 1.f / config->n_show : 0.f;
    }
    o->t++;
    done[0] = ask == config->n_show - 1;
    metrics[0] = done[0] ? (f32)(ram->n_right == config->n_show) : NAN;  // all right
    if (done[0]) env_reset(config, ram, rand);
    else draw_noise(config, o, rand);
}

static inline void env_ram_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, f32 *obs) {
    for (i32 i = 0; i < N_RAW_OBS; i++) obs[i] = 0.f;
    i32 showing = o->t < config->n_show, asking = o->t >= config->n_show + config->delay;
    if (showing) obs[o->seq[o->t]] = 1.f;
    obs[N_SYMBOLS] = showing;
    obs[N_SYMBOLS + 1] = asking;
    for (i32 i = 0; i < N_NOISE; i++) obs[N_SYMBOLS + 2 + i] = o->noise[i];
}

static inline void env_render(EnvConfig *config, EnvRam *ram) {
    printf("t %d seq", ram->obs.t);
    for (i32 i = 0; i < config->n_show; i++) printf(" %d", ram->obs.seq[i]);
    printf(" right %d\n", ram->n_right);
}
