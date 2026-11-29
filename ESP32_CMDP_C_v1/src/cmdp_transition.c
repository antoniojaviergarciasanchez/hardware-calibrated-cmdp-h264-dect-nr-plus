/* Deterministic event-model port of reference_dynamics_fixed_extension.py.
 * This is a transition simulation, not camera/modem firmware or a hardware
 * performance measurement. The published delivery_ratio == 1 closure is the
 * only supported delivery model; no replacement random generator is implied.
 */
#include "cmdp.h"

#include <limits.h>
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

static bool allocator_valid(const cmdp_allocator *a)
{
    return a == NULL || (a->alloc != NULL && a->free != NULL);
}

static void *allocate(const cmdp_allocator *a, size_t bytes)
{
    return a ? a->alloc(bytes, a->user) : malloc(bytes);
}

static void release(const cmdp_allocator *a, void *ptr)
{
    if (ptr != NULL) {
        if (a) a->free(ptr, a->user);
        else free(ptr);
    }
}

void cmdp_state_init(cmdp_state *state)
{
    if (state == NULL) return;
    memset(state, 0, sizeof(*state));
    state->active_gop = 3;
    state->previous_generated = -1;
    state->rx_reference = -1;
    state->decoder_reference = -1;
}

void cmdp_state_free(cmdp_state *state, const cmdp_allocator *allocator)
{
    if (state == NULL || !allocator_valid(allocator)) return;
    for (unsigned k = 0; k < 3; ++k) release(allocator, state->queues[k].jobs);
    cmdp_state_init(state);
}

static bool queue_storage_valid(const cmdp_queue *q)
{
    return q->count <= q->capacity
        && q->capacity <= SIZE_MAX / sizeof(cmdp_job)
        && ((q->capacity == 0 && q->jobs == NULL)
            || (q->capacity > 0 && q->jobs != NULL));
}

int cmdp_state_clone(const cmdp_state *src, cmdp_state *dst,
                     const cmdp_allocator *allocator)
{
    if (!src || !dst || src == dst || !allocator_valid(allocator)) return CMDP_INVALID;
    for (unsigned k = 0; k < 3; ++k)
        if (!queue_storage_valid(&src->queues[k])) return CMDP_INVALID;
    cmdp_state temporary = *src;
    for (unsigned k = 0; k < 3; ++k) {
        temporary.queues[k].jobs = NULL;
        temporary.queues[k].count = 0;
        temporary.queues[k].capacity = 0;
    }
    for (unsigned k = 0; k < 3; ++k) {
        const size_t n = src->queues[k].count;
        if (n == 0) continue;
        temporary.queues[k].jobs = allocate(allocator, n * sizeof(cmdp_job));
        if (!temporary.queues[k].jobs) {
            cmdp_state_free(&temporary, allocator);
            return CMDP_NOMEM;
        }
        memcpy(temporary.queues[k].jobs, src->queues[k].jobs, n * sizeof(cmdp_job));
        temporary.queues[k].count = n;
        temporary.queues[k].capacity = n;
    }
    cmdp_state_free(dst, allocator);
    *dst = temporary;
    return CMDP_OK;
}

static bool action_valid(const cmdp_action *a)
{
    if (a->recovery_mode < CMDP_RETAIN || a->recovery_mode > CMDP_IDR_GATED) return false;
    const bool rate = a->bitrate_kbps == 150 || a->bitrate_kbps == 200
        || a->bitrate_kbps == 250 || a->bitrate_kbps == 300;
    const bool fps = a->frame_rate_fps == 6 || a->frame_rate_fps == 8
        || a->frame_rate_fps == 10;
    const bool gop = a->gop_images == 3 || a->gop_images == 6 || a->gop_images == 10;
    const bool aggregation = a->aggregation_records == 4 || a->aggregation_records == 6
        || a->aggregation_records == 8 || a->aggregation_records == 10;
    if (rate && fps && gop && aggregation) return true;
    /* The integration catalog adds these two complete tuples, not the larger
     * Cartesian product of all the individual extended parameter values. */
    return a->aggregation_records == 10 && a->recovery_mode == CMDP_IDR_GATED
        && ((a->bitrate_kbps == 150 && a->frame_rate_fps == 7 && a->gop_images == 4)
            || (a->bitrate_kbps == 250 && a->frame_rate_fps == 11 && a->gop_images == 5));
}

