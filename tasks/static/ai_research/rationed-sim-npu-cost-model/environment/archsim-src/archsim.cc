// archsim: the WR-2 timing model.
//
// Reads one or more job cards on standard input (the lowered form of a kernel and a schedule,
// written by the job service) and prints, for each card, one line: the kernel's cycle count, or
// "cap" when the run passes the per-job cap. All arithmetic is on 64-bit integers, so a card
// gives the same count on every host.
//
// The machine is modelled at the level of operations: each DMA transfer, PE pass group and VE
// operation is one event whose duration follows from the mechanisms the architecture manual
// describes (SBUF banking, DMA queues and engines, HBM channels and row buffers, write combining,
// semaphores, the PE array and PSUM, instruction issue, and the vector engine). The values the
// manual leaves open come from machine_params.h.

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <tuple>
#include <vector>

#include <sys/resource.h>
#ifdef __linux__
#include <sys/prctl.h>
#endif

#include "machine_params.h"

#ifdef WR2_MARKS
#include "marks.h"
#endif

typedef int64_t i64;
typedef uint64_t u64;

static const i64 JOB_CAP = 40000000;
static const i64 DMA_LATENCY = 120;
static const i64 DMA_BYTES_PER_CYCLE = 256;
static const i64 BURSTS_IN_FLIGHT = 8;
static const i64 CHANNEL_BYTES_PER_CYCLE = 18;
static const i64 WEIGHT_LOAD_BASE = 128;
static const i64 PSUM_HAZARD_WINDOW = 64;
static const i64 PSUM_BANK_BYTES = 256 * 1024;
static const int PSUM_BANKS = 8;
static const int WAVE_ROWS = 16;

// An analysis build (WR2_ANALYSIS) can replace one mechanism at a time by its ideal form, to show
// which mechanism decides a comparison. The service build has no such option.
struct Ideal {
    bool m[9] = {false, false, false, false, false, false, false, false, false};
};
static Ideal IDEAL;

static int parity32(u64 x) { return __builtin_parityll(x); }

// ---------------------------------------------------------------- M1: SBUF bank of a byte address
static int sbuf_bank(i64 addr) {
    u64 line = (u64)(addr >> 6) & ((1u << 18) - 1);
    int bank = 0;
    for (int b = 0; b < 5; b++) bank |= parity32(line & SB_MASK[b]) << b;
    return bank;
}

// ---------------------------------------------------------------- M3: HBM channel of an address
static int hbm_channel(i64 addr) {
    int ch = 0;
    for (int b = 0; b < 5; b++) {
        int bit = (int)((addr >> (10 + b)) & 1);
        bit ^= parity32((u64)addr & CH_MASK[b]);
        ch |= bit << b;
    }
    return ch;
}

static i64 ceil_div(i64 a, i64 b) { return (a + b - 1) / b; }

// ---------------------------------------------------------------- the card
struct Stream {
    int id = 0, dir = 0, queue = 0, slots = 1, split = 0;
    i64 desc = 4096;
    i64 rows = 0, row_bytes = 0, pitch = 0, run = 0, nruns = 0, hstride = 0, base = 0;
    int depmask = 0;
    std::vector<i64> coef;
    i64 gvocab = 0;
    u64 gtrace = 0;
    i64 sb[4] = {0, 0, 0, 0};
};

struct PeOp {
    int phase = 0, a = -1, b = -1;
    i64 m = 0, n = 0, k = 0;
};

struct VeWork {
    bool present = false;
    int read = -1;  // stream id, or -1 for PSUM
    bool psum = false;
    i64 m = 0, n = 0;
    i64 simple = 0, fma = 0, trans = 0, rrows = 0, rlen = 0, tlines = 0;
};

struct Card {
    std::vector<i64> ext;
    int red = 0;
    int causal_q = -1, causal_kv = -1;
    i64 tq = 0, tkv = 0;
    int ksplit = 1, preload = 0, sync = 1;
    std::vector<Stream> streams;
    std::vector<PeOp> pe;
    VeWork ve, epi;
    int store = -1;
};

static bool read_token(FILE* f, std::string& out) {
    out.clear();
    int c;
    while ((c = fgetc(f)) != EOF && (c == ' ' || c == '\n' || c == '\t' || c == '\r')) {
    }
    if (c == EOF) return false;
    do {
        out.push_back((char)c);
        if (out.size() > 64) return false;
    } while ((c = fgetc(f)) != EOF && !(c == ' ' || c == '\n' || c == '\t' || c == '\r'));
    return true;
}

