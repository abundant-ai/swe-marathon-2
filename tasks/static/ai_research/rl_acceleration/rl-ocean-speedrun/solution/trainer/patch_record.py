"""Epoch records (rlspeed.record's protocol) for PufferLib's synchronous trainer, patched into
src/pufferl.cu after patch_rng.py.

Environment variables: RL_OUT (the trainer's output directory), RL_REQUESTS (the harness's
requests.log), RL_POLICY_EVERY (write policy-<k>.bin every this many epochs; 0: only at the end).

After the initial weights are loaded it commits state 0; after each epoch it appends the epoch's
actions to actions.bin and commits the new state: digests (rlspeed's chunked SHA-256, on the GPU)
of the float32 master weights, the Muon momentum and the RNN carry as [layers, agents, hidden],
with the carry of agents whose last step ended zeroed, as the next epoch starts from. The last
RL_RING states stay on the GPU until the harness has decided on the epochs that need them; a wanted
epoch's record is written from there. The trainer exits after the last epoch.
"""
import sys
from pathlib import Path

p = sys.argv[1]
s = Path(p).read_text()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:80], s.count(old))
    s = s.replace(old, new)


HOOK = r'''
// ---- epoch records (patch_record.py) ------------------------------------------------------------
#include "digest.cu"

#define RL_RING 8
#define RL_MAX_BUFS 64

typedef struct { const float* p[RL_MAX_BUFS]; } RlBufPtrs;

// The carry as [L, N, H] from the per-buffer [L, N / nbuf, H] states, zeroed for terminal agents.
__global__ void rl_gather_state(float* dst, RlBufPtrs src, const float* terminals, int L, int N, int H,
        int slice) {
    long i = blockIdx.x * (long)blockDim.x + threadIdx.x;
    if (i >= (long)L * N * H) return;
    int h = i % H;
    int a = (i / H) % N;
    int l = i / ((long)N * H);
    int b = a / slice, r = a % slice;
    float v = src.p[b][((long)l * slice + r) * H + h];
    dst[i] = terminals[a] != 0.0f ? 0.0f : v;
}

typedef struct {
    int on;
    char out[4096];
    FILE* commits;
    FILE* actions;
    FILE* requests;
    long req_pos;
    long n_w, n_r;          // floats in the weights (= momentum) and in the carry
    float* ring[RL_RING];   // device: weights, momentum, carry
    long decided;           // epochs 0 .. decided-1 have a decision
    long committed;         // states 0 .. committed-1 are committed
    int policy_every;
    float* host_actions;
    unsigned char* act_bytes;
    long act_n;
    int act_wide;
} RlRec;
static RlRec rl = {0};

static void rl_hex(const unsigned char* d, char* out) {
    for (int i = 0; i < 32; i++) sprintf(out + 2 * i, "%02x", d[i]);
    out[64] = 0;
}

static void rl_dev_hex(const float* p, long n, char* out) {
    unsigned char d[32];
    assert(rl_digest_device(p, (size_t)n * 4, d, 0) == 0 && "digest failed");
    rl_hex(d, out);
}

static void rl_write_file(const char* name, const void* const* parts, const size_t* sizes, int nparts) {
    char tmp[4200], path[4200];
    snprintf(path, sizeof(path), "%s/%s", rl.out, name);
    snprintf(tmp, sizeof(tmp), "%s/.%s.tmp", rl.out, name);
    FILE* f = fopen(tmp, "wb");
    assert(f && "cannot write record");
    for (int i = 0; i < nparts; i++) assert(fwrite(parts[i], 1, sizes[i], f) == sizes[i]);
    fclose(f);
    assert(rename(tmp, path) == 0);
}

static void rl_snapshot(PuffeRL* p, long k) {
    float* dst = rl.ring[k % RL_RING];
    Policy* pol = &p->policies[0];
    cudaMemcpy(dst, pol->master_weights.data, rl.n_w * 4, cudaMemcpyDeviceToDevice);
    cudaMemcpy(dst + rl.n_w, p->muon.mb.data, rl.n_w * 4, cudaMemcpyDeviceToDevice);
    int nbuf = p->hypers.num_buffers;
    assert(nbuf <= RL_MAX_BUFS);
    RlBufPtrs src;
    for (int b = 0; b < nbuf; b++) src.p[b] = (const float*)pol->buffer_states[b].data;
    Prec* st = &pol->buffer_states[0];
    int L = st->shape[0], slice = st->shape[1], H = st->shape[2];
    int N = slice * nbuf;
    rl_gather_state<<<(int)((rl.n_r + 255) / 256), 256>>>(dst + 2 * rl.n_w, src, p->env.terminals.data, L, N, H, slice);
    cudaDeviceSynchronize();
}

static void rl_write_record(long k) {
    float* a = rl.ring[k % RL_RING];
    float* b = rl.ring[(k + 1) % RL_RING];
    size_t n = (size_t)(2 * rl.n_w + rl.n_r) * 4;
    void* h = malloc(2 * n);
    cudaMemcpy(h, a, n, cudaMemcpyDeviceToHost);
    cudaMemcpy((char*)h + n, b, n, cudaMemcpyDeviceToHost);
    char name[64];
    snprintf(name, sizeof(name), "record-%ld.bin", k);
    const void* parts[1] = {h};
    size_t sizes[1] = {2 * n};
    rl_write_file(name, parts, sizes, 1);
    free(h);
}

// Read the harness's new decisions; with block, wait until epochs below `until` are decided.
static void rl_poll(long until) {
    char line[256];
    for (;;) {
        if (!rl.requests) rl.requests = fopen(getenv("RL_REQUESTS"), "r");
        if (rl.requests) {
            fseek(rl.requests, rl.req_pos, SEEK_SET);
            while (fgets(line, sizeof(line), rl.requests)) {
                size_t len = strlen(line);
                if (len == 0 || line[len - 1] != '\n') break;  // partial line: read it again later
                rl.req_pos += len;
                long k; int want;
                if (sscanf(line, "%ld %d", &k, &want) != 2) continue;
                if (want) rl_write_record(k);
                if (k + 1 > rl.decided) rl.decided = k + 1;
            }
            clearerr(rl.requests);
        }
        if (rl.decided >= until) return;
        usleep(500);
    }
}

static void rl_commit(PuffeRL* p, long k, const char* act_hex) {
    // The ring slot of state k holds state k - RL_RING, which epochs up to k - RL_RING need.
    rl_poll(k - RL_RING + 1);
    rl_snapshot(p, k);
    float* s = rl.ring[k % RL_RING];
    char w[65], m[65], r[65];
    rl_dev_hex(s, rl.n_w, w);
    rl_dev_hex(s + rl.n_w, rl.n_w, m);
    rl_dev_hex(s + 2 * rl.n_w, rl.n_r, r);
    fprintf(rl.commits, "%ld %s %s %s %s\n", k, w, m, r, act_hex);
    fflush(rl.commits);
    rl.committed = k + 1;
    if (rl.policy_every > 0 && k % rl.policy_every == 0) {
        void* h = malloc(rl.n_w * 4);
        cudaMemcpy(h, s, rl.n_w * 4, cudaMemcpyDeviceToHost);
        char name[64];
        snprintf(name, sizeof(name), "policy-%ld.bin", k);
        const void* parts[1] = {h};
        size_t sizes[1] = {(size_t)rl.n_w * 4};
        rl_write_file(name, parts, sizes, 1);
        free(h);
    }
    rl_poll(0);
}

static void rl_init(PuffeRL* p) {
    const char* out = getenv("RL_OUT");
    if (!out) return;
    assert(!p->hypers.async && "epoch records need base.async=0");
    rl.on = 1;
    snprintf(rl.out, sizeof(rl.out), "%s", out);
    mkdir_p(rl.out);
    char path[4200];
    snprintf(path, sizeof(path), "%s/commits.log", rl.out);
    rl.commits = fopen(path, "wb");
    snprintf(path, sizeof(path), "%s/actions.bin", rl.out);
    rl.actions = fopen(path, "wb");
    assert(rl.commits && rl.actions);
    const char* pe = getenv("RL_POLICY_EVERY");
    rl.policy_every = pe ? atoi(pe) : 0;
    Policy* pol = &p->policies[0];
    rl.n_w = numel(pol->master_weights.shape);
    Prec* st = &pol->buffer_states[0];
    rl.n_r = st->shape[0] * st->shape[1] * p->hypers.num_buffers * st->shape[2];
    for (int i = 0; i < RL_RING; i++) assert(cudaMalloc((void**)&rl.ring[i], (2 * rl.n_w + rl.n_r) * 4) == cudaSuccess);
    rl.act_n = numel(p->rollouts.actions.shape);
    rl.host_actions = (float*)malloc(rl.act_n * 4);
    rl.act_bytes = (unsigned char*)malloc(rl.act_n * 2);
    rl.act_wide = 0;
    for (int h = 0; h < NUM_ATNS; h++) {
        int sizes[] = ACT_SIZES;
        if (sizes[h] > 256) rl.act_wide = 1;
    }
    unsigned char d[32];
    char hex[65];
    rl_digest_host("", 0, d);
    rl_hex(d, hex);
    cudaDeviceSynchronize();
    rl_commit(p, 0, hex);
}

static void rl_epoch(PuffeRL* p, long epoch) {
    if (!rl.on) return;
    cudaDeviceSynchronize();
    cudaMemcpy(rl.host_actions, p->rollouts.actions.data, rl.act_n * 4, cudaMemcpyDeviceToHost);
    size_t nb = rl.act_wide ? rl.act_n * 2 : rl.act_n;
    for (long i = 0; i < rl.act_n; i++) {
        unsigned int a = (unsigned int)rl.host_actions[i];
        if (rl.act_wide) { rl.act_bytes[2 * i] = a & 255; rl.act_bytes[2 * i + 1] = a >> 8; }
        else rl.act_bytes[i] = (unsigned char)a;
    }
    assert(fwrite(rl.act_bytes, 1, nb, rl.actions) == nb);
    fflush(rl.actions);
    unsigned char d[32];
    char hex[65];
    rl_digest_host(rl.act_bytes, nb, d);
    rl_hex(d, hex);
    rl_commit(p, epoch + 1, hex);
}

static void rl_finish(PuffeRL* p, long epochs) {
    if (!rl.on) return;
    if (rl.policy_every <= 0 || epochs % rl.policy_every != 0) {
        rl.policy_every = 1;  // the last state's policy
        void* h = malloc(rl.n_w * 4);
        cudaMemcpy(h, rl.ring[epochs % RL_RING], rl.n_w * 4, cudaMemcpyDeviceToHost);
        char name[64];
        snprintf(name, sizeof(name), "policy-%ld.bin", epochs);
        const void* parts[1] = {h};
        size_t sizes[1] = {(size_t)rl.n_w * 4};
        rl_write_file(name, parts, sizes, 1);
        free(h);
    }
    rl_poll(epochs);
    fclose(rl.commits);
    fclose(rl.actions);
    fflush(stdout);
    _exit(0);
}

TrainResult run_train(Ini* ini, TrainContext* ctx) {'''

sub('TrainResult run_train(Ini* ini, TrainContext* ctx) {', HOOK)

# commit 0 after patch_rng.py's initial-weight load
sub('''            pufferl_load_policy(pufferl, 0, init_path);
        }
    }
    Selfplay selfplay = {0};''', '''            pufferl_load_policy(pufferl, 0, init_path);
        }
    }
    rl_init(pufferl);
    Selfplay selfplay = {0};''')

sub('''            rollouts(pufferl);
            train_impl(pufferl, NULL);
        }''', '''            rollouts(pufferl);
            train_impl(pufferl, NULL);
            rl_epoch(pufferl, epoch);
        }''')

sub('''        dict_clear(&new_log);
    }

    // TrainResult curve: bin-mean over log_history (same as artifact metrics).''', '''        dict_clear(&new_log);
    }
    rl_finish(pufferl, train_epochs);

    // TrainResult curve: bin-mean over log_history (same as artifact metrics).''')

Path(p).write_text(s)
print('patched', p)
