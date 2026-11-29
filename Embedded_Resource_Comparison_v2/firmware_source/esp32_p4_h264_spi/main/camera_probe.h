#pragma once

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    int xclk_pin;
    int power_enable_pin;
    int sda_pin;
    int scl_pin;
    uint32_t xclk_hz;
    uint32_t i2c_hz;
} camera_probe_config_t;

#define CAMERA_PROBE_DEFAULT_CONFIG()      \
    {                                      \
        .xclk_pin = 11,                    \
        .power_enable_pin = 12,            \
        .sda_pin = 14,                     \
        .scl_pin = 13,                     \
        .xclk_hz = 24000000,               \
        .i2c_hz = 400000,                  \
    }

esp_err_t camera_probe_run(const camera_probe_config_t *config);
esp_err_t camera_probe_detect_sensor(const camera_probe_config_t *config);

#ifdef __cplusplus
}
#endif
