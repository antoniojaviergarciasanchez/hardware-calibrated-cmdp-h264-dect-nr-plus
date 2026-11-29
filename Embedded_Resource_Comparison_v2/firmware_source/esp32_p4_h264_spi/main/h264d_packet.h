#pragma once

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define H264D_PACKET_SIZE 64U
#define H264D_HEADER_SIZE 10U
#define H264D_PAYLOAD_SIZE (H264D_PACKET_SIZE - H264D_HEADER_SIZE)
#define H264D_MAGIC0 0xA5U
#define H264D_MAGIC1 0x5AU
#define H264D_VERSION 0x01U
#define H264D_PADDING_BYTE 0xFFU

typedef enum {
    H264D_PACKET_IDLE = 0x00,
    H264D_PACKET_NAL_SINGLE = 0x01,
    H264D_PACKET_NAL_FIRST = 0x02,
    H264D_PACKET_NAL_CONT = 0x03,
    H264D_PACKET_NAL_LAST = 0x04,
    H264D_PACKET_SPS = 0x10,
    H264D_PACKET_PPS = 0x11,
} h264d_packet_type_t;

typedef struct {
    h264d_packet_type_t type;
    uint16_t sequence;
    const uint8_t *payload;
    size_t payload_len;
} h264d_packet_view_t;

int h264d_build_packet(
    h264d_packet_type_t type,
    uint16_t sequence,
    const uint8_t *payload,
    size_t payload_len,
    uint8_t out_packet[H264D_PACKET_SIZE]
);

int h264d_parse_packet(
    const uint8_t packet[H264D_PACKET_SIZE],
    h264d_packet_view_t *out_view
);

int h264d_packet_self_test(void);

#ifdef __cplusplus
}
#endif