struct Reader {
    FILE* f;
    bool ok = true;
    std::string tok;
    bool next() { return read_token(f, tok); }
    i64 num() {
        if (!next()) {
            ok = false;
            return 0;
        }
        char* end = nullptr;
        long long v = strtoll(tok.c_str(), &end, 10);
        if (!end || *end != 0) ok = false;
        return (i64)v;
    }
};

// Returns 1 on a card, 0 at the end of input, -1 on a malformed card.
static int parse_card(FILE* f, Card& c) {
    Reader r{f};
    if (!r.next()) return 0;
    if (r.tok != "wr2card") return -1;
    if (r.num() != 1) return -1;
    int nloops = 0;
    while (r.next()) {
        const std::string key = r.tok;
        if (key == "end") return r.ok ? 1 : -1;
        if (key == "loops") {
            nloops = (int)r.num();
            if (nloops < 1 || nloops > 4) return -1;
            c.ext.resize(nloops);
            for (int i = 0; i < nloops; i++) c.ext[i] = r.num();
        } else if (key == "red") {
            c.red = (int)r.num();
        } else if (key == "causal") {
            c.causal_q = (int)r.num();
            c.causal_kv = (int)r.num();
            c.tq = r.num();
            c.tkv = r.num();
        } else if (key == "opts") {
            c.ksplit = (int)r.num();
            c.preload = (int)r.num();
            c.sync = (int)r.num();
        } else if (key == "stream") {
            Stream s;
            s.id = (int)r.num();
            s.dir = (int)r.num();
            s.queue = (int)r.num();
            s.desc = r.num();
            s.slots = (int)r.num();
            s.split = (int)r.num();
            s.rows = r.num();
            s.row_bytes = r.num();
            s.pitch = r.num();
            s.run = r.num();
            s.nruns = r.num();
            s.hstride = r.num();
            s.base = r.num();
            s.depmask = (int)r.num();
            s.coef.resize(nloops);
            for (int i = 0; i < nloops; i++) s.coef[i] = r.num();
            s.gvocab = r.num();
            s.gtrace = (u64)r.num();
            for (int i = 0; i < 4; i++) s.sb[i] = r.num();
            if (s.id != (int)c.streams.size()) return -1;
            c.streams.push_back(s);
        } else if (key == "pe") {
            PeOp p;
            p.phase = (int)r.num();
            p.a = (int)r.num();
            p.b = (int)r.num();
            p.m = r.num();
            p.n = r.num();
            p.k = r.num();
            c.pe.push_back(p);
        } else if (key == "ve" || key == "epi") {
            VeWork w;
            w.present = true;
            w.read = (int)r.num();
            w.psum = r.num() != 0;
            w.m = r.num();
            w.n = r.num();
            w.simple = r.num();
            w.fma = r.num();
            w.trans = r.num();
            w.rrows = r.num();
            w.rlen = r.num();
            w.tlines = r.num();
            if (key == "ve")
                c.ve = w;
            else
                c.epi = w;
        } else if (key == "store") {
            c.store = (int)r.num();
        } else {
            return -1;
        }
        if (!r.ok) return -1;
    }
    return -1;
}

static bool card_sane(const Card& c) {
    if (c.ext.empty()) return false;
    i64 iters = 1;
    for (i64 e : c.ext) {
        if (e < 1 || e > 16384) return false;
        iters *= e;
        if (iters > 16384) return false;
    }
    if (c.ksplit < 1 || c.ksplit > 4 || c.sync < 1 || c.sync > 4) return false;
    const int ns = (int)c.streams.size();
    if (ns < 1 || ns > 8) return false;
    for (const Stream& s : c.streams) {
        if (s.dir < 0 || s.dir > 2 || s.queue < 0 || s.queue > 5) return false;
        if (s.desc < 512 || s.desc > 65536) return false;
        if (s.slots < 1 || s.slots > 4) return false;
        if (s.rows < 1 || s.rows > 4096 || s.row_bytes < 2 || s.row_bytes > 65536) return false;
        if (s.pitch < s.row_bytes || s.pitch > 131072) return false;
        if (s.dir != 2 && (s.run < 2 || s.run > (1 << 24) || s.nruns < 1 || s.nruns > 65536)) return false;
        if (s.base < 0 || s.base > ((i64)1 << 40)) return false;
        for (int i = 0; i < 4; i++)
            if (s.sb[i] < 0 || s.sb[i] >= (16 << 20)) return false;
        if (s.gvocab < 0) return false;
    }
    for (const PeOp& p : c.pe) {
        if (p.a < 0 || p.a >= ns || p.b < 0 || p.b >= ns) return false;
        if (p.m < 1 || p.n < 1 || p.k < 1 || p.m > 4096 || p.n > 4096 || p.k > 8192) return false;
    }
    if (c.epi.present && c.epi.read >= ns) return false;
    if (c.store < 0 || c.store >= ns || c.streams[c.store].dir != 1) return false;
    return true;
}