static bool finite_config(const cmdp_config *c)
{
    const double fields[] = {
        c->spi_clock_hz, c->uart_baud, c->occupancy_threshold,
        c->latency_max_ms, c->cpu_cost_max, c->service_bps,
        c->request_interval_ms, c->delivery_ratio, c->idr_p_ratio,
        c->size_exponent, c->quality_gain_db, c->freshness_limit_ms,
        c->latency_offset_ms, c->gamma, c->quality_weight,
        c->latency_weight, c->age_weight, c->undecodable_weight,
        c->change_weight, c->quality_norm, c->latency_norm, c->age_norm
    };
    for (size_t i = 0; i < sizeof(fields) / sizeof(fields[0]); ++i)
        if (!isfinite(fields[i])) return false;
    for (unsigned i = 0; i < 5; ++i) if (!isfinite(c->change_weights[i])) return false;
    for (unsigned i = 0; i < 4; ++i) if (!isfinite(c->change_ranges[i])) return false;
    return true;
}

static int validate_config(const cmdp_config *c)
{
    if (!finite_config(c) || c->nominal_fps <= 0 || c->reference_bitrate_kbps <= 0
        || c->reference_gop <= 0 || c->application_limit_bytes <= 0
        || c->spi_clock_hz <= 0.0 || c->uart_baud <= 0.0 || c->uart_bits_per_byte <= 0
        || c->service_bps <= 0.0 || c->request_interval_ms < 0.0
        || c->delivery_ratio < 0.0 || c->delivery_ratio > 1.0
        || c->idr_p_ratio < 1.0 || c->freshness_limit_ms < 0.0
        || c->latency_offset_ms < 0.0) return CMDP_INVALID;
    for (unsigned k = 0; k < 3; ++k) if (c->capacities[k] <= 0) return CMDP_INVALID;
    if (c->delivery_ratio != 1.0) return CMDP_UNSUPPORTED;
    /* These framing constants are defaults in the Python helper functions,
     * rather than variable arguments at the transition call sites. */
    if (c->payload_bytes != 54 || c->record_bytes != 64 || c->h4dx_header_bytes != 8)
        return CMDP_UNSUPPORTED;
    return CMDP_OK;
}

static int64_t amount(const cmdp_job *job, unsigned stage)
{
    if (stage == 0) return job->records;
    if (stage == 1) return job->units;
    return job->encoded_bytes;
}

static bool reference_valid(int64_t reference, int64_t generated_count)
{
    return reference == -1 || (reference >= 1 && reference <= generated_count);
}

static int validate_state(const cmdp_state *s, const cmdp_config *c)
{
    if (!isfinite(s->time_s) || s->time_s < 0.0 || s->next_tick < 0
        || !isfinite(s->frame_credit) || s->frame_credit < -CMDP_EPS
        || s->frame_credit >= 1.0 + CMDP_EPS
        || !isfinite(s->availability_credit) || s->availability_credit < -CMDP_EPS
        || s->availability_credit >= 1.0 + CMDP_EPS || s->generated_count < 0
        || s->active_gop <= 0 || s->gop_phase < 0 || s->gop_phase >= s->active_gop
        || !reference_valid(s->previous_generated, s->generated_count)
        || !reference_valid(s->rx_reference, s->generated_count)
        || !reference_valid(s->decoder_reference, s->generated_count)
        || (s->decoder_synchronized && s->decoder_reference < 1)
        || (s->has_last_decoded && (!isfinite(s->last_decoded_capture_s)
            || s->last_decoded_capture_s < 0.0
            || s->last_decoded_capture_s > s->time_s + CMDP_EPS))) return CMDP_INVALID;
    for (unsigned stage = 0; stage < 3; ++stage) {
        const cmdp_queue *q = &s->queues[stage];
        if (!queue_storage_valid(q) || q->count > (size_t)c->capacities[stage]) return CMDP_INVALID;
        int64_t occupancy = 0;
        for (size_t n = 0; n < q->count; ++n) {
            const cmdp_job *job = &q->jobs[n];
            if (!isfinite(job->capture_s) || !isfinite(job->finish_s)
                || !isfinite(job->psnr_y_db) || job->capture_s < 0.0
                || job->capture_s > s->time_s + CMDP_EPS
                || job->finish_s < s->time_s - CMDP_EPS
                || job->finish_s < job->capture_s
                || job->encoded_bytes <= 0 || job->aggregation <= 0
                || job->records != ((int64_t)job->encoded_bytes + 53) / 54
                || job->units != ((int64_t)job->records + job->aggregation - 1) / job->aggregation
                || job->image_id < 1 || job->image_id > s->generated_count
                || !reference_valid(job->reference_id, s->generated_count)
                || (n > 0 && q->jobs[n - 1].finish_s > job->finish_s)) return CMDP_INVALID;
            occupancy += amount(job, stage);
            if (occupancy > c->capacities[stage]) return CMDP_INVALID;
        }
    }
    return CMDP_OK;
}

