/* Ownership, failure handling, and deterministic selection tests. These native
 * tests establish software behavior, not timing or energy on the target MCU. */
#include "cmdp.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(condition) do { \
    if (!(condition)) { \
        fprintf(stderr, "CHECK failed at %s:%d: %s\n", __FILE__, __LINE__, #condition); \
        exit(EXIT_FAILURE); \
    } \
} while (0)

typedef struct allocation_header {
    struct allocation_header *next;
    size_t bytes;
    max_align_t alignment;
} allocation_header;

typedef struct {
    allocation_header *head;
    size_t calls, fail_at, failures, live_count, live_bytes, peak_bytes;
} allocation_tracker;

typedef struct {
    unsigned char state_bytes[sizeof(cmdp_state)];
    unsigned char *queue_bytes[3];
    size_t queue_sizes[3];
} state_snapshot;

typedef int (*planner_wrapper)(const cmdp_state *, const cmdp_action *,
    const cmdp_action *, size_t, const cmdp_scene *, const cmdp_config *,
    double, unsigned, cmdp_plan_result *, const cmdp_allocator *);

static void *tracked_alloc(size_t bytes, void *user)
{
    allocation_tracker *tracker = user;
    ++tracker->calls;
    if (tracker->fail_at != 0 && tracker->calls == tracker->fail_at) {
        ++tracker->failures;
        return NULL;
    }
    CHECK(bytes <= SIZE_MAX - sizeof(allocation_header));
    allocation_header *header = malloc(sizeof(*header) + bytes);
    CHECK(header != NULL);
    header->next = tracker->head;
    header->bytes = bytes;
    tracker->head = header;
    ++tracker->live_count;
    tracker->live_bytes += bytes;
    if (tracker->live_bytes > tracker->peak_bytes) tracker->peak_bytes = tracker->live_bytes;
    /* Deliberately nonzero: the API must initialize its own allocations. */
    memset(header + 1, 0xA5, bytes);
    return header + 1;
}

static void tracked_free(void *pointer, void *user)
{
    allocation_tracker *tracker = user;
    if (pointer == NULL) return;
    allocation_header **link = &tracker->head;
    while (*link != NULL && (void *)(*link + 1) != pointer) link = &(*link)->next;
    /* An unknown pointer exposes a double free, wrong allocator, or an attempt
     * to release the caller-owned input state. */
    CHECK(*link != NULL);
    allocation_header *header = *link;
    *link = header->next;
    CHECK(tracker->live_count > 0 && tracker->live_bytes >= header->bytes);
    --tracker->live_count;
    tracker->live_bytes -= header->bytes;
    memset(header + 1, 0xDD, header->bytes);
    free(header);
}

static void check_no_leaks(const allocation_tracker *tracker)
{
    CHECK(tracker->head == NULL);
    CHECK(tracker->live_count == 0);
    CHECK(tracker->live_bytes == 0);
}

static void snapshot_take(const cmdp_state *state, state_snapshot *snapshot)
{
    memset(snapshot, 0, sizeof(*snapshot));
    memcpy(snapshot->state_bytes, state, sizeof(*state));
    for (unsigned i = 0; i < 3; ++i) {
        snapshot->queue_sizes[i] = state->queues[i].capacity * sizeof(cmdp_job);
        if (snapshot->queue_sizes[i] != 0) {
            snapshot->queue_bytes[i] = malloc(snapshot->queue_sizes[i]);
            CHECK(snapshot->queue_bytes[i] != NULL);
            memcpy(snapshot->queue_bytes[i], state->queues[i].jobs, snapshot->queue_sizes[i]);
        }
    }
}

static void snapshot_check(const cmdp_state *state, const state_snapshot *snapshot)
{
    CHECK(memcmp(snapshot->state_bytes, state, sizeof(*state)) == 0);
    for (unsigned i = 0; i < 3; ++i) {
        if (snapshot->queue_sizes[i] != 0) {
            CHECK(memcmp(snapshot->queue_bytes[i], state->queues[i].jobs,
                         snapshot->queue_sizes[i]) == 0);
        }
    }
}

static void snapshot_free(state_snapshot *snapshot)
{
    for (unsigned i = 0; i < 3; ++i) free(snapshot->queue_bytes[i]);
    memset(snapshot, 0, sizeof(*snapshot));
}

/* A valid populated boundary state exercises all three clone allocations.
 * IDR image 1 is in UART, P image 2 in radio, and P image 3 in source. */
