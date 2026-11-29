#include "h264d_packet.h"

#include <string.h>

static int h264d_type_is_valid(uint8_t type)
{
    switch (type) {
    case H264D_PACKET_IDLE:
    case H264D_PACKET_NAL_SINGLE:
    case H264D_PACKET_NAL_FIRST:
    case H264D_PACKET_NAL_CONT:
    case H264D_PACKET_NAL_LAST:
    case H264D_PACKET_SPS:
    case H264D_PACKET_PPS:
        return 1;
    default:
        return 0;
    }
}

static uint16_t h264d_crc16(const uint8_t *data, size_t len)
{
    uint16_t crc = 0xFFFFU;

    for (size_t i = 0; i < len; i++) {
        crc ^= (uint16_t)data[i] << 8;
        for (int bit = 0; bit < 8; bit++) {
            if ((crc & 0x8000U) != 0) {
                crc = (uint16_t)((crc << 1) ^ 0x1021U);
            } else {
                crc <<= 1;
            }
        }
    }

    return crc;
}

int h264d_build_packet(
    h264d_packet_type_t type,
    uint16_t sequence,
    const uint8_t *payload,
    size_t payload_len,
    uint8_t out_packet[H264D_PACKET_SIZE]
)
{
    if (out_packet == NULL) {
        return -1;
    }
    if (!h264d_type_is_valid((uint8_t)type)) {
        return -2;
    }
    if (payload_len > H264D_PAYLOAD_SIZE) {
        return -3;
    }
    if (payload_len > 0 && payload == NULL) {
        return -4;
    }

    memset(out_packet, H264D_PADDING_BYTE, H264D_PACKET_SIZE);
    out_packet[0] = H264D_MAGIC0;
    out_packet[1] = H264D_MAGIC1;
    out_packet[2] = H264D_VERSION;
    out_packet[3] = (uint8_t)type;
    out_packet[4] = (uint8_t)(sequence & 0xFFU);
    out_packet[5] = (uint8_t)((sequence >> 8) & 0xFFU);
    out_packet[6] = (uint8_t)(payload_len & 0xFFU);
    out_packet[7] = (uint8_t)((payload_len >> 8) & 0xFFU);
    uint16_t crc = h264d_crc16(payload, payload_len);
    out_packet[8] = (uint8_t)(crc & 0xFFU);
    out_packet[9] = (uint8_t)((crc >> 8) & 0xFFU);

    if (payload_len > 0) {
        memcpy(&out_packet[H264D_HEADER_SIZE], payload, payload_len);
    }

    return 0;
}

int h264d_parse_packet(
    const uint8_t packet[H264D_PACKET_SIZE],
    h264d_packet_view_t *out_view
)
{
    if (packet == NULL || out_view == NULL) {
        return -1;
    }
    if (packet[0] != H264D_MAGIC0 || packet[1] != H264D_MAGIC1) {
        return -2;
    }
    if (packet[2] != H264D_VERSION) {
        return -3;
    }
    if (!h264d_type_is_valid(packet[3])) {
        return -4;
    }

    size_t payload_len = (size_t)packet[6] | ((size_t)packet[7] << 8);
    if (payload_len > H264D_PAYLOAD_SIZE) {
        return -5;
    }
    uint16_t expected_crc = (uint16_t)packet[8] | ((uint16_t)packet[9] << 8);
    uint16_t actual_crc = h264d_crc16(&packet[H264D_HEADER_SIZE], payload_len);
    if (actual_crc != expected_crc) {
        return -6;
    }

    out_view->type = (h264d_packet_type_t)packet[3];
    out_view->sequence = (uint16_t)packet[4] | ((uint16_t)packet[5] << 8);
    out_view->payload = &packet[H264D_HEADER_SIZE];
    out_view->payload_len = payload_len;
    return 0;
}

int h264d_packet_self_test(void)
{
    static const uint8_t sample_sps[] = {0x67, 0x42, 0x00, 0x1f};
    uint8_t packet[H264D_PACKET_SIZE];
    h264d_packet_view_t view = {0};

    if (h264d_build_packet(H264D_PACKET_SPS, 42, sample_sps, sizeof(sample_sps), packet) != 0) {
        return -1;
    }
    if (h264d_parse_packet(packet, &view) != 0) {
        return -2;
    }
    if (view.type != H264D_PACKET_SPS || view.sequence != 42 || view.payload_len != sizeof(sample_sps)) {
        return -3;
    }
    if (memcmp(view.payload, sample_sps, sizeof(sample_sps)) != 0) {
        return -4;
    }

    if (h264d_build_packet(H264D_PACKET_NAL_SINGLE, 0, NULL, H264D_PAYLOAD_SIZE + 1, packet) == 0) {
        return -5;
    }

    packet[0] = 0x00;
    if (h264d_parse_packet(packet, &view) == 0) {
        return -6;
    }

    return 0;
}
