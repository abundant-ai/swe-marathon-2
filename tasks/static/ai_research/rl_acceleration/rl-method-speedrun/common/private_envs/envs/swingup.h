// Swing a double pendulum up from hanging and balance it, by pushing its cart along a short track with a
// limited continuous force. Angles are 0 upright, each measured from vertical; each episode starts
// hanging down with the cart near the middle. Leaving the track ends the episode. Each episode jitters the
// links' masses and lengths around the run's values, unobserved. Point masses at the link ends.
// metric: the share of the last `hold` steps with the tip's height above `upright` x its full height.
#include "../core.h"

#define N_DISC_CHOICES_0 0
#define N_DISC_CHOICES_1 0
#ifndef N_CONT_ACTS
#define N_CONT_ACTS      1
#endif
#define N_AGENTS_PER_ENV 1
#define N_RANDS          6
#ifndef N_RAW_OBS
#define N_RAW_OBS        8
#endif
#define PI_F             3.14159265f

typedef struct {
    f32 gravity, cart_mass, m1, m2, l1, l2, max_force, dt, track, upright, jitter, damping;
    i32 max_steps, hold, n_sub;
} EnvConfig;
typedef struct { f32 x, x_dot, cos1, sin1, w1, cos2, sin2, w2; } EnvObsRam;
typedef struct { EnvObsRam obs; f32 th1, th2, m1, m2, l1, l2; i32 step, n_up; } EnvRam;
#define N_RAM_OBS_BYTES ((i32)sizeof(EnvObsRam))
#define N_RAM_BYTES     ((i32)sizeof(EnvRam))

static inline f32 wrap_angle(f32 a) { return a - 2.f * PI_F * floorf((a + PI_F) / (2.f * PI_F)); }

static inline void set_obs(EnvRam *ram) {
    ram->obs.cos1 = cosf(ram->th1);
    ram->obs.sin1 = sinf(ram->th1);
    ram->obs.cos2 = cosf(ram->th2);
    ram->obs.sin2 = sinf(ram->th2);
}

static inline void env_reset(EnvConfig *config, EnvRam *ram, f32 *rand) {
    f32 j = config->jitter;
    ram->th1 = PI_F + (rand[0] - .5f) * .2f;
    ram->th2 = PI_F + (rand[1] - .5f) * .2f;
    ram->obs.w1 = ram->obs.w2 = 0.f;
    ram->obs.x = (rand[2] - .5f) * .2f * config->track;
    ram->obs.x_dot = 0.f;
    ram->m1 = config->m1 * (1.f + j * (2.f * rand[3] - 1.f));
    ram->m2 = config->m2 * (1.f + j * (2.f * rand[4] - 1.f));
    f32 s = 1.f + j * (2.f * rand[5] - 1.f);  // one length scale for both links
    ram->l1 = config->l1 * s;
    ram->l2 = config->l2 * s;
    ram->step = 0;
    ram->n_up = 0;
    set_obs(ram);
}

// accelerations of (x, th1, th2) from the Lagrangian of a cart with two point-mass links
static inline void dipc_acc(EnvConfig *config, EnvRam *ram, f32 force, f32 t1, f32 t2, f32 xd, f32 w1, f32 w2,
                            f32 *acc) {
    f32 M = config->cart_mass, m1 = ram->m1, m2 = ram->m2, l1 = ram->l1, l2 = ram->l2, g = config->gravity;
    f32 c1 = cosf(t1), s1 = sinf(t1), c2 = cosf(t2), s2 = sinf(t2), c12 = cosf(t1 - t2), s12 = sinf(t1 - t2);
    f32 a = M + m1 + m2, b = (m1 + m2) * l1 * c1, c = m2 * l2 * c2;
    f32 d = (m1 + m2) * l1 * l1, e = m2 * l1 * l2 * c12, f = m2 * l2 * l2;
    f32 r0 = force + (m1 + m2) * l1 * s1 * w1 * w1 + m2 * l2 * s2 * w2 * w2 - config->damping * xd;
    f32 r1 = (m1 + m2) * g * l1 * s1 - m2 * l1 * l2 * s12 * w2 * w2 - config->damping * w1;
    f32 r2 = m2 * g * l2 * s2 + m2 * l1 * l2 * s12 * w1 * w1 - config->damping * w2;
    // symmetric [[a b c] [b d e] [c e f]] acc = r, by Cramer's rule
    f32 det = a * (d * f - e * e) - b * (b * f - e * c) + c * (b * e - d * c);
    acc[0] = (r0 * (d * f - e * e) - b * (r1 * f - e * r2) + c * (r1 * e - d * r2)) / det;
    acc[1] = (a * (r1 * f - e * r2) - r0 * (b * f - e * c) + c * (b * r2 - r1 * c)) / det;
    acc[2] = (a * (d * r2 - r1 * e) - b * (b * r2 - r1 * c) + r0 * (b * e - d * c)) / det;
}

static inline void
env_step(EnvConfig *config, EnvRam *ram, f32 *act, f32 *rand, f32 *reward, i8 *done, f32 *metrics) {
    EnvObsRam *o = &ram->obs;
    f32 u = clampf(act[0], -1.f, 1.f), force = u * config->max_force, h = config->dt / config->n_sub;
    f32 x = o->x, xd = o->x_dot, t1 = ram->th1, t2 = ram->th2, w1 = o->w1, w2 = o->w2, acc[3];
    for (i32 k = 0; k < config->n_sub; k++) {  // semi-implicit Euler
        dipc_acc(config, ram, force, t1, t2, xd, w1, w2, acc);
        xd += h * acc[0];
        w1 = clampf(w1 + h * acc[1], -30.f, 30.f);
        w2 = clampf(w2 + h * acc[2], -30.f, 30.f);
        x += h * xd;
        t1 += h * w1;
        t2 += h * w2;
    }
    ram->th1 = wrap_angle(t1);
    ram->th2 = wrap_angle(t2);
    o->x = x;
    o->x_dot = xd;
    o->w1 = w1;
    o->w2 = w2;
    set_obs(ram);
    ram->step++;
    i32 off = fabsf(x) > config->track;
    f32 height = (ram->l1 * o->cos1 + ram->l2 * o->cos2) / (ram->l1 + ram->l2);  // tip height, -1 to 1
    i32 up = !off && height > config->upright;
    if (ram->step > config->max_steps - config->hold) ram->n_up += up;
    // non-negative while on the track, so leaving it (which ends the episode) never pays
    f32 centred = 1.f - .2f * x * x / (config->track * config->track);
    reward[0] = off ? 0.f : .1f * (.5f * (1.f + height) * centred - .01f * u * u + .01f);
    done[0] = off || ram->step >= config->max_steps;
    metrics[0] = done[0] ? (f32)ram->n_up / config->hold : NAN;  // upright share
    if (done[0]) env_reset(config, ram, rand);
}

static inline void env_ram_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, f32 *obs) {
    obs[0] = o->x;
    obs[1] = o->x_dot;
    obs[2] = o->cos1;
    obs[3] = o->sin1;
    obs[4] = o->w1;
    obs[5] = o->cos2;
    obs[6] = o->sin2;
    obs[7] = o->w2;
}

static inline void env_render(EnvConfig *config, EnvRam *ram) {
    printf("x %+.2f th1 %+.2f th2 %+.2f w1 %+.2f w2 %+.2f step %d up %d\n", ram->obs.x, ram->th1, ram->th2,
           ram->obs.w1, ram->obs.w2, ram->step, ram->n_up);
}