// ---------------------------------------------------------------- M1: conflict stall of a read
static std::map<std::tuple<i64, i64, i64, i64>, i64> g_conflict_memo;

static i64 conflict_cycles(i64 base, i64 rows, i64 row_bytes, i64 pitch) {
    if (IDEAL.m[1]) return 0;
    auto key = std::make_tuple(base, rows, row_bytes, pitch);
    auto it = g_conflict_memo.find(key);
    if (it != g_conflict_memo.end()) return it->second;
    const i64 lines = ceil_div(row_bytes, 64);
    i64 extra = 0;
    int count[32];
    for (i64 r0 = 0; r0 < rows; r0 += WAVE_ROWS) {
        const i64 r1 = std::min(rows, r0 + WAVE_ROWS);
        for (i64 c = 0; c < lines; c++) {
            memset(count, 0, sizeof(count));
            int top = 0;
            for (i64 r = r0; r < r1; r++) {
                int b = sbuf_bank(base + r * pitch + c * 64);
                if (++count[b] > top) top = count[b];
            }
            extra += top - 1;
        }
    }
    g_conflict_memo[key] = extra;
    return extra;
}

// ---------------------------------------------------------------- the simulation
struct Interval {
    i64 start, end;
    int queue, dir;
};

struct WcEntry {
    i64 line, bytes, touch, seq;
};

struct Sim {
    const Card& c;
    i64 scalar = 0;
    i64 pe_free = 0, ve_free = 0;
    i64 qfree[6] = {0, 0, 0, 0, 0, 0};
    std::vector<Interval> eng[2];
    Interval last_pruned[2] = {{-1, -1, -1, -1}, {-1, -1, -1, -1}};
    std::vector<i64> pe_starts, ve_starts, q_starts[6];
    std::vector<WcEntry> wc;
    i64 wc_seq = 0;
    i64 end_time = 0;
    bool capped = false;
    std::map<std::tuple<int, i64, i64, i64>, i64> hbm_memo;

    explicit Sim(const Card& card) : c(card) {}

    void finish_at(i64 t) {
        if (t > end_time) end_time = t;
        if (t > JOB_CAP) capped = true;
    }

    // ------------------------------------------------ M7: issue through a bounded queue
    i64 issue(std::vector<i64>& starts, int depth, i64 cost) {
        const size_t n = starts.size();
        if (!IDEAL.m[7] && (i64)n >= depth) scalar = std::max(scalar, starts[n - depth]);
        if (!IDEAL.m[7]) scalar += cost;
        return scalar;
    }

    // ------------------------------------------------ M5: a semaphore wait
    i64 wake(i64 reach, i64 deps) {
        if (deps <= reach) return reach;
        if (IDEAL.m[5]) return deps;
        const i64 waited = deps - reach;
        return deps + (waited <= SPIN_WINDOW ? WAKE_SPIN : WAKE_PARKED);
    }

    // ------------------------------------------------ M3: refresh stalls inside [t, t + d)
    i64 with_refresh(i64 t, i64 d) {
        if (IDEAL.m[3]) return d;
        i64 k = 0;
        for (int it = 0; it < 64; it++) {
            const i64 nk = (t + d + k * REFRESH_CYCLES) / REFRESH_INTERVAL - t / REFRESH_INTERVAL;
            if (nk == k) break;
            k = nk;
        }
        return d + k * REFRESH_CYCLES;
    }

