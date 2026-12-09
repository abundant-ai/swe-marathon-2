// Catch the bright objects, dodge the dim ones. Objects fall from the top row, drifting sideways and
// bouncing off the side walls; a paddle on the bottom row moves left or right. Seen as pixels only.
// An episode drops `n_drop` objects, at most MAX_OBJ falling at once.
// metric: (good caught - bad caught) / good dropped.
#include "../core.h"

#ifndef N_DISC_CHOICES_0
#define N_DISC_CHOICES_0 3  // stay, left, right
#endif
#ifndef N_DISC_CHOICES_1
#define N_DISC_CHOICES_1 0
#endif
#define N_CONT_ACTS      0
#define N_AGENTS_PER_ENV 1
#define N_RANDS          4
#define MAX_OBJ          3
#define PADDLE_W         3
#ifndef IMG_H
#define IMG_H            20
#endif
#ifndef IMG_W
#define IMG_W            16
#endif
#ifndef N_RAW_OBS
#define N_RAW_OBS        (USE_PIXELS ? IMG_H * IMG_W : 1 + 4 * MAX_OBJ)
#endif

typedef struct { i32 n_drop, spawn_every, fall_every; f32 p_good, p_drift; } EnvConfig;
typedef struct { i8 x, y, dx, kind; } Obj;  // kind 0: none, 1: good, 2: bad
typedef struct { Obj obj[MAX_OBJ]; i8 paddle, pad[3]; } EnvObsRam;  // ram sizes: multiples of 4
typedef struct { EnvObsRam obs; i16 t, dropped, good, score; } EnvRam;
#define N_RAM_OBS_BYTES ((i32)sizeof(EnvObsRam))
#define N_RAM_BYTES     ((i32)sizeof(EnvRam))

static inline void env_reset(EnvConfig *config, EnvRam *ram, f32 *rand) {
    for (i32 i = 0; i < MAX_OBJ; i++) ram->obs.obj[i].kind = 0;
    ram->obs.paddle = mini((i32)(rand[0] * (IMG_W - PADDLE_W + 1)), IMG_W - PADDLE_W);
    ram->t = ram->dropped = ram->good = ram->score = 0;
}

static inline void
env_step(EnvConfig *config, EnvRam *ram, f32 *act, f32 *rand, f32 *reward, i8 *done, f32 *metrics) {
    EnvObsRam *o = &ram->obs;
    i32 a = (i32)act[0];
    o->paddle = clampi(o->paddle + (a == 2) - (a == 1), 0, IMG_W - PADDLE_W);
    reward[0] = 0.f;
    i32 falls = ram->t % config->fall_every == 0, n_live = 0;
    for (i32 i = 0; i < MAX_OBJ; i++) {
        Obj *b = &o->obj[i];
        if (!b->kind) continue;
        if (falls) {
            i32 x = b->x + b->dx;
            if (x < 0 || x >= IMG_W) { b->dx = -b->dx; x = b->x + b->dx; }
            b->x = x;
            b->y++;
        }
        if (b->y == IMG_H - 1) {
            i32 caught = b->x >= o->paddle && b->x < o->paddle + PADDLE_W;
            if (caught) {
                f32 r = b->kind == 1 ? 1.f : -1.f;
                reward[0] += r;
                ram->score += (i16)r;
            }
            b->kind = 0;
        }
        n_live += b->kind != 0;
    }
    if (ram->t % config->spawn_every == 0 && ram->dropped < config->n_drop) {
        for (i32 i = 0; i < MAX_OBJ; i++) {
            Obj *b = &o->obj[i];
            if (b->kind) continue;
            b->kind = rand[1] < config->p_good ? 1 : 2;
            b->x = mini((i32)(rand[2] * IMG_W), IMG_W - 1);
            b->y = 0;
            b->dx = rand[3] < config->p_drift ? (rand[3] < .5f * config->p_drift ? -1 : 1) : 0;
            ram->dropped++;
            ram->good += b->kind == 1;
            n_live++;
            break;
        }
    }
    ram->t++;
    done[0] = ram->dropped >= config->n_drop && n_live == 0;
    metrics[0] = done[0] ? (f32)ram->score / maxi(ram->good, 1) : NAN;  // net catch rate
    if (done[0]) env_reset(config, ram, rand);
}

#if USE_PIXELS
#define ENV_HAS_SPARSE_PIXEL_OBS 1
#define MAX_SPARSE_PIXEL_OBS (PADDLE_W + MAX_OBJ)
static inline i32 env_sparse_pixel_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, i32 *idx, f32 *val,
                                       i32 max_n) {
    i32 n = 0;
    for (i32 k = 0; k < PADDLE_W; k++) { idx[n] = (IMG_H - 1) * IMG_W + o->paddle + k; val[n++] = 1.f; }
    for (i32 i = 0; i < MAX_OBJ; i++) {
        Obj *b = &o->obj[i];
        if (!b->kind) continue;
        i32 p = b->y * IMG_W + b->x, dup = 0;
        for (i32 k = 0; k < n; k++) dup |= idx[k] == p;
        if (!dup) { idx[n] = p; val[n++] = b->kind == 1 ? .75f : .35f; }
    }
    return n;
}
#else
static inline void env_ram_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, f32 *obs) {
    obs[0] = o->paddle;
    for (i32 i = 0; i < MAX_OBJ; i++) {
        Obj *b = &o->obj[i];
        obs[1 + 4 * i] = b->kind == 1;
        obs[2 + 4 * i] = b->kind == 2;
        obs[3 + 4 * i] = b->kind ? b->x : -1.f;
        obs[4 + 4 * i] = b->kind ? b->y : -1.f;
    }
}
#endif

static inline void env_render(EnvConfig *config, EnvRam *ram) {
    EnvObsRam *o = &ram->obs;
    for (i32 y = 0; y < IMG_H; y++) {
        for (i32 x = 0; x < IMG_W; x++) {
            char c = '.';
            if (y == IMG_H - 1 && x >= o->paddle && x < o->paddle + PADDLE_W) c = '=';
            for (i32 i = 0; i < MAX_OBJ; i++)
                if (o->obj[i].kind && o->obj[i].x == x && o->obj[i].y == y) c = o->obj[i].kind == 1 ? 'O' : 'x';
            printf("%c", c);
        }
        printf("\n");
    }
}
