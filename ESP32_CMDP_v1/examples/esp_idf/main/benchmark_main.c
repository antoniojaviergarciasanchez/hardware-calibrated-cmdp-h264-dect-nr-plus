/* Standalone model benchmark. Does not operate the camera, SPI, or DECT modem. */
#include "cmdp.h"
#include "sdkconfig.h"
#include "esp_heap_caps.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include <inttypes.h>
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define DECISIONS 12U
#define REPETITIONS 1U
#define BEAM_WIDTH 8U

#if !CONFIG_FREERTOS_GENERATE_RUN_TIME_STATS || !CONFIG_FREERTOS_RUN_TIME_STATS_USING_ESP_TIMER || !CONFIG_FREERTOS_RUN_TIME_COUNTER_TYPE_U64
#error "Simulation CPU accounting requires 64-bit ESP-timer FreeRTOS runtime statistics"
#endif

typedef union {
    max_align_t alignment;
    struct { size_t requested; } metadata;
} allocation_header;

typedef struct {
    uint32_t caps;
    size_t outstanding, peak, call_peak;
    size_t allocations, failures;
    size_t cooperative_yields;
    int64_t last_yield_us;
} memory_tracker;

typedef struct {
    double ms;
    int64_t planner_start_us, planner_end_us;
    int64_t measurement_start_us, measurement_end_us;
    uint64_t task_counter_start_us, task_counter_end_us, task_cpu_us;
    size_t evaluations, requested_peak, additional_peak;
    size_t cooperative_yields;
    unsigned action_id;
    bool fallback;
    int planner_status;
    cmdp_outcome outcome;
} decision_record;

static cmdp_action catalog[CMDP_MAX_ACTIONS];

/* IDF updates the task counter at switch-out. Force that accounting boundary
 * before reading it; a plain vTaskGetInfo() omits the current running segment.
 * This must be called from task context with scheduling/interrupts enabled. */
static uint64_t task_runtime_boundary(void)
{
    taskYIELD();
    TaskStatus_t status = {0};
    vTaskGetInfo(NULL, &status, pdFALSE, eRunning);
    return (uint64_t)status.ulRunTimeCounter;
}

static void print_decision(unsigned repetition, unsigned scene, unsigned horizon,
                            unsigned step, size_t count, const decision_record *r)
{
    printf("DECISION,%u,%u,%u,%u,%u,%zu,%u,%u,%d,%.6f,%zu,%zu,%zu,%zu,"
           "%d,%.9f,%.9f,%.9f,%.9f\n",
           (unsigned)CONFIG_CMDP_CALIBRATION, repetition, scene, horizon, step,
           count, r->action_id, (unsigned)r->fallback, r->planner_status,
           r->ms, r->evaluations, r->requested_peak, r->additional_peak,
           r->cooperative_yields, r->outcome.decoded_images,
           r->outcome.decoded_fps, r->outcome.bitrate_kbps,
           r->outcome.psnr_y_db, r->outcome.latency_ms);
    const int64_t measured_us = r->measurement_end_us - r->measurement_start_us;
    printf("SIM_CPU,%u,%u,%u,%u,%u,%" PRId64 ",%" PRId64 ",%" PRId64
           ",%" PRId64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRId64 ",%.9f\n",
           (unsigned)CONFIG_CMDP_CALIBRATION, repetition, scene, horizon, step,
           r->planner_start_us, r->planner_end_us,
           r->measurement_start_us, r->measurement_end_us,
           r->task_counter_start_us, r->task_counter_end_us, r->task_cpu_us,
           measured_us, measured_us > 0 ? 100.0 * r->task_cpu_us / measured_us : NAN);
    fflush(stdout);
}

static void cooperate(memory_tracker *m)
{
    if (CONFIG_CMDP_YIELD_PERIOD_MS == 0) return;
    const int64_t period_us = (int64_t)CONFIG_CMDP_YIELD_PERIOD_MS * 1000;
    int64_t now_us = esp_timer_get_time();
    if (now_us - m->last_yield_us >= period_us) {
        vTaskDelay(1);
        ++m->cooperative_yields;
        m->last_yield_us = esp_timer_get_time();
    }
}