static void populated_state(cmdp_state *state)
{
    cmdp_state_init(state);
    state->time_s = 1.0;
    state->next_tick = 10;
    state->generated_count = 3;
    state->previous_generated = 3;
    state->rx_reference = 1;
    for (unsigned stage = 0; stage < 3; ++stage) {
        cmdp_queue *queue = &state->queues[stage];
        queue->jobs = calloc(1, sizeof(cmdp_job));
        CHECK(queue->jobs != NULL);
        queue->count = queue->capacity = 1;
        cmdp_job *job = queue->jobs;
        job->image_id = 3 - (int64_t)stage;
        job->reference_id = job->image_id == 1 ? -1 : job->image_id - 1;
        job->capture_s = 0.95 + 0.01 * (double)(2 - stage);
        job->encoded_bytes = 1000;
        job->records = 19;
        job->units = 2;
        job->aggregation = 10;
        job->is_idr = job->image_id == 1;
        job->psnr_y_db = 38.5;
        job->finish_s = stage == 0 ? 1.005 : stage == 1 ? 1.020 : 1.010;
    }
}

static void check_same_plan(const cmdp_plan_result *a, const cmdp_plan_result *b)
{
    CHECK(a->found == b->found);
    CHECK(a->depth == b->depth);
    CHECK(a->transition_evaluations == b->transition_evaluations);
    CHECK(a->retained_sequences == b->retained_sequences);
    CHECK(a->discounted_reward == b->discounted_reward);
    for (unsigned i = 0; i < CMDP_MAX_HORIZON; ++i) CHECK(a->path[i] == b->path[i]);
}

static void failpoint_sweep(unsigned horizon, planner_wrapper planner,
                            const cmdp_state *state, const state_snapshot *snapshot,
                            const cmdp_scene *scene, const cmdp_config *config)
{
    const cmdp_action previous = cmdp_baseline_action();
    cmdp_action actions[3] = {previous, previous, previous};
    /* Distinct rewards make retained-node insertion, displacement, and cleanup
     * part of the allocation-failure sweep, not just append-only ties. */
    actions[1].bitrate_kbps = 150;
    actions[2].bitrate_kbps = 250;
    allocation_tracker tracker = {0};
    cmdp_allocator allocator = {tracked_alloc, tracked_free, &tracker};
    cmdp_plan_result expected;
    CHECK(planner(state, &previous, actions, 3, scene, config, 1.0, horizon,
                  &expected, &allocator) == CMDP_OK);
    CHECK(expected.found && expected.depth == horizon);
    CHECK(expected.retained_sequences > 0);
    snapshot_check(state, snapshot);
    check_no_leaks(&tracker);
    const size_t allocations = tracker.calls;
    const size_t peak_bytes = tracker.peak_bytes;
    CHECK(allocations > 4); /* Workspace, all source queues, and transitions. */

    for (size_t fail_at = 1; fail_at <= allocations; ++fail_at) {
        memset(&tracker, 0, sizeof(tracker));
        tracker.fail_at = fail_at;
        cmdp_plan_result result;
        memset(&result, 0xA5, sizeof(result));
        const int status = planner(state, &previous, actions, 3, scene, config,
                                   1.0, horizon, &result, &allocator);
        CHECK(status == CMDP_NOMEM);
        CHECK(tracker.failures == 1 && tracker.calls == fail_at);
        CHECK(!result.found && result.depth == 0 && result.retained_sequences == 0);
        CHECK(result.transition_evaluations <= expected.transition_evaluations);
        snapshot_check(state, snapshot);
        check_no_leaks(&tracker);
    }
    memset(&tracker, 0, sizeof(tracker));
    tracker.fail_at = allocations + 1;
    cmdp_plan_result result;
    CHECK(planner(state, &previous, actions, 3, scene, config, 1.0, horizon,
                  &result, &allocator) == CMDP_OK);
    CHECK(tracker.failures == 0 && tracker.calls == allocations);
    check_same_plan(&result, &expected);
    snapshot_check(state, snapshot);
    check_no_leaks(&tracker);
    printf("H%u allocation sweep: %zu failpoints, input unchanged, no leaks; "
           "native tracked peak %zu bytes\n", horizon, allocations, peak_bytes);
}

