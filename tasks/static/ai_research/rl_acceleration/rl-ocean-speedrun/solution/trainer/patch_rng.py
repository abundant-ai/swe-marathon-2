"""Seeded randomness for the method, patched into PufferLib's src/pufferl.cu.

1. Action sampling: the uniform for head h of agent a at rollout step s (counted from the start of
   the run) is Philox4x32-10 with counter (s lo, s hi, a, h) and key (seed lo, seed hi); the first
   output word x gives u = ((x >> 8) + 0.5) * 2^-24 (port/philox.py). It replaces each per-agent
   curand_uniform draw, so the sampled actions no longer depend on num_buffers or on the order of
   draws, and a verifier can recompute them.
2. Environment seeds: env n starts with rng = mix32(seed * 0x100000001 + n) instead of rng = n
   (or, for envs with their own vector init such as maze, instead of what that init set).
3. Initial weights: training loads base.load_model_path (flat float32, PufferLib's layout) when set,
   so the run starts from the method's initial weights rather than PufferLib's own draw.

Discrete action heads only; continuous heads keep curand_normal. Envs with their own vec init
(MY_VEC_INIT) are not covered.
"""
import sys
from pathlib import Path

p = sys.argv[1]
s = Path(p).read_text()


def sub(old, new, count=1):
    global s
    assert s.count(old) == count, (old, s.count(old))
    s = s.replace(old, new)


sub('#include <curand_kernel.h>\n', '''#include <curand_kernel.h>

// Method randomness (patch_rng.py).
static unsigned long long* puf_rng_step_dev = NULL;  // rollout step at t = 0 of this epoch

__host__ __device__ static inline unsigned int puf_mix32(unsigned long long x) {
    x += 0x9E3779B97F4A7C15ull;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ull;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBull;
    return (unsigned int)(x ^ (x >> 31));
}

__device__ static inline float puf_philox_u(unsigned long long seed, unsigned long long step,
        unsigned int agent, unsigned int head) {
    unsigned int c0 = (unsigned int)step, c1 = (unsigned int)(step >> 32), c2 = agent, c3 = head;
    unsigned int k0 = (unsigned int)seed, k1 = (unsigned int)(seed >> 32);
    for (int r = 0; r < 10; r++) {
        if (r) { k0 += 0x9E3779B9u; k1 += 0xBB67AE85u; }
        unsigned int hi0 = __umulhi(0xD2511F53u, c0), lo0 = 0xD2511F53u * c0;
        unsigned int hi1 = __umulhi(0xCD9E8D57u, c2), lo1 = 0xCD9E8D57u * c2;
        c0 = hi1 ^ c1 ^ k0; c1 = lo1; c2 = hi0 ^ c3 ^ k1; c3 = lo0;
    }
    return ((float)(c0 >> 8) + 0.5f) * 5.9604644775390625e-8f;
}
''')

sub('''        precision_t* action_mask,  // (B, A_total); always allocated
        int mask_stride) {''', '''        precision_t* action_mask,  // (B, A_total); always allocated
        int mask_stride,
        const unsigned long long* rng_step, int rng_t, long agent_base,
        unsigned long long rng_seed) {''')

sub('            float rand_val = curand_uniform(&state);\n',
    '            float rand_val = puf_philox_u(rng_seed, rng_step[0] + (unsigned long long)rng_t,\n'
    '                (unsigned int)(agent_base + idx), (unsigned int)h);\n')

sub('''            pufferl->rng_states[buf] + off,
            mask_b.data, mask_stride);''', '''            pufferl->rng_states[buf] + off,
            mask_b.data, mask_stride,
            puf_rng_step_dev, t, (long)sub, (unsigned long long)pufferl->seed);''')

sub('        envs[num_envs].rng = num_envs;\n',
    '        envs[num_envs].rng = puf_mix32((unsigned long long)p->seed * 0x100000001ull\n'
    '            + (unsigned long long)num_envs);\n')

# Envs with their own vector init (maze) set rng themselves from a fixed generator; reseed them.
sub('''    vec->envs = my_vec_init(&num_envs, vec->env_starts,
        vec->env_counts, vk, ek);
''', '''    vec->envs = my_vec_init(&num_envs, vec->env_starts,
        vec->env_counts, vk, ek);
    for (int i = 0; i < num_envs; i++) {
        vec->envs[i].rng = puf_mix32((unsigned long long)p->seed * 0x100000001ull
            + (unsigned long long)i);
    }
''')

sub('''    // Per-buffer persistent RNG states
''', '''    cudaMalloc((void**)&puf_rng_step_dev, sizeof(unsigned long long));
    cudaMemset(puf_rng_step_dev, 0, sizeof(unsigned long long));

    // Per-buffer persistent RNG states
''')

sub('''void rollouts(PuffeRL* p) {
    double t0 = rollout_start(p, 0);''', '''void rollouts(PuffeRL* p) {
    unsigned long long rng_step = (unsigned long long)(p->global_step / p->hypers.total_agents);
    cudaDeviceSynchronize();
    cudaMemcpy(puf_rng_step_dev, &rng_step, sizeof(rng_step), cudaMemcpyHostToDevice);
    double t0 = rollout_start(p, 0);''')

sub('''    PuffeRL* pufferl = create_pufferl(ini, ctx);
    Selfplay selfplay = {0};''', '''    PuffeRL* pufferl = create_pufferl(ini, ctx);
    {
        char init_buf[4096];
        const char* init_path = puf_checkpoint_path_key(ini, "load_model_path", init_buf, sizeof(init_buf));
        if (init_path) {
            pufferl_load_policy(pufferl, 0, init_path);
        }
    }
    Selfplay selfplay = {0};''')

Path(p).write_text(s)
print('patched', p)