static void *tracked_allocate(size_t bytes, void *user)
{
    memory_tracker *m = user;
    cooperate(m);
    if (bytes > SIZE_MAX - sizeof(allocation_header) ||
        m->outstanding > SIZE_MAX - bytes) {
        ++m->failures;
        return NULL;
    }
    const size_t alignment = _Alignof(max_align_t);
    size_t total = sizeof(allocation_header) + bytes;
    if (total > SIZE_MAX - (alignment - 1U)) {
        ++m->failures;
        return NULL;
    }
    total = (total + alignment - 1U) & ~(alignment - 1U);
    allocation_header *h = heap_caps_aligned_alloc(alignment, total, m->caps);
    if (!h) {
        ++m->failures;
        return NULL;
    }
    h->metadata.requested = bytes;
    m->outstanding += bytes;
    ++m->allocations;
    if (m->outstanding > m->peak) m->peak = m->outstanding;
    if (m->outstanding > m->call_peak) m->call_peak = m->outstanding;
    return h + 1;
}

static void tracked_free(void *ptr, void *user)
{
    if (!ptr) return;
    memory_tracker *m = user;
    cooperate(m);
    allocation_header *h = (allocation_header *)ptr - 1;
    if (h->metadata.requested > m->outstanding) abort();
    m->outstanding -= h->metadata.requested;
    heap_caps_free(h);
}

