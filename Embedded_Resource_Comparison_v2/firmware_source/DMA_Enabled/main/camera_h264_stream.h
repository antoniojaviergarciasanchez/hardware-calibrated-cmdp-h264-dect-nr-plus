#pragma once

#include "camera_probe.h"
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    uint16_t capture_width;
    uint16_t capture_height;
    uint16_t width;
    uint16_t height;
    uint8_t fps;
    uint32_t bitrate;
    uint8_t gop;
    uint8_t frame_count;
    uint8_t qp_min;
    uint8_t qp_max;
} camera_h264_stream_config_t;

#define CAMERA_H264_STREAM_DEFAULT_CONFIG() \
    {                                      \
        .capture_width = 1280,             \
        .capture_height = 720,             \
        .width = 1008,                     \
        .height = 576,                     \
        .fps = 10,                         \
        .bitrate = 300000,                 \
        .gop = 5,                          \
        .frame_count = 0,                  \
        .qp_min = 30,                      \
        .qp_max = 44,                      \
    }

esp_err_t camera_h264_stream_run(
    const camera_probe_config_t *camera_config,
    const camera_h264_stream_config_t *h264_config
);

#ifdef __cplusplus
}
#endif
