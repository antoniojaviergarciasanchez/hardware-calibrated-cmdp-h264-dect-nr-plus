#include "cmdp.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

/* All retained states are owned by this workspace. Moving a node moves its
 * queue pointers; it does not clone their storage. The initial input is cloned
 * once and never modified. The two beams and candidate live on the heap. */
typedef struct {
    cmdp_state state;
    cmdp_action last;
    double score;
    double ties[CMDP_MAX_HORIZON][3];
    unsigned path[CMDP_MAX_HORIZON];
    unsigned depth;
} beam_node;

typedef struct {
    beam_node first[CMDP_MAX_WIDTH];
    beam_node second[CMDP_MAX_WIDTH];
    beam_node candidate;
} beam_workspace;

static bool action_valid(const cmdp_action *action)
{
    return action != NULL && action->bitrate_kbps > 0 &&
           action->frame_rate_fps > 0 && action->gop_images > 0 &&
           action->aggregation_records > 0 &&
           action->recovery_mode >= CMDP_RETAIN &&
           action->recovery_mode <= CMDP_IDR_GATED;
}

static bool weights_valid(const cmdp_config *config)
{
    double sum = 0.0;
    if (config == NULL) {
        return false;
    }
    for (size_t i = 0; i < 5; ++i) {
        if (!isfinite(config->change_weights[i]) || config->change_weights[i] < 0.0) {
            return false;
        }
        sum += config->change_weights[i];
    }
    if (fabs(sum - 1.0) > 1e-12) {
        return false;
    }
    for (size_t i = 0; i < 4; ++i) {
        if (!isfinite(config->change_ranges[i]) || config->change_ranges[i] <= 0.0) {
            return false;
        }
    }
    return isfinite(config->quality_weight) && config->quality_weight >= 0.0 &&
           isfinite(config->latency_weight) && config->latency_weight >= 0.0 &&
           isfinite(config->age_weight) && config->age_weight >= 0.0 &&
           isfinite(config->undecodable_weight) && config->undecodable_weight >= 0.0 &&
           isfinite(config->change_weight) && config->change_weight >= 0.0 &&
           isfinite(config->quality_norm) && config->quality_norm > 0.0 &&
           isfinite(config->latency_norm) && config->latency_norm > 0.0 &&
           isfinite(config->age_norm) && config->age_norm > 0.0;
}

bool cmdp_feasible(const cmdp_outcome *outcome, const cmdp_config *config)
{
    if (outcome == NULL || config == NULL) {
        return false;
    }
    return outcome->decoded_images > 0 && outcome->invalid_forwarded == 0 &&
           isfinite(outcome->decodable_fraction) &&
           outcome->decodable_fraction >= 1.0 - 1e-12 &&
           isfinite(outcome->latency_ms) &&
           outcome->latency_ms <= config->latency_max_ms &&
           isfinite(outcome->queue_pressure) &&
           outcome->queue_pressure <= config->occupancy_threshold &&
           isfinite(outcome->cpu_cost) && outcome->cpu_cost <= config->cpu_cost_max;
}

double cmdp_action_change(const cmdp_action *previous, const cmdp_action *action,
                          const cmdp_config *config)
{
    double components[5];
    double total = 0.0;
    if (!action_valid(previous) || !action_valid(action) || !weights_valid(config)) {
        return NAN;
    }
    components[0] = fabs((double)action->bitrate_kbps - (double)previous->bitrate_kbps) /
                    config->change_ranges[0];
    components[1] = fabs((double)action->frame_rate_fps - (double)previous->frame_rate_fps) /
                    config->change_ranges[1];
    components[2] = fabs((double)action->gop_images - (double)previous->gop_images) /
                    config->change_ranges[2];
    components[3] = fabs((double)action->aggregation_records - (double)previous->aggregation_records) /
                    config->change_ranges[3];
    components[4] = previous->recovery_mode != action->recovery_mode ? 1.0 : 0.0;
    /* Keep the Python generator-sum order; do not enable fast-math. */
    for (size_t i = 0; i < 5; ++i) {
        const double term = config->change_weights[i] * components[i];
        total += term;
    }
    return total;
}

double cmdp_reward(const cmdp_outcome *outcome, double change, const cmdp_config *config)
{
    double terms[5];
    double total = 0.0;
    if (outcome == NULL || !weights_valid(config) || !isfinite(change) ||
        change < 0.0 || change > 1.0) {
        return NAN;
    }
    const double quality = outcome->decoded_images ? outcome->psnr_y_db : 0.0;
    terms[0] = config->quality_weight * quality / config->quality_norm;
    terms[1] = -config->latency_weight * outcome->latency_ms / config->latency_norm;
    terms[2] = -config->age_weight * outcome->video_age_ms / config->age_norm;
    terms[3] = -config->undecodable_weight * (1.0 - outcome->decodable_fraction);
    terms[4] = -config->change_weight * change;
    for (size_t i = 0; i < 5; ++i) {
        if (!isfinite(terms[i])) {
            return NAN;
        }
        total += terms[i];
    }
    return isfinite(total) ? total : NAN;
}

