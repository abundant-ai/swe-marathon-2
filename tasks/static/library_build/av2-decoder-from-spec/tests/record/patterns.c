/* Two public test patterns, colour bars and a zone plate, written as 4:2:0 Y4M.
 *
 * usage: patterns OUT.y4m PATTERN MOTION W H FRAMES BITDEPTH
 *   PATTERN  bars | zone
 *   MOTION   static | pan | zoom | rot | slow
 * 8-bit output is C420jpeg; 10-bit output is C420p10 with 16-bit little-endian samples.
 * Each sample is a continuous function of (x, y, t), so motion is an exact coordinate transform. */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int PATTERN, MOTION, W, H, N, BD;

static double field(int plane, double x, double y) {
  if (PATTERN == 0) {
    static const double bars[8][3] = {{0.92, 0.5, 0.5}, {0.85, 0.1, 0.6}, {0.7, 0.65, 0.1}, {0.62, 0.25, 0.2},
                                      {0.38, 0.75, 0.8}, {0.3, 0.35, 0.9}, {0.15, 0.9, 0.4}, {0.06, 0.5, 0.5}};
    int b = (int)floor(x * 8.0 / W);
    b = ((b % 8) + 8) % 8;
    return bars[b][plane];
  }
  double cx = x - W / 2.0, cy = y - H / 2.0;
  if (plane) return 0.5 + 0.2 * sin((cx + cy * (plane == 1 ? 1 : -1)) / 9.0);
  return 0.5 + 0.45 * cos((cx * cx + cy * cy) * 3.14159265 / (W * 1.0));
}

static double sample(int plane, double x, double y, int t) {
  double u = x, v = y, cx = W / 2.0, cy = H / 2.0;
  switch (MOTION) {
    case 1: u = x + 1.75 * t; v = y + 0.6 * t; break;
    case 2: { double s = pow(1.03, t); u = cx + (x - cx) / s; v = cy + (y - cy) / s; break; }
    case 3: { double a = 0.02 * t, c = cos(a), sn = sin(a);
              u = cx + (x - cx) * c - (y - cy) * sn; v = cy + (x - cx) * sn + (y - cy) * c; break; }
    case 4: u = x + 0.3 * t; v = y + 0.15 * t; break;
    default: break;
  }
  return field(plane, u, v);
}

static void put(FILE *f, double val) {
  int maxv = (1 << BD) - 1;
  int q = (int)lrint(val * maxv);
  if (q < 0) q = 0;
  if (q > maxv) q = maxv;
  if (BD == 8) {
    fputc(q, f);
  } else {
    fputc(q & 255, f);
    fputc(q >> 8, f);
  }
}

int main(int argc, char **argv) {
  if (argc != 8) {
    fprintf(stderr, "usage: patterns OUT.y4m PATTERN MOTION W H FRAMES BITDEPTH\n");
    return 2;
  }
  const char *patterns[] = {"bars", "zone"};
  const char *motions[] = {"static", "pan", "zoom", "rot", "slow"};
  PATTERN = MOTION = -1;
  for (int i = 0; i < 2; i++) if (!strcmp(argv[2], patterns[i])) PATTERN = i;
  for (int i = 0; i < 5; i++) if (!strcmp(argv[3], motions[i])) MOTION = i;
  W = atoi(argv[4]);
  H = atoi(argv[5]);
  N = atoi(argv[6]);
  BD = atoi(argv[7]);
  if (PATTERN < 0 || MOTION < 0 || W < 16 || H < 16 || N < 1 || (BD != 8 && BD != 10)) {
    fprintf(stderr, "bad arguments\n");
    return 2;
  }
  FILE *f = fopen(argv[1], "wb");
  if (!f) {
    perror("open");
    return 1;
  }
  fprintf(f, "YUV4MPEG2 W%d H%d F30:1 Ip A1:1 %s\n", W, H, BD == 8 ? "C420jpeg" : "C420p10 XYSCSS=420P10");
  int cw = (W + 1) / 2, ch = (H + 1) / 2;
  for (int t = 0; t < N; t++) {
    fprintf(f, "FRAME\n");
    for (int y = 0; y < H; y++)
      for (int x = 0; x < W; x++) put(f, sample(0, x + 0.5, y + 0.5, t));
    for (int p = 1; p <= 2; p++)
      for (int y = 0; y < ch; y++)
        for (int x = 0; x < cw; x++) put(f, sample(p, 2 * x + 1.0, 2 * y + 1.0, t));
  }
  return fclose(f) ? 1 : 0;
}
