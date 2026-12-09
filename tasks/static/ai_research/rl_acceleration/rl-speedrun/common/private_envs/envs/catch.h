// Catch the good objects, dodge the others. Objects fall from the top row, drifting sideways and
// bouncing off the side walls; a paddle on the bottom row moves left or right. Seen as pixels only: an
// object's kind is its shape (a dot, a vertical pair or a horizontal pair), all equally bright, and which
// shapes are good is fixed for a run (EnvConfig.good_mask) and never shown.
// An episode drops `n_drop` objects, at most MAX_OBJ falling at once.
// metric: (good caught - others caught) / good dropped.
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
#define MAX_OBJ          5
#define PADDLE_W         2
#ifndef IMG_H
#define IMG_H            20
#endif
#ifndef IMG_W
#define IMG_W            16
#endif
#ifndef N_RAW_OBS
#define N_RAW_OBS        (USE_PIXELS ? IMG_H * IMG_W : 1 + 5 * MAX_OBJ)
#endif
#define N_SHAPES         3
#ifndef MAX_SPARSE_PIXEL_OBS
#define MAX_SPARSE_PIXEL_OBS (PADDLE_W + 2 * MAX_OBJ)
#endif

typedef struct { i32 n_drop, spawn_every, fall_every, good_mask; f32 p_drift; } EnvConfig;  // good: bit kind-1
typedef struct { i8 x, y, dx, kind; } Obj;  // kind 0: none, 1..N_SHAPES: a shape
typedef struct { Obj obj[MAX_OBJ]; i8 paddle, pad[3]; } EnvObsRam;  // ram sizes: multiples of 4
typedef struct { EnvObsRam obs; i16 t, dropped, good, score; } EnvRam;

static inline i32 is_good(EnvConfig *config, i32 kind) { return (config->good_mask >> (kind - 1)) & 1; }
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
                f32 r = is_good(config, b->kind) ? 1.f : -1.f;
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
            b->kind = 1 + mini((i32)(rand[1] * N_SHAPES), N_SHAPES - 1);
            b->x = mini((i32)(rand[2] * IMG_W), IMG_W - 1);
            b->y = 0;
            b->dx = rand[3] < config->p_drift ? (rand[3] < .5f * config->p_drift ? -1 : 1) : 0;
            ram->dropped++;
            ram->good += is_good(config, b->kind);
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
static inline void add_pixel(i32 *idx, f32 *val, i32 *n, i32 x, i32 y, f32 v) {
    if (x < 0 || y < 0 || x >= IMG_W || y >= IMG_H) return;
    i32 p = y * IMG_W + x;
    for (i32 k = 0; k < *n; k++) if (idx[k] == p) return;
    idx[*n] = p;
    val[(*n)++] = v;
}
static inline i32 env_sparse_pixel_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, i32 *idx, f32 *val,
                                       i32 max_n) {
    i32 n = 0;
    for (i32 i = 0; i < MAX_OBJ; i++) {  // objects first: where one overlaps the paddle, it shows
        Obj *b = &o->obj[i];
        if (!b->kind) continue;
        add_pixel(idx, val, &n, b->x, b->y, 1.f);
        if (b->kind == 2) add_pixel(idx, val, &n, b->x, b->y - 1, 1.f);
        if (b->kind == 3) add_pixel(idx, val, &n, b->x + (b->x + 1 < IMG_W ? 1 : -1), b->y, 1.f);
    }
    for (i32 k = 0; k < PADDLE_W; k++) add_pixel(idx, val, &n, o->paddle + k, IMG_H - 1, .5f);
    return n;
}
#else
static inline void env_ram_obs(EnvConfig *config, EnvObsRam *o, i32 agent_id, f32 *obs) {
    obs[0] = o->paddle;
    for (i32 i = 0; i < MAX_OBJ; i++) {
        Obj *b = &o->obj[i];
        for (i32 k = 0; k < N_SHAPES; k++) obs[1 + 5 * i + k] = b->kind == k + 1;
        obs[4 + 5 * i] = b->kind ? b->x : -1.f;
        obs[5 + 5 * i] = b->kind ? b->y : -1.f;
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
                if (o->obj[i].kind && o->obj[i].x == x && o->obj[i].y == y) c = "o|-"[o->obj[i].kind - 1];
            printf("%c", c);
        }
        printf("\n");
    }
}