typedef struct {
    cmdp_state state;
    cmdp_outcome outcome;
    int64_t occupancy[3];
    double peak_pressure, latency_sum, quality_sum;
    const cmdp_config *config;
    const cmdp_allocator *allocator;
} transition_context;

static int increment(int *value)
{
    if (*value == INT_MAX) return CMDP_INVALID;
    ++*value;
    return CMDP_OK;
}

static int append(cmdp_queue *queue, const cmdp_job *job, const cmdp_allocator *a)
{
    if (queue->count == queue->capacity) {
        size_t capacity = queue->capacity ? queue->capacity * 2 : 4;
        if (capacity < queue->capacity || capacity > SIZE_MAX / sizeof(cmdp_job)) return CMDP_NOMEM;
        cmdp_job *jobs = allocate(a, capacity * sizeof(cmdp_job));
        if (jobs == NULL) return CMDP_NOMEM;
        if (queue->count) memcpy(jobs, queue->jobs, queue->count * sizeof(cmdp_job));
        release(a, queue->jobs);
        queue->jobs = jobs;
        queue->capacity = capacity;
    }
    queue->jobs[queue->count++] = *job;
    return CMDP_OK;
}

static double work_s(const cmdp_job *job, unsigned stage, const cmdp_config *c)
{
    if (stage == 0)
        return ((double)job->records * c->record_bytes * 8.0) / c->spi_clock_hz;
    if (stage == 1) {
        const double unit = c->h4dx_header_bytes + (double)c->record_bytes * job->aggregation;
        const double service = 8.0 * unit / c->service_bps;
        const double interval = c->request_interval_ms / 1000.0;
        return job->units * (service > interval ? service : interval);
    }
    return (double)job->encoded_bytes * c->uart_bits_per_byte / c->uart_baud;
}

/* admitted distinguishes a modeled capacity drop (success) from an API error. */
static int admit(transition_context *ctx, const cmdp_job *job, unsigned stage,
                 double at, bool *admitted)
{
    const int64_t n = amount(job, stage);
    *admitted = false;
    if (ctx->occupancy[stage] + n > ctx->config->capacities[stage])
        return increment(&ctx->outcome.drops[stage]);
    cmdp_queue *queue = &ctx->state.queues[stage];
    const double last = queue->count ? queue->jobs[queue->count - 1].finish_s : at;
    const double work = work_s(job, stage, ctx->config);
    cmdp_job copy = *job;
    copy.finish_s = (at > last ? at : last) + work;
    if (!isfinite(work) || work <= 0.0 || !isfinite(copy.finish_s)
        || copy.finish_s <= (at > last ? at : last)) return CMDP_INVALID;
    int rc = append(queue, &copy, ctx->allocator);
    if (rc != CMDP_OK) return rc;
    ctx->occupancy[stage] += n;
    const double pressure = (double)ctx->occupancy[stage] / ctx->config->capacities[stage];
    if (pressure > ctx->peak_pressure) ctx->peak_pressure = pressure;
    *admitted = true;
    return CMDP_OK;
}

/* Python round(x), for finite nonnegative sizes in the representable int range.
 * C round() rounds ties away from zero and would change encoded byte counts. */
static int python_size_round(double x, int *size)
{
    if (!isfinite(x) || x < 0.0 || x > (double)INT_MAX) return CMDP_INVALID;
    double integral = floor(x);
    const double fraction = x - integral;
    if (fraction > 0.5 || (fraction == 0.5 && fmod(integral, 2.0) != 0.0)) integral += 1.0;
    if (integral > (double)INT_MAX) return CMDP_INVALID;
    *size = integral < 1.0 ? 1 : (int)integral;
    return CMDP_OK;
}