static void tied_actions(const cmdp_state *state, const state_snapshot *snapshot,
                         const cmdp_scene *scene, const cmdp_config *config)
{
    const planner_wrapper planners[] = {cmdp_plan_h1, cmdp_plan_h2, cmdp_plan_h3};
    const cmdp_action previous = cmdp_baseline_action();
    const cmdp_action actions[] = {previous, previous, previous};
    for (unsigned h = 1; h <= 3; ++h) {
        allocation_tracker tracker = {0};
        const cmdp_allocator allocator = {tracked_alloc, tracked_free, &tracker};
        cmdp_plan_result result;
        CHECK(planners[h - 1](state, &previous, actions, 3, scene, config, 1.0,
                               h, &result, &allocator) == CMDP_OK);
        CHECK(result.found && result.depth == h);
        CHECK(result.transition_evaluations == cmdp_evaluation_bound(3, h, 8));
        CHECK(result.retained_sequences == (h == 1 ? 3U : 8U));
        for (unsigned i = 0; i < h; ++i) CHECK(result.path[i] == 0);
        snapshot_check(state, snapshot);
        check_no_leaks(&tracker);
    }
    /* H3 at the recording boundary must use exactly the shorter H1/H2 search. */
    for (unsigned remaining = 1; remaining <= 2; ++remaining) {
        cmdp_plan_result short_plan, truncated;
        CHECK(planners[remaining - 1](state, &previous, actions, 3, scene, config,
                                     1.0, remaining, &short_plan, NULL) == CMDP_OK);
        CHECK(cmdp_plan_h3(state, &previous, actions, 3, scene, config, 1.0,
                           remaining, &truncated, NULL) == CMDP_OK);
        check_same_plan(&short_plan, &truncated);
    }
    snapshot_check(state, snapshot);
    puts("Duplicate-action ties: lexicographic path 0/0/0; truncation matches H1/H2");
}

static void errors_and_empty_set(const cmdp_state *state, const state_snapshot *snapshot,
                                 const cmdp_scene *scene, const cmdp_config *config)
{
    const cmdp_action previous = cmdp_baseline_action();
    const cmdp_action actions[] = {previous, previous, previous};
    allocation_tracker tracker = {0};
    const cmdp_allocator allocator = {tracked_alloc, tracked_free, &tracker};
    cmdp_plan_result result;
    const size_t budget = cmdp_evaluation_bound(3, 3, 8);

#define INVALID_PLAN(S, P, A, N, SC, CF, DT, H, W, BUD, OUT, AL) do { \
    CHECK(cmdp_plan((S), (P), (A), (N), (SC), (CF), (DT), (H), (W), (BUD), \
                     (OUT), (AL)) == CMDP_INVALID); \
    CHECK(tracker.calls == 0); \
    snapshot_check(state, snapshot); \
} while (0)

    INVALID_PLAN(NULL, &previous, actions, 3, scene, config, 1.0, 3, 8, budget, &result, &allocator);
    INVALID_PLAN(state, NULL, actions, 3, scene, config, 1.0, 3, 8, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, NULL, 3, scene, config, 1.0, 3, 8, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 0, scene, config, 1.0, 3, 8, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, CMDP_MAX_ACTIONS + 1, scene, config,
                 1.0, 3, 8, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 3, NULL, config, 1.0, 3, 8, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 3, scene, NULL, 1.0, 3, 8, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 3, scene, config, 0.0, 3, 8, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 3, scene, config, NAN, 3, 8, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 3, scene, config, 1.0, 0, 8, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 3, scene, config, 1.0, 4, 8, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 3, scene, config, 1.0, 3, 0, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 3, scene, config, 1.0, 3, 9, budget, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 3, scene, config, 1.0, 3, 8, budget - 1, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 3, scene, config, 1.0, 3, 8, 0, &result, &allocator);
    INVALID_PLAN(state, &previous, actions, 3, scene, config, 1.0, 3, 8, budget, NULL, &allocator);
    cmdp_allocator bad_allocator = {tracked_alloc, NULL, &tracker};
    INVALID_PLAN(state, &previous, actions, 3, scene, config, 1.0, 3, 8, budget, &result, &bad_allocator);
    cmdp_config changed = *config;
    changed.gamma = 1.0;
    INVALID_PLAN(state, &previous, actions, 3, scene, &changed, 1.0, 3, 8, budget, &result, &allocator);
    changed = *config;
    changed.quality_norm = 0.0;
    INVALID_PLAN(state, &previous, actions, 3, scene, &changed, 1.0, 3, 8, budget, &result, &allocator);
    changed = *config;
    changed.change_weights[0] = NAN;
    INVALID_PLAN(state, &previous, actions, 3, scene, &changed, 1.0, 3, 8, budget, &result, &allocator);
    CHECK(cmdp_plan_h3(state, &previous, actions, 3, scene, config, 1.0, 0,
                       &result, &allocator) == CMDP_INVALID);
    CHECK(tracker.calls == 0);
