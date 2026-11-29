#include "cmdp.h"

#include <string.h>

void cmdp_config_default(cmdp_config *config)
{
    if (config == NULL) {
        return;
    }
    memset(config, 0, sizeof(*config));
    config->nominal_fps = 10;
    config->reference_bitrate_kbps = 200;
    config->reference_gop = 3;
    config->record_bytes = 64;
    config->payload_bytes = 54;
    config->h4dx_header_bytes = 8;
    config->application_limit_bytes = 700;
    config->spi_clock_hz = 8000000.0;
    config->uart_baud = 921600.0;
    config->uart_bits_per_byte = 10;
    config->capacities[0] = 2048;
    config->capacities[1] = 128;
    config->capacities[2] = 16384;
    config->occupancy_threshold = 0.75;
    config->latency_max_ms = 500.0;
    config->cpu_cost_max = 1.0;
    config->service_bps = 450000.0;
    config->request_interval_ms = 2.1;
    config->delivery_ratio = 1.0;
    config->idr_p_ratio = 3.0;
    config->size_exponent = 0.5;
    config->quality_gain_db = 6.0;
    config->freshness_limit_ms = 500.0;
    config->latency_offset_ms = 350.4126206752743;
    config->parameter_sets_present = true;
    config->rebase_capture_clock = true;
    config->gamma = 0.95;
    for (size_t i = 0; i < 5; ++i) {
        config->change_weights[i] = 0.2;
    }
    config->change_ranges[0] = 150.0;
    config->change_ranges[1] = 4.0;
    config->change_ranges[2] = 7.0;
    config->change_ranges[3] = 6.0;
    config->quality_weight = 1.0;
    config->latency_weight = 0.2;
    config->age_weight = 0.2;
    config->undecodable_weight = 2.0;
    config->change_weight = 0.05;
    config->quality_norm = 40.0;
    config->latency_norm = 500.0;
    config->age_norm = 500.0;
}

cmdp_action cmdp_baseline_action(void)
{
    const cmdp_action action = {200, 10, 3, 10, CMDP_IDR_GATED};
    return action;
}

cmdp_action cmdp_fallback_action(void)
{
    const cmdp_action action = {150, 6, 3, 4, CMDP_IDR_GATED};
    return action;
}

size_t cmdp_catalog(cmdp_action *actions, size_t capacity, bool include_a1_a2)
{
    static const int rates[] = {150, 200, 250, 300};
    static const int frames[] = {6, 8, 10};
    static const int gops[] = {3, 6, 10};
    static const int aggregations[] = {4, 6, 8, 10};
    static const cmdp_mode modes[] = {CMDP_RETAIN, CMDP_DROP_OLD, CMDP_IDR_GATED};
    const size_t required = include_a1_a2 ? 434U : 432U;
    size_t index = 0;

    if (actions == NULL) {
        return capacity == 0 ? required : 0;
    }
    if (capacity < required) {
        return 0;
    }
    /* This is Python itertools.product(R, F, G, A, D) order. */
    for (size_t r = 0; r < sizeof(rates) / sizeof(rates[0]); ++r) {
        for (size_t f = 0; f < sizeof(frames) / sizeof(frames[0]); ++f) {
            for (size_t g = 0; g < sizeof(gops) / sizeof(gops[0]); ++g) {
                for (size_t a = 0; a < sizeof(aggregations) / sizeof(aggregations[0]); ++a) {
                    for (size_t d = 0; d < sizeof(modes) / sizeof(modes[0]); ++d) {
                        const cmdp_action action = {
                            rates[r], frames[f], gops[g], aggregations[a], modes[d]
                        };
                        actions[index++] = action;
                    }
                }
            }
        }
    }
    if (include_a1_a2) {
        const cmdp_action a1 = {150, 7, 4, 10, CMDP_IDR_GATED};
        const cmdp_action a2 = {250, 11, 5, 10, CMDP_IDR_GATED};
        actions[index++] = a1;
        actions[index++] = a2;
    }
    return index;
}