static int tick_at(double time_s, int clock_fps, int64_t *tick)
{
    const double value = ceil(time_s * clock_fps - CMDP_EPS);
    /* INT64_MAX rounds up to 2^63 as a double, hence the strict comparison. */
    if (!isfinite(value) || value < 0.0 || value >= 9223372036854775808.0) return CMDP_INVALID;
    *tick = (int64_t)value;
    return CMDP_OK;
}

int cmdp_transition(const cmdp_state *state, const cmdp_action *action,
                    const cmdp_scene *scene, const cmdp_config *config,
                    double duration_s, bool generate, cmdp_state *next,
                    cmdp_outcome *outcome, const cmdp_allocator *allocator)
{
    if (!state || !action || !scene || !config || !next || !outcome
        || state == next || !allocator_valid(allocator) || !action_valid(action)
        || !isfinite(duration_s) || duration_s <= 0.0
        || !isfinite(scene->duration_s) || scene->duration_s <= 0.0
        || !isfinite(scene->available_image_fraction)
        || scene->available_image_fraction <= 0.0 || scene->available_image_fraction > 1.0
        || !isfinite(scene->decoded_image_mean_bytes) || scene->decoded_image_mean_bytes <= 0.0
        || !isfinite(scene->reference_psnr_y_db)) return CMDP_INVALID;
    int rc = validate_config(config);
    if (rc != CMDP_OK) return rc;
    if ((int64_t)config->h4dx_header_bytes + (int64_t)config->record_bytes * action->aggregation_records
        > config->application_limit_bytes) return CMDP_INVALID;
    rc = validate_state(state, config);
    if (rc != CMDP_OK) return rc;
    const double start = state->time_s, end = start + duration_s;
    if (!isfinite(end) || end <= start) return CMDP_INVALID;
    const int clock_fps = config->nominal_fps > action->frame_rate_fps
        ? config->nominal_fps : action->frame_rate_fps;
    int64_t rebased_tick = state->next_tick;
    if (config->rebase_capture_clock) {
        /* run_integration.py explicitly admits integer-second boundaries only. */
        if (fabs(start - nearbyint(start)) >= 1e-9) return CMDP_UNSUPPORTED;
        rc = tick_at(start, clock_fps, &rebased_tick);
        if (rc != CMDP_OK) return rc;
    }
    transition_context ctx;
    memset(&ctx, 0, sizeof(ctx));
    cmdp_state_init(&ctx.state);
    ctx.config = config;
    ctx.allocator = allocator;
    rc = cmdp_state_clone(state, &ctx.state, allocator);
    if (rc != CMDP_OK) return rc;
    ctx.state.next_tick = rebased_tick;
    if (action->gop_images != state->active_gop) ctx.state.gop_phase = 0;
    size_t initial_pending = 0;
    for (unsigned stage = 0; stage < 3; ++stage) {
        const cmdp_queue *queue = &ctx.state.queues[stage];
        initial_pending += queue->count;
        for (size_t i = 0; i < queue->count; ++i) ctx.occupancy[stage] += amount(&queue->jobs[i], stage);
        const double pressure = (double)ctx.occupancy[stage] / config->capacities[stage];
        if (pressure > ctx.peak_pressure) ctx.peak_pressure = pressure;
    }
    if (initial_pending > INT_MAX) { rc = CMDP_INVALID; goto failed; }

    for (;;) {
        const double capture_time = generate ? (double)ctx.state.next_tick / clock_fps : INFINITY;
        double at = capture_time;
        for (unsigned stage = 0; stage < 3; ++stage) {
            const cmdp_queue *queue = &ctx.state.queues[stage];
            if (queue->count && queue->jobs[0].finish_s < at) at = queue->jobs[0].finish_s;
        }
        if (at >= end - CMDP_EPS) break;
        if (!isfinite(at) || at < start - CMDP_EPS) { rc = CMDP_INVALID; goto failed; }
        /* Complete downstream stages first at a shared timestamp. */
        for (int stage = 2; stage >= 0; --stage) {
            cmdp_queue *queue = &ctx.state.queues[stage];
            if (!queue->count || fabs(queue->jobs[0].finish_s - at) > CMDP_EPS) continue;
            rc = increment(&ctx.outcome.internal_events);
            if (rc != CMDP_OK) goto failed;
            cmdp_job job = queue->jobs[0];
            --queue->count;
            if (queue->count) memmove(queue->jobs, queue->jobs + 1, queue->count * sizeof(cmdp_job));
            ctx.occupancy[stage] -= amount(&job, (unsigned)stage);
            if (action->recovery_mode == CMDP_DROP_OLD && !job.is_idr
                && 1000.0 * (at - job.capture_s) > config->freshness_limit_ms) {
                rc = increment(&ctx.outcome.drops[CMDP_DROP_STALE]);
                if (rc != CMDP_OK) goto failed;
                if (stage == 2) ctx.state.rx_reference = -1;
                continue;
            }
            bool admitted;
            if (stage == 0) {
                rc = admit(&ctx, &job, 1, at, &admitted);
                if (rc != CMDP_OK) goto failed;
            } else if (stage == 1) {
                /* Delivery probability is exactly one in the supported closure. */
                const bool valid = (job.is_idr && config->parameter_sets_present)
                    || (!job.is_idr && ctx.state.rx_reference != -1
                        && ctx.state.rx_reference == job.reference_id);
                if (action->recovery_mode == CMDP_IDR_GATED && !valid) {
                    rc = increment(&ctx.outcome.drops[CMDP_DROP_GATE]);
                    if (rc != CMDP_OK) goto failed;
                    continue;
                }
                rc = admit(&ctx, &job, 2, at, &admitted);
                if (rc != CMDP_OK) goto failed;
                ctx.state.rx_reference = admitted && valid ? job.image_id : -1;
            } else {
                rc = increment(&ctx.outcome.forwarded_images);
                if (rc != CMDP_OK) goto failed;
                const bool valid = (job.is_idr && config->parameter_sets_present)
                    || (!job.is_idr && ctx.state.decoder_synchronized
                        && ctx.state.decoder_reference == job.reference_id);
                if (!valid) {
                    rc = increment(&ctx.outcome.invalid_forwarded);
                    if (rc != CMDP_OK) goto failed;
                    ctx.state.decoder_synchronized = false;
                    ctx.state.decoder_reference = -1;
                    continue;
                }
                ctx.state.decoder_synchronized = true;
                ctx.state.decoder_reference = job.image_id;
                rc = increment(&ctx.outcome.decoded_images);
                if (rc != CMDP_OK || ctx.outcome.decoded_bytes > INT64_MAX - job.encoded_bytes) {
                    rc = CMDP_INVALID; goto failed;
                }
                ctx.outcome.decoded_bytes += job.encoded_bytes;
                const double latency = 1000.0 * (at - job.capture_s) + config->latency_offset_ms;
                ctx.latency_sum += latency;
                if (latency > ctx.outcome.maximum_latency_ms) ctx.outcome.maximum_latency_ms = latency;
                ctx.quality_sum += job.psnr_y_db;
                if (!isfinite(ctx.latency_sum) || !isfinite(ctx.quality_sum)) { rc = CMDP_INVALID; goto failed; }
                ctx.state.has_last_decoded = true;
                ctx.state.last_decoded_capture_s = job.capture_s;
            }
        }
        if (fabs(capture_time - at) <= CMDP_EPS) {
            rc = increment(&ctx.outcome.internal_events);
            if (rc != CMDP_OK || ctx.state.next_tick == INT64_MAX) { rc = CMDP_INVALID; goto failed; }
            ++ctx.state.next_tick;
            ctx.state.frame_credit += (double)action->frame_rate_fps / clock_fps;
            if (ctx.state.frame_credit < 1.0 - CMDP_EPS) continue;
            ctx.state.frame_credit -= 1.0;
            ctx.state.availability_credit += scene->available_image_fraction;
            if (ctx.state.availability_credit < 1.0 - CMDP_EPS) continue;
            ctx.state.availability_credit -= 1.0;
            if (ctx.state.generated_count == INT64_MAX) { rc = CMDP_INVALID; goto failed; }
            ++ctx.state.generated_count;
            rc = increment(&ctx.outcome.generated_images);
            if (rc != CMDP_OK) goto failed;
            const bool is_idr = ctx.state.gop_phase == 0;
            ctx.state.gop_phase = (ctx.state.gop_phase + 1) % action->gop_images;
            const double ratio = config->idr_p_ratio;
            const double p_reference = scene->decoded_image_mean_bytes
                / (1.0 + (ratio - 1.0) / config->reference_gop);
            const double size_scale = (double)action->bitrate_kbps / config->reference_bitrate_kbps
                * pow((double)config->nominal_fps / action->frame_rate_fps, config->size_exponent);
            int size;
            rc = python_size_round(p_reference * size_scale * (is_idr ? ratio : 1.0), &size);
            if (rc != CMDP_OK || !(size_scale > 0.0) || !isfinite(size_scale)) { rc = CMDP_INVALID; goto failed; }
            const double quality = scene->reference_psnr_y_db + config->quality_gain_db * log2(size_scale);
            if (!isfinite(quality)) { rc = CMDP_INVALID; goto failed; }
            cmdp_job job;
            memset(&job, 0, sizeof(job));
            job.image_id = ctx.state.generated_count;
            job.reference_id = ctx.state.previous_generated;
            job.capture_s = at;
            job.encoded_bytes = size;
            job.records = (int)(((int64_t)size + 53) / 54);
            job.units = (int)(((int64_t)job.records + action->aggregation_records - 1) / action->aggregation_records);
            job.aggregation = action->aggregation_records;
            job.is_idr = is_idr;
            job.psnr_y_db = quality;
            job.finish_s = at;
            ctx.state.previous_generated = ctx.state.generated_count;
            bool admitted;
            rc = admit(&ctx, &job, 0, at, &admitted);
            if (rc != CMDP_OK) goto failed;
        }
    }
    if (!generate) {
        int64_t future_tick;
        rc = tick_at(end, clock_fps, &future_tick);
        if (rc != CMDP_OK) goto failed;
        if (future_tick > ctx.state.next_tick) ctx.state.next_tick = future_tick;
    }
    double oldest_capture = INFINITY, age_ms = 0.0, end_pressure = 0.0;
    size_t pending = 0;
    for (unsigned stage = 0; stage < 3; ++stage) {
        const cmdp_queue *queue = &ctx.state.queues[stage];
        pending += queue->count;
        for (size_t i = 0; i < queue->count; ++i)
            if (queue->jobs[i].capture_s < oldest_capture) oldest_capture = queue->jobs[i].capture_s;
        const double pressure = (double)ctx.occupancy[stage] / config->capacities[stage];
        if (pressure > end_pressure) end_pressure = pressure;
    }
    if (pending > INT_MAX) { rc = CMDP_INVALID; goto failed; }
    if (isfinite(oldest_capture)) age_ms = 1000.0 * (end - oldest_capture);
    if (ctx.state.has_last_decoded) {
        const double decoded_age = 1000.0 * (end - ctx.state.last_decoded_capture_s);
        if (decoded_age > age_ms) age_ms = decoded_age;
    } else if (ctx.outcome.generated_images || initial_pending) {
        const double duration_ms = 1000.0 * duration_s;
        if (duration_ms > age_ms) age_ms = duration_ms;
    }
    age_ms += config->latency_offset_ms;
    if (!isfinite(age_ms)) { rc = CMDP_INVALID; goto failed; }
    int64_t classified = (int64_t)ctx.outcome.decoded_images + ctx.outcome.invalid_forwarded;
    for (unsigned k = 0; k < CMDP_DROP_COUNT; ++k) classified += ctx.outcome.drops[k];
    ctx.outcome.duration_s = duration_s;
    ctx.outcome.decoded_fps = ctx.outcome.decoded_images / duration_s;
    ctx.outcome.bitrate_kbps = (8.0 * ctx.outcome.decoded_bytes) / (1000.0 * duration_s);
    ctx.outcome.psnr_y_db = ctx.outcome.decoded_images ? ctx.quality_sum / ctx.outcome.decoded_images : 0.0;
    ctx.outcome.latency_ms = ctx.outcome.decoded_images ? ctx.latency_sum / ctx.outcome.decoded_images : age_ms;
    ctx.outcome.queue_pressure = ctx.peak_pressure;
    ctx.outcome.end_queue_pressure = end_pressure;
    ctx.outcome.video_age_ms = age_ms;
    ctx.outcome.decodable_fraction = classified ? (double)ctx.outcome.decoded_images / classified : 0.0;
    ctx.outcome.cpu_cost = 1.0;
    ctx.outcome.pending_images = (int)pending;
    ctx.state.time_s = end;
    ctx.state.active_gop = action->gop_images;
    cmdp_state_free(next, allocator);
    *next = ctx.state;
    *outcome = ctx.outcome;
    return CMDP_OK;

failed:
    cmdp_state_free(&ctx.state, allocator);
    return rc;
}
