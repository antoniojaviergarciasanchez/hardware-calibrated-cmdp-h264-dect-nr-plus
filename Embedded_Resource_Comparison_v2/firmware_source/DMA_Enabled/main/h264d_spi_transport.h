#pragma once

#include "esp_err.h"
#include "h264d_packet.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    int sclk_pin;
    int mosi_pin;
    int miso_pin;
    int cs_pin;
    int ready_pin;
    uint32_t queue_len;
} h264d_spi_transport_config_t;

#define H264D_SPI_TRANSPORT_DEFAULT_CONFIG() \
    {                                        \
        .sclk_pin = 6,                       \
        .mosi_pin = 8,                       \
        .miso_pin = 10,                      \
        .cs_pin = 7,                         \
        .ready_pin = 34,                     \
        .queue_len = 2048,                   \
    }

esp_err_t h264d_spi_transport_init(const h264d_spi_transport_config_t *config);

esp_err_t h264d_spi_transport_send_nal(
    h264d_packet_type_t single_packet_type,
    const uint8_t *nal,
    size_t nal_len
);

bool h264d_spi_transport_is_ready(void);

void h264d_spi_transport_get_stats(uint32_t *sent_packets, uint32_t *dropped_packets);

uint32_t h264d_spi_transport_queue_depth(void);

#ifdef __cplusplus
}
#endif
