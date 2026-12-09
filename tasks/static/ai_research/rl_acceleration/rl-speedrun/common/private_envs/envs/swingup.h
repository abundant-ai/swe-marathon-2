// Swing a pole up from hanging and balance it, by pushing its cart along a short track with a weak
// continuous force. theta is 0 upright; each episode starts hanging down with the cart near the middle.
// The force is too weak to lift the pole directly, so the cart must pump. Leaving the track ends the
// episode. Each episode jitters the pole's length and mass around the run's values, unobserved.
// metric: the share of the last `hold` steps with the pole within `upright_cos` of upright.
#include "../core.h"

#define N_DISC_CHOICES_0 0
#define N_DISC_CHOICES_1 0
#ifndef N_CONT_ACTS
#define N_CONT_ACTS      1
#endif
#define N_AGENTS_PER_ENV 1
#define N_RANDS          4
#ifndef N_RAW_OBS
#define N_RAW_OBS        5
#endif
#define PI_F             3.14159265f

typedef struct {
    f32 gravity, cart_mass, pole_mass, half_len, max_force, dt, track, upright_cos, jitter;
    i32 max_steps, hold, n_sub;
} EnvConfig;
typedef struct { f32 x, x_dot, cos_th, sin_th, th_dot; } EnvObsRam;
typedef struct { EnvObsRam obs; f32 theta, mass, len; i32 step, n_up; } EnvRam;
#define N_RAM_OBS_BYTES ((i32)sizeof(EnvObsRam))
#define N_RAM_BYTES     ((i32)sizeof(EnvRam))

static inline void set_obs(EnvRam *ram) {
    ram->obs.cos_th = cosf(ram->theta);
    ram->obs.sin_th = sinf(ram->theta);
}

static inline void env_reset(EnvConfig *config, EnvRam *ram, f32 *rand) {
    ram->theta = PI_F + (rand[0] - .5f) * .2f;
    ram->obs.th_dot = 0.f;
    ram->obs.x = (rand[1] - .5f) * .2f * config->track;
    ram->obs.x_dot = 0.f;
    ram->mass = config->pole_mass * (1.f + config->jitter * (2.f * rand[2] - 1.f));
    ram->len = config->half_len * (1.f + config->jitter * (2.f * rand[3] - 1.f));
    ram->step = 0;
    ram->n_up = 0;
    set_obs(ram);
}

static inline void
env_step(EnvConfig *config, EnvRam *ram, f32 *act, f32 *rand, f32 *reward, i8 *done, f32 *metrics) {
    EnvObsRam *o = &ram->obs;
    f32 u = clampf(act[0], -1.f, 1.f), force = u * config->max_force;
    f32 g = config->gravity, m = ram->mass, l = ram->len, total = config->cart_mass + m;
    f32 h = config->dt / config->n_sub, x = o->x, x_dot = o->x_dot, th = ram->theta, th_dot = o->th_dot;
    for (i32 k = 0; k < config->n_sub; k++) {  // cart-pole with a uniform pole (half length l), semi-implicit Euler
        f32 s = sinf(th), c = cosf(th);
        f32 tmp = (force + m * l * th_dot * th_dot * s) / total;
        f32 th_acc = (g * s - c * tmp) / (l * (4.f / 3.f - m * c * c / total));
        f32 x_acc = tmp - m * l * th_acc * c / total;
        x_dot += h * x_acc;
        th_dot = clampf(th_dot + h * th_acc, -20.f, 20.f);
        x += h * x_dot;
        th += h * th_dot;
    }
    th -= 2.f * PI_F * floorf((th + PI_F) / (2.f * PI_F));  // into [-pi, pi)
    ram->theta = th;
    o->x = x;
    o->x_dot = x_dot;
    o->th_dot = th_dot;
    set_obs(ram);
    ram->step++;
    i32 off = fabsf(x) > config->track;
    i32 up = !off && o->cos_th > config->upright_cos;
    if (ram->step > config->max_steps - config->hold) ram->n_up += up;
    // non-negative while on the track, so leaving it (which ends the episode) never pays
    reward[0] = off ? 0.f : .1f * (.5f * (1.f + o->cos_th) * (1.f - .2f * x * x / (config->track * config->track)) - .01f * u * u + .01f);
    done[0] = off || ram->step >= config->max_steps;
    metrics[0] = done[0] ? (f32)ram->n_up / config->hold : NAN;  // upright share
    if (done[0]) env_reset(config, ram, rand);
}

static inline void env_ram_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, f32 *obs) {
    obs[0] = o->x;
    obs[1] = o->x_dot;
    obs[2] = o->cos_th;
    obs[3] = o->sin_th;
    obs[4] = o->th_dot;
}

static inline void env_render(EnvConfig *config, EnvRam *ram) {
    printf("x %+.2f x_dot %+.2f theta %+.2f th_dot %+.2f step %d up %d\n", ram->obs.x, ram->obs.x_dot, ram->theta,
           ram->obs.th_dot, ram->step, ram->n_up);
}