    // ------------------------------------------------ M2: descriptors and bursts of a transfer
    void descriptors(const Stream& s, i64 nruns, i64 desc_bytes, i64& ndesc, i64& nbursts) const {
        const i64 merge = IDEAL.m[2] ? ((i64)1 << 40) : MERGE_LIMIT;
        const i64 group = std::max<i64>(1, merge / desc_bytes);
        const bool contiguous = s.gvocab == 0 && s.hstride == s.run;
        if (contiguous) {
            const i64 d = ceil_div(s.run * nruns, desc_bytes);
            ndesc = d;
            nbursts = ceil_div(d, group);
        } else {
            const i64 d = ceil_div(s.run, desc_bytes);
            ndesc = d * nruns;
            nbursts = ceil_div(d, group) * nruns;
        }
    }

    u64 gather_row(const Stream& s, i64 u) const {
        u64 z = s.gtrace + 0x9E3779B97F4A7C15ull * (u64)(u + 1);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
        z ^= z >> 31;
        const u64 hot = (u64)std::max<i64>(1, s.gvocab / 64);
        if (((z >> 40) & 3) == 0) return (z & 0xFFFFFFFFull) % hot;
        return (z & 0xFFFFFFFFull) % (u64)s.gvocab;
    }

    // ------------------------------------------------ M3: channel time of a transfer
    i64 hbm_time(const Stream& s, i64 addr0, i64 run0, i64 nruns, i64 tile_linear) {
        const bool memo = s.gvocab == 0;
        auto key = std::make_tuple(s.id, addr0, run0, nruns);
        if (memo) {
            auto it = hbm_memo.find(key);
            if (it != hbm_memo.end()) return it->second;
        }
        i64 load[32];
        i64 open[32];
        for (int i = 0; i < 32; i++) {
            load[i] = 0;
            open[i] = -1;
        }
        for (i64 r = 0; r < nruns; r++) {
            i64 a;
            if (s.gvocab > 0)
                a = s.base + (i64)gather_row(s, tile_linear * s.nruns + run0 + r) * s.hstride;
            else
                a = addr0 + (run0 + r) * s.hstride;
            const i64 e = a + s.run;
            i64 p = a;
            while (p < e) {
                const i64 seg = p >> 10;
                const i64 q = std::min(e, (seg + 1) << 10);
                const int ch = IDEAL.m[3] ? (int)(seg & 31) : hbm_channel(p);
                load[ch] += ceil_div(q - p, CHANNEL_BYTES_PER_CYCLE);
                if (open[ch] != seg) {
                    if (!IDEAL.m[3]) load[ch] += ROW_MISS;
                    open[ch] = seg;
                }
                p = q;
            }
        }
        i64 top = 0;
        if (IDEAL.m[3]) {
            i64 total = 0;
            for (int i = 0; i < 32; i++) total += load[i];
            top = ceil_div(total, 32);
        } else {
            for (int i = 0; i < 32; i++) top = std::max(top, load[i]);
        }
        if (memo) hbm_memo[key] = top;
        return top;
    }

    // ------------------------------------------------ M4: write combining for one store
    i64 combine(const Stream& s, i64 addr0, i64 now) {
        if (IDEAL.m[4]) return 0;
        i64 rmw = 0;
        for (size_t i = 0; i < wc.size();) {
            if (now - wc[i].touch > WC_TIMEOUT) {
                rmw++;
                wc.erase(wc.begin() + (i64)i);
            } else {
                i++;
            }
        }
        for (i64 r = 0; r < s.nruns; r++) {
            const i64 a = addr0 + r * s.hstride;
            const i64 e = a + s.run;
            const i64 first = a >> 6, last = (e - 1) >> 6;
            i64 parts[2][2];
            int np = 0;
            if (first == last) {
                if (!(a % 64 == 0 && s.run == 64)) {
                    parts[np][0] = first;
                    parts[np][1] = e - a;
                    np++;
                }
            } else {
                if (a % 64 != 0) {
                    parts[np][0] = first;
                    parts[np][1] = ((first + 1) << 6) - a;
                    np++;
                }
                if (e % 64 != 0) {
                    parts[np][0] = last;
                    parts[np][1] = e - (last << 6);
                    np++;
                }
            }
            for (int k = 0; k < np; k++) {
                const i64 line = parts[k][0], bytes = parts[k][1];
                bool found = false;
                for (size_t i = 0; i < wc.size(); i++) {
                    if (wc[i].line == line) {
                        found = true;
                        wc[i].bytes += bytes;
                        wc[i].touch = now;
                        if (wc[i].bytes >= 64) wc.erase(wc.begin() + (i64)i);
                        break;
                    }
                }
                if (found) continue;
                if ((i64)wc.size() >= WC_ENTRIES) {
                    size_t victim = 0;
                    for (size_t i = 1; i < wc.size(); i++) {
                        const bool older = WC_LRU ? wc[i].touch < wc[victim].touch : wc[i].seq < wc[victim].seq;
                        if (older) victim = i;
                    }
                    wc.erase(wc.begin() + (i64)victim);
                    rmw++;
                }
                wc.push_back({line, bytes, now, wc_seq++});
            }
        }
        return rmw;
    }

