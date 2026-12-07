#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum Method { Q_LAMBDA, TREE_BACKUP, RETRACE, TRUNCATED_IS, GQ, EMPHATIC, RBIS, LSTD };

static double sparse_dot(const double *theta, const int32_t *index,
                         const double *value, int slots) {
    double result = 0.0;
    for (int slot = 0; slot < slots; ++slot) {
        result += theta[index[slot]] * value[slot];
    }
    return result;
}

static void policy_at(double *policy, const double *recorded, const double *theta,
                      const int32_t *index, const double *value, int actions, int slots) {
    if (recorded) {
        memcpy(policy, recorded, actions * sizeof(double));
        return;
    }
    double largest = -INFINITY;
    for (int action = 0; action < actions; ++action) {
        double score = sparse_dot(theta, index + action * slots, value + action * slots, slots);
        policy[action] = score;
        if (isnan(score) || score > largest) largest = score;
    }
    int ties = 0;
    for (int action = 0; action < actions; ++action) {
        policy[action] = policy[action] >= largest - 1e-12;
        ties += (int)policy[action];
    }
    for (int action = 0; action < actions; ++action) {
        policy[action] /= ties;
    }
}

static double bootstrap(const double *theta, const int32_t *index, const double *value,
                        const double *policy, int actions, int slots) {
    double result = 0.0;
    for (int action = 0; action < actions; ++action) {
        result += policy[action] * sparse_dot(theta, index + action * slots, value + action * slots, slots);
    }
    return result;
}

static void lstd_accumulate(double *matrix, double *response, const double *trace,
                            double *diff, int32_t *marks, int32_t *columns, int step, int dimension,
                            const int32_t *taken_i, const double *taken_v,
                            const int32_t *next_i, const double *next_v, const double *policy,
                            int actions, int slots, double discount, double reward) {
    int touched = 0;
    for (int slot = 0; slot < slots; ++slot) {
        int col = taken_i[slot];
        if (marks[col] != step) {
            columns[touched++] = col;
            marks[col] = step;
            diff[col] = 0.0;
        }
        diff[col] += taken_v[slot];
    }
    for (int action = 0; action < actions; ++action) {
        for (int slot = 0; slot < slots; ++slot) {
            int raw = action * slots + slot;
            int col = next_i[raw];
            if (marks[col] != step) {
                columns[touched++] = col;
                marks[col] = step;
                diff[col] = 0.0;
            }
            diff[col] += -discount * (next_v[raw] * policy[action]);
        }
    }
    int keep = 0;
    for (int entry = 0; entry < touched; ++entry) {
        if (diff[columns[entry]] != 0.0) columns[keep++] = columns[entry];
    }
    for (int row = 0; row < dimension; ++row) {
        if (trace[row] == 0.0) continue;
        response[row] += trace[row] * reward;
        double *destination = matrix + (size_t)row * dimension;
        for (int entry = 0; entry < keep; ++entry) {
            int col = columns[entry];
            destination[col] += trace[row] * diff[col];
        }
    }
}

static void rbis_episode(int length, int actions, int slots, const int32_t *index,
                         const double *value, const double *behavior, const double *target,
                         const int64_t *taken, const double *reward, const double *discount,
                         double *theta, double alpha, double log_lam, double log_min) {
    int starts[length + 1];
    double log_discount[length + 1], log_ratio[length + 1], weight[length + 1];
    double policy[actions];
    int active = 0;
    for (int step = 0; step < length; ++step) {
        int action = (int)taken[step];
        const int32_t *taken_i = index + ((size_t)step * actions + action) * slots;
        const double *taken_v = value + ((size_t)step * actions + action) * slots;
        double log_change = 0.0, log_factor = 0.0;
        if (step) {
            size_t offset = (size_t)step * actions;
            policy_at(policy, target ? target + offset : NULL, theta, index + offset * slots,
                      value + offset * slots, actions, slots);
            double ratio = policy[action] / behavior[offset + action];
            log_change = ratio > 0 ? log(ratio) : -INFINITY;
            log_factor = log(fmax(discount[step - 1], 1e-300));
        }
        int keep = 0;
        for (int entry = 0; entry < active; ++entry) {
            double accumulated_discount = log_discount[entry] + log_factor;
            double accumulated_ratio = log_ratio[entry] + log_change;
            double log_weight = accumulated_discount + fmin((step - starts[entry]) * log_lam, accumulated_ratio);
            if (log_weight >= log_min) {
                starts[keep] = starts[entry];
                log_discount[keep] = accumulated_discount;
                log_ratio[keep] = accumulated_ratio;
                weight[keep] = exp(log_weight);
                ++keep;
            }
        }
        starts[keep] = step;
        log_discount[keep] = 0.0;
        log_ratio[keep] = 0.0;
        weight[keep] = 1.0;
        active = keep + 1;
        size_t next = (size_t)(step + 1) * actions;
        policy_at(policy, target ? target + next : NULL, theta, index + next * slots,
                  value + next * slots, actions, slots);
        double delta = reward[step] + discount[step] * bootstrap(theta, index + next * slots,
                       value + next * slots, policy, actions, slots) - sparse_dot(theta, taken_i, taken_v, slots);
        double gain = alpha * delta;
        for (int entry = 0; entry < active; ++entry) {
            int origin = starts[entry];
            size_t offset = ((size_t)origin * actions + taken[origin]) * slots;
            for (int slot = 0; slot < slots; ++slot) {
                theta[index[offset + slot]] += gain * (weight[entry] * value[offset + slot]);
            }
        }
    }
}