size_t cmdp_evaluation_bound(size_t count, unsigned horizon, unsigned width)
{
    size_t parents = 1;
    size_t total = 0;
    if (count == 0 || horizon == 0 || horizon > CMDP_MAX_HORIZON ||
        width == 0 || width > CMDP_MAX_WIDTH) {
        return 0;
    }
    for (unsigned depth = 0; depth < horizon; ++depth) {
        if (parents > SIZE_MAX / count) {
            return SIZE_MAX;
        }
        const size_t children = parents * count;
        if (total > SIZE_MAX - children) {
            return SIZE_MAX;
        }
        total += children;
        parents = children < width ? children : width;
    }
    return total;
}

/* Compare precisely the Python sort key (-score, chronological tie triples,
 * catalog-index path). There is no epsilon grouping of near-equal scores. */
static int compare_nodes(const beam_node *left, const beam_node *right)
{
    if (left->score > right->score) return -1;
    if (left->score < right->score) return 1;
    for (unsigned d = 0; d < left->depth; ++d) {
        for (unsigned field = 0; field < 3; ++field) {
            if (left->ties[d][field] < right->ties[d][field]) return -1;
            if (left->ties[d][field] > right->ties[d][field]) return 1;
        }
    }
    for (unsigned d = 0; d < left->depth; ++d) {
        if (left->path[d] < right->path[d]) return -1;
        if (left->path[d] > right->path[d]) return 1;
    }
    return 0;
}

static void release_node(beam_node *node, const cmdp_allocator *allocator)
{
    cmdp_state_free(&node->state, allocator);
    memset(node, 0, sizeof(*node));
    cmdp_state_init(&node->state);
}

static void clear_beam(beam_node *nodes, size_t count, const cmdp_allocator *allocator)
{
    for (size_t i = 0; i < count; ++i) {
        release_node(&nodes[i], allocator);
    }
}

/* Insert after equal keys, preserving Python's stable ordering. If the beam
 * is full, ownership of its worst node is released before shifting entries. */
static void retain_candidate(beam_node *nodes, size_t *count, unsigned width,
                             beam_node *candidate, const cmdp_allocator *allocator)
{
    size_t position = 0;
    while (position < *count && compare_nodes(candidate, &nodes[position]) >= 0) {
        ++position;
    }
    if (position >= width) {
        release_node(candidate, allocator);
        return;
    }
    if (*count == width) {
        release_node(&nodes[*count - 1], allocator);
        --*count;
    }
    for (size_t i = *count; i > position; --i) {
        nodes[i] = nodes[i - 1];
    }
    nodes[position] = *candidate;
    ++*count;
    /* The destination now owns the state, so do not free candidate's queues. */
    memset(candidate, 0, sizeof(*candidate));
    cmdp_state_init(&candidate->state);
}