    bool other_busy(int e, i64 t0, i64 t1) const {
        const std::vector<Interval>& o = eng[1 - e];
        for (const Interval& iv : o)
            if (iv.start < t1 && iv.end > t0) return true;
        return false;
    }

    // Place a transfer on its DMA engine at the earliest gap at or after `ready`.
    i64 place(int e, int q, int dir, i64 ready, i64 eng_t, i64 hbm_t, i64 extra) {
        std::vector<Interval>& iv = eng[e];
        // prune intervals no later transfer can touch
        while (iv.size() > 1 && iv[0].end < scalar && iv[1].end < scalar) {
            last_pruned[e] = iv[0];
            iv.erase(iv.begin());
        }
        auto duration = [&](i64 t, const Interval* pred) {
            const i64 single = std::max(eng_t, hbm_t);
            const bool shared = !IDEAL.m[3] && other_busy(e, t, t + single);
            i64 d = std::max(eng_t, shared ? 2 * hbm_t : hbm_t) + DMA_LATENCY + extra;
            if (pred && pred->queue >= 0) {
                if (pred->queue != q && !IDEAL.m[2]) d += QUEUE_SWITCH;
                if (pred->dir != dir && !IDEAL.m[3]) d += TURNAROUND;
            }
            return with_refresh(t, d);
        };
        const Interval* pred = last_pruned[e].queue >= 0 ? &last_pruned[e] : nullptr;
        i64 prev_end = pred ? pred->end : 0;
        size_t pos = 0;
        for (; pos < iv.size(); pos++) {
            const i64 gs = std::max(ready, prev_end);
            if (gs < iv[pos].start) {
                const i64 d = duration(gs, pred);
                if (gs + d <= iv[pos].start) {
                    iv.insert(iv.begin() + (i64)pos, Interval{gs, gs + d, q, dir});
                    return gs + d;
                }
            }
            prev_end = std::max(prev_end, iv[pos].end);
            pred = &iv[pos];
        }
        const i64 gs = std::max(ready, prev_end);
        const i64 d = duration(gs, pred);
        iv.push_back(Interval{gs, gs + d, q, dir});
        return gs + d;
    }

    // One DMA transfer: part `part` of `parts` of a tile of stream s. Returns its finish time.
    i64 transfer(const Stream& s, i64 addr0, i64 tile_linear, int part, int parts, i64 deps) {
        const i64 nr = s.nruns / parts;
        const i64 r0 = nr * part;
        i64 ndesc = 0, nbursts = 0;
        descriptors(s, nr, s.desc, ndesc, nbursts);
        const i64 issue_done = issue(q_starts[s.queue], QD_DMA, ISSUE_CYCLES + ndesc * DESC_GEN);
        const i64 reach = std::max(issue_done, qfree[s.queue]);
        const i64 ready = wake(reach, deps);
        const i64 bytes = nr * s.run;
        const i64 eng_t = (IDEAL.m[2] ? 0 : ceil_div(nbursts * BURST_OVERHEAD, BURSTS_IN_FLIGHT)) + ceil_div(bytes, DMA_BYTES_PER_CYCLE);
        const i64 hbm_t = hbm_time(s, addr0, r0, nr, tile_linear);
        i64 extra = 0;
        if (s.dir == 1) {
            Stream sub = s;
            sub.nruns = nr;
            extra = combine(sub, addr0 + r0 * s.hstride, ready) * (ROW_MISS + 8);
        }
        const int e = QUEUE_ENGINE[s.queue];
        const i64 fin = place(e, s.queue, s.dir == 1 ? 1 : 0, ready, eng_t, hbm_t, extra);
        q_starts[s.queue].push_back(fin);  // the queue entry frees when the transfer completes
        qfree[s.queue] = fin;
        finish_at(fin);
        return fin;
    }

