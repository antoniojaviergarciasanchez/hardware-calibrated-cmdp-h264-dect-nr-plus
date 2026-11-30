#ifndef CMDP_H
#define CMDP_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
#define CMDP_MAX_HORIZON 3
#define CMDP_MAX_WIDTH 8
#define CMDP_MAX_ACTIONS 434
#define CMDP_EPS 1e-10
typedef enum { CMDP_OK=0, CMDP_INVALID=-1, CMDP_NOMEM=-2,
               CMDP_UNSUPPORTED=-3, CMDP_NO_FEASIBLE=-4 } cmdp_status;
typedef enum { CMDP_RETAIN=0, CMDP_DROP_OLD=1, CMDP_IDR_GATED=2 } cmdp_mode;
typedef struct { int bitrate_kbps, frame_rate_fps, gop_images, aggregation_records; cmdp_mode recovery_mode; } cmdp_action;
typedef struct { void *(*alloc)(size_t, void *); void (*free)(void *, void *); void *user; } cmdp_allocator;
typedef struct {
    int64_t image_id, reference_id;
    double capture_s;
    int encoded_bytes, records, units, aggregation;
    bool is_idr;
    double psnr_y_db, finish_s;
} cmdp_job;
typedef struct { cmdp_job *jobs; size_t count, capacity; } cmdp_queue;
typedef struct {
    double time_s;
    int64_t next_tick;
    double frame_credit, availability_credit;
    int64_t generated_count;
    int gop_phase, active_gop;
    int64_t previous_generated, rx_reference, decoder_reference;
    bool decoder_synchronized;
    cmdp_queue queues[3];
    bool has_last_decoded;
    double last_decoded_capture_s;
} cmdp_state;
typedef struct { const char *name; double duration_s, available_image_fraction, decoded_image_mean_bytes, reference_psnr_y_db; } cmdp_scene;
typedef struct {
    int nominal_fps, reference_bitrate_kbps, reference_gop;
    int record_bytes, payload_bytes, h4dx_header_bytes, application_limit_bytes;
    double spi_clock_hz, uart_baud;
    int uart_bits_per_byte, capacities[3];
    double occupancy_threshold, latency_max_ms, cpu_cost_max;
    double service_bps, request_interval_ms, delivery_ratio, idr_p_ratio;
    double size_exponent, quality_gain_db, freshness_limit_ms, latency_offset_ms;
    bool parameter_sets_present, rebase_capture_clock;
    double gamma, change_weights[5], change_ranges[4];
    double quality_weight, latency_weight, age_weight, undecodable_weight, change_weight;
    double quality_norm, latency_norm, age_norm;
} cmdp_config;
enum { CMDP_DROP_SOURCE=0, CMDP_DROP_RADIO=1, CMDP_DROP_UART=2,
       CMDP_DROP_STALE=3, CMDP_DROP_INCOMPLETE=4, CMDP_DROP_GATE=5, CMDP_DROP_COUNT=6 };
typedef struct {
    double duration_s;
    int generated_images, decoded_images;
    int64_t decoded_bytes;
    double decoded_fps, bitrate_kbps, psnr_y_db, latency_ms, maximum_latency_ms;
    double queue_pressure, end_queue_pressure, video_age_ms, decodable_fraction;
    int invalid_forwarded, forwarded_images;
    double cpu_cost;
    int internal_events, drops[CMDP_DROP_COUNT], pending_images;
} cmdp_outcome;
typedef struct {
    bool found;
    /* Zero-based catalog indices. Only path[0] is applied before replanning. */
    unsigned depth, path[CMDP_MAX_HORIZON];
    size_t transition_evaluations, retained_sequences;
    double discounted_reward;
} cmdp_plan_result;

/* State owns its queues. Initialize outputs before calling; input/output must differ.
 * Always use the same allocator to create, clone and release a given state.
 * NULL allocator selects libc malloc/free. No global mutable planner state. */
void cmdp_state_init(cmdp_state *state);
void cmdp_state_free(cmdp_state *state, const cmdp_allocator *allocator);
int cmdp_state_clone(const cmdp_state *src, cmdp_state *dst, const cmdp_allocator *allocator);
void cmdp_config_default(cmdp_config *config);
/* NULL actions queries the required size. A short buffer returns 0 unchanged. */
size_t cmdp_catalog(cmdp_action *actions, size_t capacity, bool include_a1_a2);
cmdp_action cmdp_baseline_action(void);
cmdp_action cmdp_fallback_action(void);
/* fit: 0=a0, 1=a1-only, 2=a2-only; scene: 0=static, 1=dynamic. */
int cmdp_load_calibration(unsigned fit, unsigned scene, cmdp_config *config, cmdp_scene *parameters);
/* Deterministic published model: delivery_ratio=1; integer-second boundaries
 * with clock rebasing enabled. This function simulates, not applies, an action.
 * On failure, initialized next/outcome and input state are unchanged. */
int cmdp_transition(const cmdp_state *state, const cmdp_action *action,
                    const cmdp_scene *scene, const cmdp_config *config,
                    double duration_s, bool generate, cmdp_state *next,
                    cmdp_outcome *outcome, const cmdp_allocator *allocator);
bool cmdp_feasible(const cmdp_outcome *outcome, const cmdp_config *config);
double cmdp_action_change(const cmdp_action *previous, const cmdp_action *action, const cmdp_config *config);
double cmdp_reward(const cmdp_outcome *outcome, double change, const cmdp_config *config);
size_t cmdp_evaluation_bound(size_t count, unsigned horizon, unsigned width);
int cmdp_plan(const cmdp_state *state, const cmdp_action *previous,
              const cmdp_action *actions, size_t count,
              const cmdp_scene *scene, const cmdp_config *config,
              double window_s, unsigned horizon, unsigned width, size_t budget,
              cmdp_plan_result *result, const cmdp_allocator *allocator);
/* Convenience entry points: width 8, shared H3 budget, horizon truncated to
 * remaining_windows. No feasible path returns CMDP_NO_FEASIBLE, never a
 * silently certified fallback. Caller may explicitly select fallback_action. */
#define CMDP_DECLARE_WRAPPER(N) \
int cmdp_plan_h##N(const cmdp_state *state, const cmdp_action *previous, \
                   const cmdp_action *catalog, size_t count, \
                   const cmdp_scene *scene, const cmdp_config *config, \
                   double window_s, unsigned remaining_windows, \
                   cmdp_plan_result *result, const cmdp_allocator *allocator);
CMDP_DECLARE_WRAPPER(1)
CMDP_DECLARE_WRAPPER(2)
CMDP_DECLARE_WRAPPER(3)
#undef CMDP_DECLARE_WRAPPER
#ifdef __cplusplus
}
#endif
#endif
