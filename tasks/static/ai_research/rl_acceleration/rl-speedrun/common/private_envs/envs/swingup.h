// Swing a pendulum up and hold it there with a weak continuous torque. theta is 0 upright; each episode
// starts hanging down. The torque limit is below what lifts the pendulum straight up, so it must pump.
// metric: the share of the last `hold` steps spent within `upright_cos` of upright.
#include "../core.h"

#define N_DISC_CHOICES_0 0
#define N_DISC_CHOICES_1 0
#ifndef N_CONT_ACTS
#define N_CONT_ACTS      1
#endif
#define N_AGENTS_PER_ENV 1
#define N_RANDS          2
#ifndef N_RAW_OBS
#define N_RAW_OBS        3
#endif
#define PI_F             3.14159265f

typedef struct { f32 gravity, mass, length, max_torque, dt, damping, upright_cos; i32 max_steps, hold; } EnvConfig;
typedef struct { f32 cos_th, sin_th, th_dot; } EnvObsRam;
typedef struct { EnvObsRam obs; f32 theta; i32 step, n_up; } EnvRam;
#define N_RAM_OBS_BYTES ((i32)sizeof(EnvObsRam))
#define N_RAM_BYTES     ((i32)sizeof(EnvRam))

static inline void set_obs(EnvRam *ram) {
    ram->obs.cos_th = cosf(ram->theta);
    ram->obs.sin_th = sinf(ram->theta);
}

static inline void env_reset(EnvConfig *config, EnvRam *ram, f32 *rand) {
    ram->theta = PI_F + (rand[0] - .5f) * .4f;
    ram->obs.th_dot = (rand[1] - .5f) * .4f;
    ram->step = 0;
    ram->n_up = 0;
    set_obs(ram);
}

static inline void
env_step(EnvConfig *config, EnvRam *ram, f32 *act, f32 *rand, f32 *reward, i8 *done, f32 *metrics) {
    f32 u = clampf(act[0], -1.f, 1.f) * config->max_torque;
    f32 g = config->gravity, m = config->mass, l = config->length, dt = config->dt;
    f32 th_dot = ram->obs.th_dot;
    f32 th_acc = 3.f * g / (2.f * l) * sinf(ram->theta) + 3.f / (m * l * l) * u - config->damping * th_dot;
    th_dot = clampf(th_dot + th_acc * dt, -8.f, 8.f);
    f32 theta = ram->theta + th_dot * dt;
    theta -= 2.f * PI_F * floorf((theta + PI_F) / (2.f * PI_F));  // into [-pi, pi)
    ram->theta = theta;
    ram->obs.th_dot = th_dot;
    set_obs(ram);
    ram->step++;
    i32 up = ram->obs.cos_th > config->upright_cos;
    if (ram->step > config->max_steps - config->hold) ram->n_up += up;
    reward[0] = ram->obs.cos_th - .01f * th_dot * th_dot - .001f * u * u;
    done[0] = ram->step >= config->max_steps;
    metrics[0] = done[0] ? (f32)ram->n_up / config->hold : NAN;  // upright share
    if (done[0]) env_reset(config, ram, rand);
}

static inline void env_ram_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, f32 *obs) {
    obs[0] = o->cos_th;
    obs[1] = o->sin_th;
    obs[2] = o->th_dot;
}

static inline void env_render(EnvConfig *config, EnvRam *ram) {
    printf("theta %+.2f th_dot %+.2f step %d up %d\n", ram->theta, ram->obs.th_dot, ram->step, ram->n_up);
}