#undef INVALID_PLAN

    /* A valid search with impossible latency is a modeling result, not an
     * invalid request or allocation failure. No fallback is silently returned. */
    changed = *config;
    changed.latency_max_ms = 0.0;
    CHECK(cmdp_plan_h3(state, &previous, actions, 3, scene, &changed, 1.0, 3,
                       &result, &allocator) == CMDP_NO_FEASIBLE);
    CHECK(!result.found && result.depth == 0 && result.retained_sequences == 0);
    CHECK(result.transition_evaluations == 3);
    snapshot_check(state, snapshot);
    check_no_leaks(&tracker);

    /* H2's bound is 12/36 of the common H3 budget. It must pass a 0.5 CPU
     * limit, whereas H3's 36/36 must fail. The transition's default cost of
     * 1.0 would incorrectly reject H2 if the planner did not overwrite it
     * before applying the feasibility test. */
    memset(&tracker, 0, sizeof(tracker));
    changed = *config;
    changed.cpu_cost_max = 0.5;
    CHECK(cmdp_plan_h2(state, &previous, actions, 3, scene, &changed, 1.0, 2,
                       &result, &allocator) == CMDP_OK);
    CHECK(result.found && result.depth == 2);
    snapshot_check(state, snapshot);
    check_no_leaks(&tracker);
    memset(&tracker, 0, sizeof(tracker));
    CHECK(cmdp_plan_h3(state, &previous, actions, 3, scene, &changed, 1.0, 3,
                       &result, &allocator) == CMDP_NO_FEASIBLE);
    CHECK(!result.found && result.transition_evaluations == 3);
    snapshot_check(state, snapshot);
    check_no_leaks(&tracker);

    /* A zero pointwise CPU budget rejects both positive-cost searches. */
    memset(&tracker, 0, sizeof(tracker));
    changed = *config;
    changed.cpu_cost_max = 0.0;
    CHECK(cmdp_plan_h2(state, &previous, actions, 3, scene, &changed, 1.0, 2,
                       &result, &allocator) == CMDP_NO_FEASIBLE);
    CHECK(!result.found && result.transition_evaluations == 3);
    snapshot_check(state, snapshot);
    check_no_leaks(&tracker);

    memset(&tracker, 0, sizeof(tracker));
    tracker.fail_at = 1;
    CHECK(cmdp_plan_h2(state, &previous, actions, 3, scene, &changed, 1.0, 2,
                       &result, &allocator) == CMDP_NOMEM);
    CHECK(!result.found && result.transition_evaluations == 0);
    check_no_leaks(&tracker);

    /* Validly formed but unsupported delivery models propagate their status. */
    memset(&tracker, 0, sizeof(tracker));
    changed = *config;
    changed.delivery_ratio = 0.9;
    CHECK(cmdp_plan_h2(state, &previous, actions, 3, scene, &changed, 1.0, 2,
                       &result, &allocator) == CMDP_UNSUPPORTED);
    CHECK(!result.found);
    snapshot_check(state, snapshot);
    check_no_leaks(&tracker);
    puts("Invalid/budget, NO_FEASIBLE, NOMEM, and UNSUPPORTED status checks passed");
}

static void catalog_and_bounds(void)
{
    CHECK(cmdp_catalog(NULL, 0, false) == 432);
    CHECK(cmdp_catalog(NULL, 0, true) == 434);
    CHECK(cmdp_catalog(NULL, 1, true) == 0);
    cmdp_action sentinel[2];
    unsigned char before[sizeof(sentinel)];
    memset(sentinel, 0xA5, sizeof(sentinel));
    memcpy(before, sentinel, sizeof(before));
    CHECK(cmdp_catalog(sentinel, 2, false) == 0);
    CHECK(memcmp(before, sentinel, sizeof(before)) == 0);
    CHECK(cmdp_evaluation_bound(432, 1, 8) == 432);
    CHECK(cmdp_evaluation_bound(432, 2, 8) == 3888);
    CHECK(cmdp_evaluation_bound(432, 3, 8) == 7344);
    CHECK(cmdp_evaluation_bound(434, 3, 8) == 7378);
    CHECK(cmdp_evaluation_bound(1, 3, 8) == 3);
    CHECK(cmdp_evaluation_bound(432, 0, 8) == 0);
    CHECK(cmdp_evaluation_bound(0, 1, 8) == 0);
    CHECK(cmdp_evaluation_bound(432, 1, 0) == 0);
    CHECK(cmdp_evaluation_bound(SIZE_MAX, 2, 8) == SIZE_MAX);
}

int main(void)
{
    cmdp_config config;
    cmdp_scene scene;
    CHECK(cmdp_load_calibration(0, 0, &config, &scene) == CMDP_OK);
    cmdp_state state;
    populated_state(&state);
    state_snapshot snapshot;
    snapshot_take(&state, &snapshot);

    catalog_and_bounds();
    failpoint_sweep(2, cmdp_plan_h2, &state, &snapshot, &scene, &config);
    failpoint_sweep(3, cmdp_plan_h3, &state, &snapshot, &scene, &config);
    tied_actions(&state, &snapshot, &scene, &config);
    errors_and_empty_set(&state, &snapshot, &scene, &config);
    snapshot_check(&state, &snapshot);
    snapshot_free(&snapshot);
    cmdp_state_free(&state, NULL);
    /* Free is idempotent on an initialized, already-released state. */
    cmdp_state_free(&state, NULL);
    puts("All native safety tests passed");
    return EXIT_SUCCESS;
}