int cmdp_plan(const cmdp_state *state, const cmdp_action *previous,
              const cmdp_action *actions, size_t count,
              const cmdp_scene *scene, const cmdp_config *config,
              double window_s, unsigned horizon, unsigned width, size_t budget,
              cmdp_plan_result *result, const cmdp_allocator *allocator)
{
    beam_workspace *workspace = NULL;
    beam_node *beam;
    beam_node *children;
    size_t beam_count = 0;
    size_t child_count = 0;
    size_t evaluated = 0;
    int status = CMDP_INVALID;
    const size_t bound = cmdp_evaluation_bound(count, horizon, width);

    if (result == NULL) {
        return CMDP_INVALID;
    }
    memset(result, 0, sizeof(*result));
    if (state == NULL || !action_valid(previous) || actions == NULL ||
        count == 0 || count > CMDP_MAX_ACTIONS || scene == NULL ||
        !weights_valid(config) || !isfinite(config->gamma) ||
        config->gamma < 0.0 || config->gamma >= 1.0 ||
        !isfinite(window_s) || window_s <= 0.0 || bound == 0 ||
        bound == SIZE_MAX || bound > budget ||
        (allocator != NULL && (allocator->alloc == NULL || allocator->free == NULL))) {
        return CMDP_INVALID;
    }
    for (size_t i = 0; i < count; ++i) {
        if (!action_valid(&actions[i])) {
            return CMDP_INVALID;
        }
    }
    const double cpu_cost = (double)bound / (double)budget;
    workspace = allocator != NULL
        ? allocator->alloc(sizeof(*workspace), allocator->user)
        : malloc(sizeof(*workspace));
    if (workspace == NULL) {
        return CMDP_NOMEM;
    }
    memset(workspace, 0, sizeof(*workspace));
    for (unsigned i = 0; i < CMDP_MAX_WIDTH; ++i) {
        cmdp_state_init(&workspace->first[i].state);
        cmdp_state_init(&workspace->second[i].state);
    }
    cmdp_state_init(&workspace->candidate.state);
    beam = workspace->first;
    children = workspace->second;
    status = cmdp_state_clone(state, &beam[0].state, allocator);
    if (status != CMDP_OK) {
        /* clone may have partially allocated its initialized output. */
        release_node(&beam[0], allocator);
        goto cleanup;
    }
    beam[0].last = *previous;
    beam_count = 1;

    for (unsigned depth = 0; depth < horizon; ++depth) {
        /* Python computes gamma ** depth separately at each depth. */
        const double discount = pow(config->gamma, (double)depth);
        child_count = 0;
        for (size_t parent = 0; parent < beam_count; ++parent) {
            const beam_node *prefix = &beam[parent];
            for (size_t index = 0; index < count; ++index) {
                beam_node *candidate = &workspace->candidate;
                cmdp_outcome outcome;
                memset(&outcome, 0, sizeof(outcome));
                status = cmdp_transition(&prefix->state, &actions[index], scene,
                                         config, window_s, true, &candidate->state,
                                         &outcome, allocator);
                if (status != CMDP_OK) {
                    goto cleanup;
                }
                ++evaluated;
                outcome.cpu_cost = cpu_cost;
                if (!cmdp_feasible(&outcome, config)) {
                    release_node(candidate, allocator);
                    continue;
                }
                const double change = cmdp_action_change(&prefix->last, &actions[index], config);
                const double immediate = cmdp_reward(&outcome, change, config);
                if (!isfinite(immediate) || !isfinite(change) ||
                    !isfinite(outcome.video_age_ms)) {
                    status = CMDP_INVALID;
                    goto cleanup;
                }
                candidate->last = actions[index];
                candidate->depth = depth + 1;
                candidate->score = prefix->score + discount * immediate;
                if (!isfinite(candidate->score)) {
                    status = CMDP_INVALID;
                    goto cleanup;
                }
                memcpy(candidate->ties, prefix->ties, sizeof(candidate->ties));
                memcpy(candidate->path, prefix->path, sizeof(candidate->path));
                candidate->ties[depth][0] = outcome.queue_pressure;
                candidate->ties[depth][1] = outcome.video_age_ms;
                candidate->ties[depth][2] = change;
                candidate->path[depth] = (unsigned)index;
                retain_candidate(children, &child_count, width, candidate, allocator);
            }
        }
        clear_beam(beam, beam_count, allocator);
        beam_count = 0;
        if (child_count == 0) {
            status = CMDP_NO_FEASIBLE;
            goto cleanup;
        }
        beam_node *temporary = beam;
        beam = children;
        children = temporary;
        beam_count = child_count;
        child_count = 0;
    }
    result->found = true;
    result->depth = horizon;
    memcpy(result->path, beam[0].path, sizeof(result->path));
    result->discounted_reward = beam[0].score;
    result->retained_sequences = beam_count;
    status = CMDP_OK;

cleanup:
    result->transition_evaluations = evaluated;
    clear_beam(beam, beam_count, allocator);
    clear_beam(children, child_count, allocator);
    release_node(&workspace->candidate, allocator);
    if (allocator != NULL) {
        allocator->free(workspace, allocator->user);
    } else {
        free(workspace);
    }
    return status;
}

static int plan_truncated(unsigned desired_horizon, const cmdp_state *state,
                           const cmdp_action *previous, const cmdp_action *actions,
                           size_t count, const cmdp_scene *scene,
                           const cmdp_config *config, double window_s,
                           unsigned remaining_windows, cmdp_plan_result *result,
                           const cmdp_allocator *allocator)
{
    const unsigned horizon = remaining_windows < desired_horizon
        ? remaining_windows : desired_horizon;
    return cmdp_plan(state, previous, actions, count, scene, config, window_s,
                     horizon, CMDP_MAX_WIDTH,
                     cmdp_evaluation_bound(count, CMDP_MAX_HORIZON, CMDP_MAX_WIDTH),
                     result, allocator);
}

#define CMDP_DEFINE_WRAPPER(N) \
int cmdp_plan_h##N(const cmdp_state *state, const cmdp_action *previous, \
                   const cmdp_action *actions, size_t count, const cmdp_scene *scene, \
                   const cmdp_config *config, double window_s, unsigned remaining_windows, \
                   cmdp_plan_result *result, const cmdp_allocator *allocator) \
{ \
    return plan_truncated(N, state, previous, actions, count, scene, config, window_s, \
                           remaining_windows, result, allocator); \
}

CMDP_DEFINE_WRAPPER(1)
CMDP_DEFINE_WRAPPER(2)
CMDP_DEFINE_WRAPPER(3)
#undef CMDP_DEFINE_WRAPPER