void replay_episode(int method, int length, int dimension, int actions, int slots,
                    const int32_t *index, const double *value, const double *behavior,
                    const double *target, const int64_t *taken, const double *reward,
                    const double *discount, double *theta, double *secondary,
                    double *matrix, double *response, double alpha, double beta,
                    double lam, double limit, double log_lam, double log_min, int clipped_lstd) {
    if (method == RBIS) {
        rbis_episode(length, actions, slots, index, value, behavior, target, taken, reward,
                     discount, theta, alpha, log_lam, log_min);
        return;
    }
    double trace[dimension], policy[actions];
    memset(trace, 0, dimension * sizeof(double));
    double difference[method == LSTD ? dimension : 1];
    int32_t marks[method == LSTD ? dimension : 1], columns[method == LSTD ? dimension : 1];
    if (method == LSTD) {
        for (int col = 0; col < dimension; ++col) marks[col] = -1;
    }
    double followon = 0.0;
    for (int step = 0; step < length; ++step) {
        int action = (int)taken[step];
        size_t now = (size_t)step * actions;
        size_t next = now + actions;
        const int32_t *taken_i = index + (now + action) * slots;
        const double *taken_v = value + (now + action) * slots;
        const int32_t *next_i = index + next * slots;
        const double *next_v = value + next * slots;
        double emphasis = 1.0;
        if (step) {
            policy_at(policy, target ? target + now : NULL, theta, index + now * slots,
                      value + now * slots, actions, slots);
            double prob = policy[action];
            double ratio = prob / behavior[now + action];
            double coeff = lam * ratio;
            switch (method) {
                case Q_LAMBDA: coeff = lam; break;
                case TREE_BACKUP: coeff = lam * prob; break;
                case RETRACE: coeff = lam * fmin(1.0, ratio); break;
                case TRUNCATED_IS: coeff = lam * fmin(2.0, ratio); break;
                case LSTD: if (clipped_lstd) coeff = lam * fmin(1.0, ratio); break;
                case EMPHATIC:
                    followon = fmin(1.0 + discount[step - 1] * ratio * followon, limit);
                    break;
            }
            double decay = discount[step - 1] * coeff;
            for (int coord = 0; coord < dimension; ++coord) trace[coord] *= decay;
        } else {
            followon = 1.0;
        }
        if (method == EMPHATIC) emphasis = lam + (1.0 - lam) * followon;
        for (int slot = 0; slot < slots; ++slot) trace[taken_i[slot]] += emphasis * taken_v[slot];
        policy_at(policy, target ? target + next : NULL, theta, next_i, next_v, actions, slots);
        if (method == LSTD) {
            lstd_accumulate(matrix, response, trace, difference, marks, columns, step, dimension,
                            taken_i, taken_v, next_i, next_v, policy, actions, slots, discount[step], reward[step]);
            continue;
        }
        double delta = reward[step] + discount[step] * bootstrap(theta, next_i, next_v, policy, actions, slots) -
                       sparse_dot(theta, taken_i, taken_v, slots);
        double gain = alpha * delta;
        for (int coord = 0; coord < dimension; ++coord) theta[coord] += gain * trace[coord];
        if (method == GQ) {
            double secondary_trace = 0.0;
            for (int coord = 0; coord < dimension; ++coord) secondary_trace += secondary[coord] * trace[coord];
            double secondary_phi = sparse_dot(secondary, taken_i, taken_v, slots);
            double gradient = -alpha * discount[step] * (1.0 - lam) * secondary_trace;
            for (int next_action = 0; next_action < actions; ++next_action) {
                for (int slot = 0; slot < slots; ++slot) {
                    int offset = next_action * slots + slot;
                    theta[next_i[offset]] += gradient * (next_v[offset] * policy[next_action]);
                }
            }
            for (int coord = 0; coord < dimension; ++coord) secondary[coord] += beta * delta * trace[coord];
            for (int slot = 0; slot < slots; ++slot) secondary[taken_i[slot]] += -beta * secondary_phi * taken_v[slot];
        }
    }
}