    i64 ve_cycles(const VeWork& w, int parts) {
        const i64 trans_rate = IDEAL.m[8] ? 1 : TRANS_RATE;
        const i64 red_lat = IDEAL.m[8] ? 0 : RED_LATENCY;
        const i64 tr_line = IDEAL.m[8] ? 1 : TRANSPOSE_LINE;
        i64 t = ceil_div(w.simple / parts, 64) + ceil_div(w.fma / parts, 64) +
                ceil_div(w.trans / parts, 64) * trans_rate;
        if (w.rrows > 0) {
            const i64 rr = std::max<i64>(1, w.rrows / parts);
            i64 levels = 0;
            while (((i64)1 << levels) < std::min<i64>(w.rlen, 64)) levels++;
            t += rr * ceil_div(w.rlen, 64) + ceil_div(rr, 4) * levels * red_lat;
        }
        t += (w.tlines / parts) * tr_line;
        return std::max<i64>(t, 1);
    }

    i64 run() {
        const Card& k = c;
        const int L = (int)k.ext.size();
        const int ns = (int)k.streams.size();
        const int sync = k.sync;
        std::vector<i64> idx(L, 0), prev(L, -1);
        // per stream state
        std::vector<std::vector<i64>> tile_key(ns);
        std::vector<i64> loads(ns, 0);
        std::vector<std::vector<i64>> part_done(ns, std::vector<i64>(4, 0));
        std::vector<std::vector<i64>> slot_release(ns, std::vector<i64>(4, 0));
        std::vector<int> cur_slot(ns, 0);
        std::vector<i64> cur_addr(ns, 0), cur_linear(ns, 0);
        std::vector<i64> psum_release(PSUM_BANKS, 0);
        i64 out_release[2] = {0, 0};
        i64 outputs = 0;
        i64 last_pe = 0;
        bool output_open = false;
        i64 total = 1;
        for (i64 e : k.ext) total *= e;

        for (i64 it = 0; it < total; it++) {
            if (capped) return -1;
            // index vector, outermost first
            i64 rem = it;
            for (int l = L - 1; l >= 0; l--) {
                idx[l] = rem % k.ext[l];
                rem /= k.ext[l];
            }
            if (k.causal_q >= 0) {
                const i64 qi = idx[k.causal_q], kvi = idx[k.causal_kv];
                if (kvi * k.tkv > qi * k.tq + k.tq - 1) continue;
            }
            int changed = 0;
            for (int l = 0; l < L; l++)
                if (idx[l] != prev[l]) changed++;
            prev = idx;
            if (!IDEAL.m[7]) scalar += LOOP_OVERHEAD * changed;

            // loads
            for (int si = 0; si < ns; si++) {
                const Stream& s = k.streams[si];
                if (s.dir != 0) continue;
                std::vector<i64> key;
                for (int l = 0; l < L; l++)
                    if (s.depmask & (1 << l)) key.push_back(idx[l]);
                if (loads[si] > 0 && key == tile_key[si]) continue;
                tile_key[si] = key;
                const int slot = (int)(loads[si] % s.slots);
                loads[si]++;
                cur_slot[si] = slot;
                i64 addr = s.base, linear = 0;
                for (int l = 0; l < L; l++) {
                    if (s.depmask & (1 << l)) {
                        addr += idx[l] * s.coef[l];
                        linear = linear * k.ext[l] + idx[l];
                    }
                }
                cur_addr[si] = addr;
                cur_linear[si] = linear;
                const i64 deps = slot_release[si][slot];
                slot_release[si][slot] = 0;
                const int parts = s.split ? sync : 1;
                for (int p = 0; p < 4; p++) part_done[si][p] = 0;
                for (int p = 0; p < parts; p++)
                    part_done[si][p] = transfer(s, addr, linear, p, parts, deps);
                for (int p = parts; p < 4; p++) part_done[si][p] = part_done[si][parts - 1];
                if (capped) return -1;
            }

            // does this iteration complete an output tile?
            bool completes = true;
            for (int l = 0; l < L; l++) {
                if (!(k.red & (1 << l))) continue;
                i64 lastv = k.ext[l] - 1;
                if (l == k.causal_kv && k.causal_q >= 0)
                    lastv = std::min(lastv, (idx[k.causal_q] * k.tq + k.tq - 1) / k.tkv);
                if (idx[l] != lastv) completes = false;
            }
            bool first_of_output = !output_open;
            output_open = true;

            // PSUM banks the current output uses
            int banks_per = 1;
            i64 bank0 = 0;
            if (!k.pe.empty()) {
                const PeOp& po = k.pe.back();
                const i64 bytes = po.m * po.n * 4 * k.ksplit;
                banks_per = (int)std::min<i64>(PSUM_BANKS, ceil_div(bytes, PSUM_BANK_BYTES));
                bank0 = (outputs * banks_per) % PSUM_BANKS;
            }

            i64 ve_done = 0;
            for (int ph = 0; ph < 2; ph++) {
                for (const PeOp& po : k.pe) {
                    if (po.phase != ph) continue;
                    const Stream& sa = k.streams[po.a];
                    const Stream& sb = k.streams[po.b];
                    const int parts = (sa.dir == 0 && sa.split) ? sync : 1;
                    i64 bdeps = 0;
                    if (sb.dir == 0)
                        for (int p = 0; p < 4; p++) bdeps = std::max(bdeps, part_done[po.b][p]);
                    i64 psum_deps = 0;
                    if (first_of_output && ph == (k.pe.back().phase))
                        for (int b = 0; b < banks_per; b++)
                            psum_deps = std::max(psum_deps, psum_release[(bank0 + b) % PSUM_BANKS]);
                    const i64 m_part = po.m / parts;
                    const i64 passes_n = ceil_div(po.n, 64), passes_k = ceil_div(po.k, 128);
                    const i64 passes = passes_n * passes_k;
                    const i64 a_base = sa.dir == 2 ? sa.sb[0] : sa.sb[cur_slot[po.a]];
                    const i64 b_base = sb.dir == 2 ? sb.sb[0] : sb.sb[cur_slot[po.b]];
                    // weight loads hidden by preload (M6, with the M1 bank groups)
                    const i64 wload = IDEAL.m[6] ? 0 : WEIGHT_LOAD_BASE + WEIGHT_LOAD_EXTRA;
                    i64 paid = passes;
                    if (k.preload && passes > 1) {
                        const int ga = sbuf_bank(a_base) >> 3;
                        i64 hidden = 0;
                        i64 p = 0;
                        for (i64 nb = 0; nb < passes_n; nb++) {
                            for (i64 kb = 0; kb < passes_k; kb++, p++) {
                                if (p == 0) continue;
                                const i64 addr = b_base + kb * 128 * sb.pitch + nb * 64 * 2;
                                if (IDEAL.m[1] || (sbuf_bank(addr) >> 3) != ga) hidden++;
                            }
                        }
                        paid = passes - hidden;
                    }
                    const i64 fd = IDEAL.m[6] ? 0 : FILL_DRAIN;
                    for (int p = 0; p < parts; p++) {
                        i64 deps = std::max(bdeps, psum_deps);
                        if (sa.dir == 0) deps = std::max(deps, part_done[po.a][p]);
                        if (ph == 1) deps = std::max(deps, ve_done);
                        const i64 stall =
                            passes_n * conflict_cycles(a_base + p * m_part * sa.pitch, m_part, sa.row_bytes, sa.pitch) / 4;
                        const i64 dur = passes * (m_part + fd) + paid * wload + stall;
                        const i64 issue_done = issue(pe_starts, QD_PE, ISSUE_CYCLES);
                        const i64 reach = std::max(issue_done, pe_free);
                        const i64 start = wake(reach, deps);
                        pe_starts.push_back(start);
                        pe_free = start + dur;
                        finish_at(pe_free);
                        last_pe = pe_free;
                    }
                    // the operands' slots are released when the PE is done with them
                    if (sa.dir == 0)
                        slot_release[po.a][cur_slot[po.a]] = std::max(slot_release[po.a][cur_slot[po.a]], pe_free);
                    if (sb.dir == 0)
                        slot_release[po.b][cur_slot[po.b]] = std::max(slot_release[po.b][cur_slot[po.b]], pe_free);
                }
                if (ph == 0 && k.ve.present) {
                    const i64 dur = ve_cycles(k.ve, 1);
                    const i64 issue_done = issue(ve_starts, QD_VE, ISSUE_CYCLES);
                    const i64 reach = std::max(issue_done, ve_free);
                    const i64 start = wake(reach, last_pe);
                    ve_starts.push_back(start);
                    ve_free = start + dur;
                    finish_at(ve_free);
                    ve_done = ve_free;
                }
            }
            if (capped) return -1;

            if (!completes) continue;
            output_open = false;
            // epilogue on the VE, then the store
            const Stream& so = k.streams[k.store];
            const int oslot = (int)(outputs % 2);
            const VeWork& w = k.epi;
            int parts = 1;
            if (!w.psum && w.read >= 0 && k.streams[w.read].split) parts = sync;
            i64 epi_done = 0;
            for (int p = 0; p < parts; p++) {
                i64 deps = out_release[oslot];
                i64 stall = 0;
                i64 dur = ve_cycles(w, parts);
                if (w.psum) {
                    deps = std::max(deps, last_pe);
                    dur += ceil_div(w.m * w.n, 64) * k.ksplit;
                    if (w.read >= 0) deps = std::max(deps, part_done[w.read][p]);
                } else {
                    for (int si = 0; si < ns; si++)
                        if (k.streams[si].dir == 0) deps = std::max(deps, part_done[si][p]);
                }
                if (w.read >= 0) {
                    const Stream& sr = k.streams[w.read];
                    const i64 rows_part = sr.rows / parts;
                    stall = conflict_cycles(sr.sb[cur_slot[w.read]] + p * rows_part * sr.pitch, rows_part, sr.row_bytes,
                                            sr.pitch);
                }
                const i64 issue_done = issue(ve_starts, QD_VE, ISSUE_CYCLES);
                const i64 reach = std::max(issue_done, ve_free);
                i64 start = wake(reach, deps);
                if (w.psum && k.ksplit == 1 && !IDEAL.m[6] && start < last_pe + PSUM_HAZARD_WINDOW) start += PSUM_HAZARD;
                ve_starts.push_back(start);
                ve_free = start + dur + stall;
                finish_at(ve_free);
                epi_done = ve_free;
            }
            for (int si = 0; si < ns; si++) {
                if (k.streams[si].dir != 0) continue;
                if (!w.psum || si == w.read)
                    slot_release[si][cur_slot[si]] = std::max(slot_release[si][cur_slot[si]], epi_done);
            }
            if (w.psum)
                for (int b = 0; b < banks_per; b++)
                    psum_release[(bank0 + b) % PSUM_BANKS] = std::max(psum_release[(bank0 + b) % PSUM_BANKS], epi_done);
            // store the output tile
            i64 oaddr = so.base, olinear = 0;
            for (int l = 0; l < L; l++) {
                if (so.depmask & (1 << l)) {
                    oaddr += idx[l] * so.coef[l];
                    olinear = olinear * k.ext[l] + idx[l];
                }
            }
            const i64 fin = transfer(so, oaddr, olinear, 0, 1, epi_done);
            out_release[oslot] = fin;
            outputs++;
            if (capped) return -1;
        }
        // lines still waiting in the write-combining buffer are written back at the end
        const i64 flush = IDEAL.m[4] ? 0 : (i64)wc.size() * (ROW_MISS + 8);
        finish_at(end_time + flush);
        if (capped) return -1;
        return end_time;
    }

};

static void harden() {
#ifdef __linux__
    prctl(PR_SET_DUMPABLE, 0, 0, 0, 0);
#endif
    struct rlimit no_core = {0, 0};
    setrlimit(RLIMIT_CORE, &no_core);
}

int main(int argc, char** argv) {
    harden();
#ifdef WR2_MARKS
    wr2_marks_touch();
#endif
#ifdef WR2_ANALYSIS
    for (int i = 1; i < argc; i++) {
        if (strncmp(argv[i], "--ideal=", 8) == 0) {
            int m = atoi(argv[i] + 8);
            if (m >= 1 && m <= 8) IDEAL.m[m] = true;
        }
    }
#else
    (void)argc;
    (void)argv;
#endif
    for (;;) {
        Card card;
        const int r = parse_card(stdin, card);
        if (r == 0) break;
        if (r < 0 || !card_sane(card)) {
            printf("bad\n");
            fflush(stdout);
            return 2;
        }
        g_conflict_memo.clear();
        Sim sim(card);
        const i64 cycles = sim.run();
        if (cycles < 0)
            printf("cap\n");
        else
            printf("%lld\n", (long long)cycles);
        fflush(stdout);
    }
    return 0;
}