static int compare_double(const void *a, const void *b)
{
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

/* Inclusive linear interpolation: rank = p * (n - 1). */
static double quantile(const double *values, unsigned n, double p)
{
    if (!n) return NAN;
    double sorted[DECISIONS];
    for (unsigned i = 0; i < n; ++i) sorted[i] = values[i];
    qsort(sorted, n, sizeof(sorted[0]), compare_double);
    double rank = p * (n - 1U);
    unsigned lo = (unsigned)rank;
    unsigned hi = lo + 1U < n ? lo + 1U : lo;
    return sorted[lo] + (rank - lo) * (sorted[hi] - sorted[lo]);
}

static void heap_snapshot(const char *phase, unsigned repetition,
                          unsigned scene, unsigned horizon)
{
    const uint32_t caps[2] = {
        MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT,
        MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT
    };
    const char *names[2] = {"internal", "psram"};
    for (unsigned i = 0; i < 2; ++i) {
        printf("HEAP,%s,%u,%u,%u,%s,%zu,%zu,%zu,%zu\n", phase,
               repetition, scene, horizon, names[i],
               heap_caps_get_total_size(caps[i]),
               heap_caps_get_free_size(caps[i]),
               heap_caps_get_minimum_free_size(caps[i]),
               heap_caps_get_largest_free_block(caps[i]));
    }
}

static unsigned find_action(const cmdp_action *a, size_t count)
{
    for (size_t i = 0; i < count; ++i) {
        const cmdp_action *b = &catalog[i];
        if (a->bitrate_kbps == b->bitrate_kbps &&
            a->frame_rate_fps == b->frame_rate_fps &&
            a->gop_images == b->gop_images &&
            a->aggregation_records == b->aggregation_records &&
            a->recovery_mode == b->recovery_mode) return (unsigned)i;
    }
    return (unsigned)count;
}

static bool run_case(unsigned repetition, unsigned scene_id,
                     unsigned horizon, size_t count, uint32_t caps)
{
    cmdp_config config;
    cmdp_scene scene;
    if (cmdp_load_calibration(CONFIG_CMDP_CALIBRATION, scene_id,
                              &config, &scene) != CMDP_OK) return false;
    const double window_s = scene.duration_s / DECISIONS;
    const size_t budget = cmdp_evaluation_bound(count, 3, BEAM_WIDTH);
    memory_tracker memory = {.caps = caps, .last_yield_us = esp_timer_get_time()};
    cmdp_allocator allocator = {tracked_allocate, tracked_free, &memory};
    cmdp_state state;
    cmdp_state_init(&state);
    cmdp_action previous = cmdp_baseline_action();
    decision_record records[DECISIONS] = {0};
    double times[DECISIONS] = {0};
    unsigned completed = 0, fallback_count = 0, feasible_windows = 0;
    int final_status = CMDP_OK;
    size_t total_evaluations = 0, maximum_extra = 0, planner_yields = 0;
    int64_t decoded_images = 0, decoded_bytes = 0;
    double quality_sum = 0, latency_sum = 0, elapsed_ms = 0;
    uint64_t sum_task_cpu_us = 0, sum_measurement_us = 0, sum_planner_us = 0;
    heap_snapshot("before_run", repetition, scene_id, horizon);

    for (unsigned step = 0; step < DECISIONS; ++step) {
        const unsigned remaining = DECISIONS - step;
        const unsigned depth = horizon < remaining ? horizon : remaining;
        cmdp_plan_result plan = {0};
        size_t before = memory.outstanding;
        size_t yields_before = memory.cooperative_yields;
        memory.call_peak = before;

        /* Preserve planner-only timing. The wider interval also contains the
         * forced runtime-accounting boundaries and their instrumentation. */
        int64_t measurement_start_us = esp_timer_get_time();
        uint64_t task_counter_start_us = task_runtime_boundary();
        int64_t start_us = esp_timer_get_time();
        int status = cmdp_plan(&state, &previous, catalog, count, &scene,
                               &config, window_s, depth, BEAM_WIDTH, budget,
                               &plan, &allocator);
        int64_t end_us = esp_timer_get_time();
        uint64_t task_counter_end_us = task_runtime_boundary();
        int64_t measurement_end_us = esp_timer_get_time();
        if (task_counter_end_us < task_counter_start_us || end_us < start_us ||
            measurement_end_us < measurement_start_us) {
            puts("ERROR,nonmonotonic_simulated_clock");
            abort();
        }
        uint64_t task_cpu_us = task_counter_end_us - task_counter_start_us;
        const double ms = (end_us - start_us) / 1000.0;
        size_t call_peak = memory.call_peak;
        size_t call_yields = memory.cooperative_yields - yields_before;
        /* A plan returns indices only: all temporary allocations must be freed. */
        if (memory.outstanding != before) {
            printf("ERROR,planner_memory_imbalance,%u,%u,%u,%u,%zu,%zu\n",
                   repetition, scene_id, horizon, step, before, memory.outstanding);
            abort();
        }
        if (status != CMDP_OK && status != CMDP_NO_FEASIBLE) {
            printf("ERROR,planner_status,%u,%u,%u,%u,%d,%.6f\n",
                   repetition, scene_id, horizon, step, status, ms);
            final_status = status;
            break; /* An allocation failure is not a feasible-set fallback. */
        }
        bool fallback = status == CMDP_NO_FEASIBLE;
        if (!fallback && (!plan.found || !plan.depth || plan.path[0] >= count)) {
            final_status = CMDP_INVALID;
            printf("ERROR,invalid_plan,%u,%u,%u,%u\n",
                   repetition, scene_id, horizon, step);
            break;
        }
        cmdp_action chosen = fallback ? cmdp_fallback_action() : catalog[plan.path[0]];
        cmdp_state next;
        cmdp_state_init(&next);
        cmdp_outcome outcome;
        int transition_status = cmdp_transition(&state, &chosen, &scene, &config,
                                                window_s, true, &next, &outcome,
                                                &allocator);
        if (transition_status != CMDP_OK) {
            cmdp_state_free(&next, &allocator);
            final_status = transition_status;
            printf("ERROR,execution_transition,%u,%u,%u,%u,%d\n",
                   repetition, scene_id, horizon, step, transition_status);
            break;
        }
        cmdp_state_free(&state, &allocator);
        state = next;
        previous = chosen;
        outcome.cpu_cost = (double)plan.transition_evaluations / (double)budget;
        records[step] = (decision_record){
            .ms = ms, .evaluations = plan.transition_evaluations,
            .planner_start_us = start_us, .planner_end_us = end_us,
            .measurement_start_us = measurement_start_us,
            .measurement_end_us = measurement_end_us,
            .task_counter_start_us = task_counter_start_us,
            .task_counter_end_us = task_counter_end_us, .task_cpu_us = task_cpu_us,
            .requested_peak = call_peak, .additional_peak = call_peak - before,
            .cooperative_yields = call_yields,
            .action_id = find_action(&chosen, count), .fallback = fallback,
            .planner_status = status, .outcome = outcome
        };
        times[step] = ms;
        elapsed_ms += ms;
        sum_planner_us += (uint64_t)(end_us - start_us);
        sum_measurement_us += (uint64_t)(measurement_end_us - measurement_start_us);
        sum_task_cpu_us += task_cpu_us;
        total_evaluations += plan.transition_evaluations;
        planner_yields += call_yields;
        if (call_peak - before > maximum_extra) maximum_extra = call_peak - before;
        fallback_count += fallback;
        feasible_windows += cmdp_feasible(&outcome, &config);
        decoded_images += outcome.decoded_images;
        decoded_bytes += outcome.decoded_bytes;
        if (outcome.decoded_images > 0) {
            quality_sum += outcome.psnr_y_db * outcome.decoded_images;
            latency_sum += outcome.latency_ms * outcome.decoded_images;
        }
        ++completed;
        /* Emit progress after each completed decision, outside both intervals. */
        print_decision(repetition, scene_id, horizon, step, count, &records[step]);
        /* Yield between bounded decisions, outside timing. Watchdogs remain enabled. */
        vTaskDelay(1);
    }

    cmdp_state_free(&state, &allocator);
    if (memory.outstanding) abort();
    const double simulated_s = completed * window_s;
    printf("SUMMARY,%u,%u,%u,%u,%zu,%u,%d,%.6f,%.6f,%.6f,%.6f,%zu,%zu,%zu,"
           "%zu,%zu,%zu,%zu,%u,%u,%.9f,%.9f,%.9f,%.9f,%.9f\n",
           (unsigned)CONFIG_CMDP_CALIBRATION, repetition, scene_id, horizon, count,
           completed, final_status, quantile(times, completed, 0.5),
           quantile(times, completed, 0.95), quantile(times, completed, 1.0),
           elapsed_ms, total_evaluations, memory.peak, maximum_extra,
           memory.allocations, memory.failures, planner_yields,
           memory.cooperative_yields, fallback_count, feasible_windows,
           simulated_s > 0 ? decoded_images / simulated_s : NAN,
           simulated_s > 0 ? 8.0 * decoded_bytes / simulated_s / 1000.0 : NAN,
           decoded_images ? quality_sum / decoded_images : NAN,
           decoded_images ? latency_sum / decoded_images : NAN,
           CONFIG_CMDP_REFERENCE_POWER_MW > 0
               ? CONFIG_CMDP_REFERENCE_POWER_MW * elapsed_ms / 1000000.0 : NAN);
    printf("SIM_CPU_SUMMARY,%u,%u,%u,%u,%u,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%.9f\n",
           (unsigned)CONFIG_CMDP_CALIBRATION, repetition, scene_id, horizon, completed,
           sum_planner_us, sum_measurement_us, sum_task_cpu_us,
           sum_measurement_us > 0 ? 100.0 * sum_task_cpu_us / sum_measurement_us : NAN);
    heap_snapshot("after_run", repetition, scene_id, horizon);
    fflush(stdout);
    return final_status == CMDP_OK && completed == DECISIONS;
}

void app_main(void)
{
#if CONFIG_CMDP_ALLOCATE_PSRAM
    const uint32_t caps = MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT;
    const char *allocator_name = "psram";
#else
    const uint32_t caps = MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT;
    const char *allocator_name = "internal";
#endif
#if CONFIG_CMDP_INCLUDE_A1_A2
    const bool expanded = true;
#else
    const bool expanded = false;
#endif
    const size_t count = cmdp_catalog(catalog, CMDP_MAX_ACTIONS, expanded);
    printf("META,idf,%s,target,%s,cpu_config_mhz,%d,allocator,%s,calibration,%u,"
           "catalog,%zu,repetitions,%u,decisions,%u,beam_width,%u,reference_power_mW,%d,"
           "cooperative_yield_period_ms,%d,runs_per_instance,1\n",
           esp_get_idf_version(), CONFIG_IDF_TARGET, CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ,
           allocator_name, (unsigned)CONFIG_CMDP_CALIBRATION, count,
           REPETITIONS, DECISIONS, BEAM_WIDTH, CONFIG_CMDP_REFERENCE_POWER_MW,
           CONFIG_CMDP_YIELD_PERIOD_MS);
    puts("NOTE,standalone_model_benchmark_no_camera_or_radio_commands");
    puts("NOTE,emulated_times_not_cycle_accurate_hardware_times");
    puts("NOTE,SIM_CPU_is_scheduler_attributed_task_time_including_interrupt_time_while_current");
    puts("NOTE,SIM_CPU_window_includes_forced_yield_and_counter_read_overhead_excludes_blocked_task_time");
    puts("NOTE,conditional_reference_energy_uses_explicit_reference_power_not_measured_energy_nan_when_disabled");
    puts("HEAP_HEADER,phase,repetition,scene,horizon,region,total_bytes,free_bytes,"
         "boot_region_low_watermark_sum_bytes,largest_free_block_bytes");
    puts("DECISION_HEADER,calibration,repetition,scene,horizon,step,catalog,action_id,"
         "fallback,planner_status,planner_ms,evaluations,peak_requested_in_call_bytes,"
         "additional_peak_above_input_state_bytes,planner_cooperative_yields,"
         "decoded_frames,frames_s,bitrate_kbps,"
         "estimated_psnr_y_db,mean_model_latency_ms");
    puts("SUMMARY_HEADER,calibration,repetition,scene,horizon,catalog,completed_decisions,"
         "status,median_ms,p95_ms,max_ms,sum_planner_ms,evaluations,"
         "run_peak_requested_bytes,max_additional_planner_bytes,allocations,allocation_failures,"
         "planner_cooperative_yields,run_cooperative_yields,"
         "fallback_count,feasible_windows,frames_s,bitrate_kbps,estimated_psnr_y_db,"
         "mean_model_latency_ms,conditional_reference_energy_J");
    puts("SIM_CPU_HEADER,calibration,repetition,scene,horizon,step,planner_start_us,planner_end_us,"
         "measurement_start_us,measurement_end_us,task_counter_start_us,task_counter_end_us,"
         "task_cpu_us,measurement_elapsed_us,task_cpu_one_core_pct");
    puts("SIM_CPU_SUMMARY_HEADER,calibration,repetition,scene,horizon,completed_decisions,"
         "sum_planner_us,sum_measurement_elapsed_us,sum_task_cpu_us,task_cpu_one_core_pct");
    if (count != (expanded ? 434U : 432U) || !heap_caps_get_total_size(caps)) {
        puts("ERROR,configuration_or_selected_heap_unavailable_no_results_generated");
        return;
    }
    /* One firmware serves six fresh emulator processes. Read the selection
     * after the host observes SIM_READY and injects e.g. "0 1\n". Retry EOF
     * because the UART VFS can be nonblocking before input arrives. */
    unsigned selected_scene = 0, selected_horizon = 0;
    char line[32];
    size_t used = 0;
    puts("SIM_READY");
    fflush(stdout);
    for (;;) {
        int ch = getchar();
        if (ch == EOF) {
            clearerr(stdin);
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }
        if (ch == '\r') continue;
        if (ch == '\n') {
            line[used] = '\0';
            char extra;
            if (sscanf(line, "%u %u %c", &selected_scene, &selected_horizon, &extra) == 2 &&
                selected_scene <= 1 && selected_horizon >= 1 && selected_horizon <= 3) {
                break;
            }
            puts("ERROR,invalid_case_selection_expected_scene_0_or_1_and_horizon_1_to_3");
            used = 0;
            continue;
        }
        if (used < sizeof(line) - 1) line[used++] = (char)ch;
    }
    printf("SIM_SELECTED,%u,%u\n", selected_scene, selected_horizon);
    fflush(stdout);
    if (!run_case(1, selected_scene, selected_horizon, count, caps)) {
        puts("ERROR,benchmark_stopped_after_incomplete_run");
        fflush(stdout);
        return;
    }
    printf("SIM_DONE,%u,%u,1_run_12_decisions\n", selected_scene, selected_horizon);
    fflush(stdout);
}
