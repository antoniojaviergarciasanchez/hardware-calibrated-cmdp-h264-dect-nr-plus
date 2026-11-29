#include "camera_h264_stream.h"

#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "driver/isp.h"
#include "esp_cache.h"
#include "esp_cam_ctlr.h"
#include "esp_cam_ctlr_csi.h"
#include "esp_cam_sensor.h"
#include "esp_cam_sensor_types.h"
#include "esp_cam_sensor_xclk.h"
#include "esp_check.h"
#include "esp_heap_caps.h"
#include "esp_h264_enc_single.h"
#include "esp_h264_enc_single_hw.h"
#include "esp_h264_types.h"
#include "esp_ldo_regulator.h"
#include "esp_log.h"
#include "esp_sccb_i2c.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "h264d_spi_transport.h"
#include "h264d_packet.h"
#include "ov2710.h"

#include <inttypes.h>
#include <stdbool.h>
#include <string.h>

static const char *TAG = "camera_h264";

#define MIPI_PHY_LDO_CHAN_ID 3
#define MIPI_PHY_LDO_VOLTAGE_MV 2500
#define CSI_LANE_BITRATE_MBPS 800
#define CACHE_LINE_SIZE 64
#define PARAM_SET_CACHE_SIZE 256
#define CAMERA_BUFFER_COUNT 3
#define SPI_BACKLOG_SKIP_THRESHOLD_PACKETS 384U

typedef struct {
    esp_cam_sensor_xclk_handle_t xclk;
    i2c_master_bus_handle_t i2c_bus;
    esp_sccb_io_handle_t sccb;
    esp_cam_sensor_device_t *sensor;
    esp_ldo_channel_handle_t mipi_ldo;
    esp_cam_ctlr_handle_t cam_ctlr;
    isp_proc_handle_t isp;
    esp_h264_enc_handle_t encoder;
    uint8_t *camera_buffers[CAMERA_BUFFER_COUNT];
    QueueHandle_t free_buffers;
    QueueHandle_t done_frames;
    uint8_t *encoder_input;
    uint8_t *h264_buffer;
    uint8_t *packet_scratch;
    uint8_t cached_sps[PARAM_SET_CACHE_SIZE];
    uint8_t cached_pps[PARAM_SET_CACHE_SIZE];
    size_t camera_buffer_len;
    size_t encoder_input_len;
    size_t h264_buffer_len;
    size_t cached_sps_len;
    size_t cached_pps_len;
    uint16_t packet_sequence;
} camera_h264_stream_ctx_t;

static uint16_t align16(uint16_t value)
{
    return (uint16_t)((value + 15U) & ~15U);
}

static size_t align_cache(size_t value)
{
    return (value + CACHE_LINE_SIZE - 1U) & ~(CACHE_LINE_SIZE - 1U);
}

static esp_err_t enable_camera_power(int pin)
{
    gpio_config_t io_conf = {
        .pin_bit_mask = 1ULL << pin,
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&io_conf), TAG, "camera power GPIO config failed");
    ESP_RETURN_ON_ERROR(gpio_set_level(pin, 1), TAG, "camera power enable failed");
    vTaskDelay(pdMS_TO_TICKS(20));
    return ESP_OK;
}

static esp_err_t start_xclk(const camera_probe_config_t *config, camera_h264_stream_ctx_t *ctx)
{
    ESP_RETURN_ON_ERROR(
        esp_cam_sensor_xclk_allocate(ESP_CAM_SENSOR_XCLK_ESP_CLOCK_ROUTER, &ctx->xclk),
        TAG,
        "XCLK allocation failed"
    );

    esp_cam_sensor_xclk_config_t xclk_config = {
        .esp_clock_router_cfg = {
            .xclk_pin = config->xclk_pin,
            .xclk_freq_hz = config->xclk_hz,
        },
    };

    ESP_RETURN_ON_ERROR(esp_cam_sensor_xclk_start(ctx->xclk, &xclk_config), TAG, "XCLK start failed");
    vTaskDelay(pdMS_TO_TICKS(10));
    return ESP_OK;
}

static esp_err_t init_sensor(
    const camera_probe_config_t *camera_config,
    const camera_h264_stream_config_t *h264_config,
    camera_h264_stream_ctx_t *ctx
)
{
    ESP_RETURN_ON_ERROR(enable_camera_power(camera_config->power_enable_pin), TAG, "camera power failed");
    ESP_RETURN_ON_ERROR(start_xclk(camera_config, ctx), TAG, "camera XCLK failed");

    i2c_master_bus_config_t i2c_config = {
        .clk_source = I2C_CLK_SRC_DEFAULT,
        .i2c_port = I2C_NUM_0,
        .scl_io_num = camera_config->scl_pin,
        .sda_io_num = camera_config->sda_pin,
        .glitch_ignore_cnt = 7,
        .flags.enable_internal_pullup = true,
    };
    ESP_RETURN_ON_ERROR(i2c_new_master_bus(&i2c_config, &ctx->i2c_bus), TAG, "I2C init failed");

    sccb_i2c_config_t sccb_config = {
        .dev_addr_length = I2C_ADDR_BIT_LEN_7,
        .device_address = OV2710_SCCB_ADDR,
        .scl_speed_hz = camera_config->i2c_hz,
    };
    ESP_RETURN_ON_ERROR(sccb_new_i2c_io(ctx->i2c_bus, &sccb_config, &ctx->sccb), TAG, "SCCB init failed");

    esp_cam_sensor_config_t sensor_config = {
        .sccb_handle = ctx->sccb,
        .reset_pin = -1,
        .pwdn_pin = -1,
        .xclk_pin = -1,
        .xclk_freq_hz = (int32_t)camera_config->xclk_hz,
        .sensor_port = ESP_CAM_SENSOR_MIPI_CSI,
    };

    ctx->sensor = ov2710_detect(&sensor_config);
    ESP_RETURN_ON_FALSE(ctx->sensor != NULL, ESP_ERR_NOT_FOUND, TAG, "OV2710 detect failed");

    esp_cam_sensor_format_array_t formats = {0};
    ESP_RETURN_ON_ERROR(esp_cam_sensor_query_format(ctx->sensor, &formats), TAG, "format query failed");

    const esp_cam_sensor_format_t *selected = NULL;
    for (uint32_t i = 0; i < formats.count; i++) {
        const esp_cam_sensor_format_t *fmt = &formats.format_array[i];
        if (fmt->port == ESP_CAM_SENSOR_MIPI_CSI &&
            fmt->width == h264_config->capture_width &&
            fmt->height == h264_config->capture_height) {
            selected = fmt;
            break;
        }
    }
    ESP_RETURN_ON_FALSE(selected != NULL, ESP_ERR_NOT_SUPPORTED, TAG, "requested camera format not found");
    ESP_RETURN_ON_ERROR(esp_cam_sensor_set_format(ctx->sensor, selected), TAG, "sensor format set failed");

    int ae_level = 96;
    esp_err_t ae_ret = esp_cam_sensor_set_para_value(
        ctx->sensor,
        ESP_CAM_SENSOR_AE_LEVEL,
        &ae_level,
        sizeof(ae_level)
    );
    if (ae_ret != ESP_OK) {
        ESP_LOGW(TAG, "sensor AE level set skipped: %s", esp_err_to_name(ae_ret));
    }

    ESP_LOGI(TAG, "sensor ready: %s %ux%u @ %u fps",
             esp_cam_sensor_get_name(ctx->sensor),
             (unsigned)selected->width,
             (unsigned)selected->height,
             (unsigned)selected->fps);
    return ESP_OK;
}

static bool IRAM_ATTR camera_get_buffer_cb(
    esp_cam_ctlr_handle_t handle,
    esp_cam_ctlr_trans_t *trans,
    void *user_data
)
{
    (void)handle;
    camera_h264_stream_ctx_t *ctx = (camera_h264_stream_ctx_t *)user_data;
    BaseType_t task_woken = pdFALSE;
    uint8_t *buffer = NULL;

    if (xQueueReceiveFromISR(ctx->free_buffers, &buffer, &task_woken) == pdTRUE && buffer != NULL) {
        trans->buffer = buffer;
        trans->buflen = ctx->camera_buffer_len;
    }
    return task_woken == pdTRUE;
}

static bool IRAM_ATTR camera_finished_cb(
    esp_cam_ctlr_handle_t handle,
    esp_cam_ctlr_trans_t *trans,
    void *user_data
)
{
    (void)handle;
    camera_h264_stream_ctx_t *ctx = (camera_h264_stream_ctx_t *)user_data;
    BaseType_t task_woken = pdFALSE;

    if (xQueueSendFromISR(ctx->done_frames, trans, &task_woken) != pdTRUE) {
        uint8_t *buffer = (uint8_t *)trans->buffer;
        (void)xQueueSendFromISR(ctx->free_buffers, &buffer, &task_woken);
    }
    return task_woken == pdTRUE;
}

static esp_err_t init_capture(
    const camera_h264_stream_config_t *config,
    camera_h264_stream_ctx_t *ctx
)
{
    esp_ldo_channel_config_t ldo_config = {
        .chan_id = MIPI_PHY_LDO_CHAN_ID,
        .voltage_mv = MIPI_PHY_LDO_VOLTAGE_MV,
    };
    ESP_RETURN_ON_ERROR(esp_ldo_acquire_channel(&ldo_config, &ctx->mipi_ldo), TAG, "MIPI PHY LDO failed");

    uint16_t width = align16(config->capture_width);
    uint16_t height = align16(config->capture_height);
    ctx->camera_buffer_len = align_cache((size_t)width * height * 2U);

    esp_cam_ctlr_csi_config_t csi_config = {
        .ctlr_id = 0,
        .h_res = width,
        .v_res = height,
        .lane_bit_rate_mbps = CSI_LANE_BITRATE_MBPS,
        .input_data_color_type = CAM_CTLR_COLOR_RAW10,
        .output_data_color_type = CAM_CTLR_COLOR_RAW10,
        .data_lane_num = 1,
        .byte_swap_en = false,
        .queue_items = 1,
    };
    // Keep CSI bridge in RAW10 bypass mode. ESP32-P4 revs without CSI color
    // conversion still allow the downstream ISP to produce YUV422 for DMA.
    ESP_RETURN_ON_ERROR(esp_cam_new_csi_ctlr(&csi_config, &ctx->cam_ctlr), TAG, "CSI controller failed");

    ctx->free_buffers = xQueueCreate(CAMERA_BUFFER_COUNT, sizeof(uint8_t *));
    ctx->done_frames = xQueueCreate(CAMERA_BUFFER_COUNT, sizeof(esp_cam_ctlr_trans_t));
    ESP_RETURN_ON_FALSE(ctx->free_buffers != NULL && ctx->done_frames != NULL, ESP_ERR_NO_MEM, TAG, "camera queues failed");

    for (size_t i = 0; i < CAMERA_BUFFER_COUNT; i++) {
        ctx->camera_buffers[i] = esp_cam_ctlr_alloc_buffer(
            ctx->cam_ctlr,
            ctx->camera_buffer_len,
            MALLOC_CAP_SPIRAM | MALLOC_CAP_DMA | MALLOC_CAP_8BIT
        );
        ESP_RETURN_ON_FALSE(ctx->camera_buffers[i] != NULL, ESP_ERR_NO_MEM, TAG, "camera buffer allocation failed");
        uint8_t *buffer = ctx->camera_buffers[i];
        ESP_RETURN_ON_FALSE(xQueueSend(ctx->free_buffers, &buffer, 0) == pdTRUE, ESP_FAIL, TAG, "camera free queue failed");
    }

    esp_cam_ctlr_evt_cbs_t callbacks = {
        .on_get_new_trans = camera_get_buffer_cb,
        .on_trans_finished = camera_finished_cb,
    };
    ESP_RETURN_ON_ERROR(
        esp_cam_ctlr_register_event_callbacks(ctx->cam_ctlr, &callbacks, ctx),
        TAG,
        "CSI callbacks failed"
    );

    esp_isp_processor_cfg_t isp_config = {
        .clk_hz = 80 * 1000 * 1000,
        .input_data_source = ISP_INPUT_DATA_SOURCE_CSI,
        .input_data_color_type = ISP_COLOR_RAW10,
        .output_data_color_type = ISP_COLOR_YUV422,
        .has_line_start_packet = false,
        .has_line_end_packet = false,
        .h_res = width,
        .v_res = height,
        .bayer_order = COLOR_RAW_ELEMENT_ORDER_BGGR,
    };
    ESP_RETURN_ON_ERROR(esp_isp_new_processor(&isp_config, &ctx->isp), TAG, "ISP processor failed");

    ESP_LOGI(TAG, "capture ready: %ux%u YUV422/UYVY buffer=%u",
             (unsigned)width,
             (unsigned)height,
             (unsigned)ctx->camera_buffer_len);
    return ESP_OK;
}

static esp_err_t configure_isp_color_pipeline(isp_proc_handle_t isp)
{
    esp_isp_demosaic_config_t demosaic = {
        .grad_ratio = {
            .integer = 2,
            .decimal = 5,
        },
        .padding_mode = ISP_DEMOSAIC_EDGE_PADDING_MODE_SRND_DATA,
    };
    ESP_RETURN_ON_ERROR(esp_isp_demosaic_configure(isp, &demosaic), TAG, "ISP demosaic config failed");
    ESP_RETURN_ON_ERROR(esp_isp_demosaic_enable(isp), TAG, "ISP demosaic enable failed");

    esp_isp_ccm_config_t ccm = {
        .matrix = {
            {1.0f, 0.0f, 0.0f},
            {0.0f, 1.0f, 0.0f},
            {0.0f, 0.0f, 1.0f},
        },
        .saturation = true,
        .flags.update_once_configured = true,
    };
    ESP_RETURN_ON_ERROR(esp_isp_ccm_configure(isp, &ccm), TAG, "ISP CCM config failed");
    ESP_RETURN_ON_ERROR(esp_isp_ccm_enable(isp), TAG, "ISP CCM enable failed");

    esp_isp_color_config_t color = {
        .color_contrast = {
            .integer = 1,
            .decimal = 0,
        },
        .color_saturation = {
            .integer = 1,
            .decimal = 16,
        },
        .color_hue = 0,
        .color_brightness = 24,
        .flags.update_once_configured = true,
    };
    ESP_RETURN_ON_ERROR(esp_isp_color_configure(isp, &color), TAG, "ISP color config failed");
    ESP_RETURN_ON_ERROR(esp_isp_color_enable(isp), TAG, "ISP color enable failed");

    return ESP_OK;
}

static esp_err_t init_encoder(const camera_h264_stream_config_t *config, camera_h264_stream_ctx_t *ctx)
{
    uint16_t width = align16(config->width);
    uint16_t height = align16(config->height);
    ctx->encoder_input_len = align_cache((size_t)width * height * 3U / 2U);
    ctx->h264_buffer_len = ctx->encoder_input_len;

    ctx->encoder_input = heap_caps_aligned_alloc(
        CACHE_LINE_SIZE,
        ctx->encoder_input_len,
        MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT
    );
    ESP_RETURN_ON_FALSE(ctx->encoder_input != NULL, ESP_ERR_NO_MEM, TAG, "H.264 input buffer allocation failed");

    ctx->h264_buffer = heap_caps_aligned_alloc(
        CACHE_LINE_SIZE,
        ctx->h264_buffer_len,
        MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT
    );
    ESP_RETURN_ON_FALSE(ctx->h264_buffer != NULL, ESP_ERR_NO_MEM, TAG, "H.264 output buffer allocation failed");

    ctx->packet_scratch = heap_caps_aligned_alloc(
        CACHE_LINE_SIZE,
        ctx->h264_buffer_len,
        MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT
    );
    ESP_RETURN_ON_FALSE(ctx->packet_scratch != NULL, ESP_ERR_NO_MEM, TAG, "packet scratch allocation failed");

    esp_h264_enc_cfg_hw_t encoder_config = {
        .pic_type = ESP_H264_RAW_FMT_O_UYY_E_VYY,
        .gop = config->gop,
        .fps = config->fps,
        .res = {
            .width = width,
            .height = height,
        },
        .rc = {
            .bitrate = config->bitrate,
            .qp_min = config->qp_min,
            .qp_max = config->qp_max,
        },
    };

    esp_h264_err_t h264_ret = esp_h264_enc_hw_new(&encoder_config, &ctx->encoder);
    ESP_RETURN_ON_FALSE(h264_ret == ESP_H264_ERR_OK, ESP_FAIL, TAG, "HW encoder create failed: %d", h264_ret);

    h264_ret = esp_h264_enc_open(ctx->encoder);
    ESP_RETURN_ON_FALSE(h264_ret == ESP_H264_ERR_OK, ESP_FAIL, TAG, "HW encoder open failed: %d", h264_ret);

    ESP_LOGI(TAG, "encoder ready: %ux%u fps=%u bitrate=%" PRIu32 " gop=%u qp=%u..%u",
             (unsigned)width,
             (unsigned)height,
             config->fps,
             config->bitrate,
             config->gop,
             config->qp_min,
             config->qp_max);
    return ESP_OK;
}

static void convert_uyvy_to_ouyy_evyy_scaled(
    const uint8_t *src,
    uint8_t *dst,
    uint16_t src_width,
    uint16_t src_height,
    uint16_t dst_width,
    uint16_t dst_height
)
{
    uint16_t aligned_width = align16(dst_width);
    uint32_t dst_stride = aligned_width * 3U / 2U;

    for (uint16_t y = 0; y < dst_height; y++) {
        uint16_t src_y = (uint16_t)(((uint32_t)y * src_height) / dst_height);
        const uint8_t *src_line = src + (size_t)src_y * src_width * 2U;
        uint8_t *dst_line = dst + (size_t)y * dst_stride;
        bool even_line = (y % 2U) == 0;

        for (uint16_t x = 0; x < dst_width; x += 2U) {
            uint16_t src_x0 = (uint16_t)(((uint32_t)x * src_width) / dst_width);
            uint16_t src_x1 = (uint16_t)((((uint32_t)x + 1U) * src_width) / dst_width);
            size_t src_pair0 = (size_t)(src_x0 / 2U) * 4U;
            size_t src_pair1 = (size_t)(src_x1 / 2U) * 4U;
            uint8_t y0 = (src_x0 & 1U) == 0 ? src_line[src_pair0 + 1U] : src_line[src_pair0 + 3U];
            uint8_t y1 = (src_x1 & 1U) == 0 ? src_line[src_pair1 + 1U] : src_line[src_pair1 + 3U];
            uint8_t u = (uint8_t)(((uint16_t)src_line[src_pair0 + 0U] + src_line[src_pair1 + 0U]) / 2U);
            uint8_t v = (uint8_t)(((uint16_t)src_line[src_pair0 + 2U] + src_line[src_pair1 + 2U]) / 2U);

            size_t dst_offset = (size_t)(x / 2U) * 3U;
            dst_line[dst_offset + 0U] = even_line ? u : v;
            dst_line[dst_offset + 1U] = y0;
            dst_line[dst_offset + 2U] = y1;
        }
    }
}

static const uint8_t *find_start_code(const uint8_t *data, size_t len, size_t start, size_t *code_len)
{
    for (size_t pos = start; pos + 3U < len; pos++) {
        if (data[pos] == 0x00 && data[pos + 1U] == 0x00) {
            if (data[pos + 2U] == 0x01) {
                *code_len = 3;
                return &data[pos];
            }
            if (pos + 4U <= len && data[pos + 2U] == 0x00 && data[pos + 3U] == 0x01) {
                *code_len = 4;
                return &data[pos];
            }
        }
    }
    return NULL;
}

static const char *nal_name(uint8_t nal_type)
{
    switch (nal_type) {
    case 1:
        return "slice";
    case 5:
        return "idr";
    case 6:
        return "sei";
    case 7:
        return "sps";
    case 8:
        return "pps";
    default:
        return "nal";
    }
}

static h264d_packet_type_t packet_type_for_nal(uint8_t nal_type, bool first, bool last)
{
    if (nal_type == 7) {
        return H264D_PACKET_SPS;
    }
    if (nal_type == 8) {
        return H264D_PACKET_PPS;
    }
    if (first && last) {
        return H264D_PACKET_NAL_SINGLE;
    }
    if (first) {
        return H264D_PACKET_NAL_FIRST;
    }
    if (last) {
        return H264D_PACKET_NAL_LAST;
    }
    return H264D_PACKET_NAL_CONT;
}

static uint32_t count_h264d_packets(
    camera_h264_stream_ctx_t *ctx,
    uint8_t nal_type,
    const uint8_t *nal,
    size_t nal_len
)
{
    uint32_t packet_count = 0;
    size_t offset = 0;

    while (offset < nal_len) {
        size_t chunk_len = nal_len - offset;
        if (chunk_len > H264D_PAYLOAD_SIZE) {
            chunk_len = H264D_PAYLOAD_SIZE;
        }

        bool first = (offset == 0);
        bool last = (offset + chunk_len == nal_len);
        h264d_packet_type_t packet_type = packet_type_for_nal(nal_type, first, last);
        uint8_t packet[H264D_PACKET_SIZE];

        int ret = h264d_build_packet(
            packet_type,
            ctx->packet_sequence++,
            nal + offset,
            chunk_len,
            packet
        );
        if (ret == 0) {
            packet_count++;
        }
        offset += chunk_len;
    }

    return packet_count;
}

static uint32_t inspect_encoded_stream(
    camera_h264_stream_ctx_t *ctx,
    const uint8_t *data,
    size_t len,
    bool log_nals,
    bool send_spi
)
{
    uint32_t total_packets = 0;
    size_t code_len = 0;
    const uint8_t *start = find_start_code(data, len, 0, &code_len);

    while (start != NULL) {
        size_t nal_offset = (size_t)(start - data) + code_len;
        if (nal_offset >= len) {
            break;
        }

        uint8_t nal_type = data[nal_offset] & 0x1FU;
        size_t next_code_len = 0;
        const uint8_t *next = find_start_code(data, len, nal_offset + 1U, &next_code_len);

        size_t nal_end = next != NULL ? (size_t)(next - data) : len;
        size_t nal_len = nal_end - nal_offset;
        if (nal_len > ctx->h264_buffer_len) {
            break;
        }
        memcpy(ctx->packet_scratch, data + nal_offset, nal_len);
        size_t safe_len = nal_len;
        uint32_t nal_packets = count_h264d_packets(ctx, nal_type, ctx->packet_scratch, safe_len);
        if (send_spi) {
            esp_err_t send_ret = h264d_spi_transport_send_nal(
                packet_type_for_nal(nal_type, true, true),
                ctx->packet_scratch,
                safe_len
            );
            if (send_ret != ESP_OK && log_nals) {
                ESP_LOGW(TAG, "SPI enqueue failed for nal type=%u: %s", nal_type, esp_err_to_name(send_ret));
            }
        }

        if (log_nals) {
            ESP_LOGI(TAG, "nal type=%s len=%u packets=%" PRIu32,
                     nal_name(nal_type),
                     (unsigned)safe_len,
                     nal_packets);
        }

        total_packets += nal_packets;
        if (next == NULL) {
            break;
        }
        start = next;
        code_len = next_code_len;
    }

    return total_packets;
}

static esp_err_t encode_frame(
    camera_h264_stream_ctx_t *ctx,
    const camera_h264_stream_config_t *config,
    esp_cam_ctlr_trans_t *trans,
    uint32_t frame_index,
    uint32_t *h264_bytes_out,
    uint32_t *packets_out
)
{
    esp_h264_enc_in_frame_t in_frame = {
        .raw_data = {
            .buffer = ctx->encoder_input,
            .len = (uint32_t)ctx->encoder_input_len,
        },
        .pts = (uint32_t)(esp_timer_get_time() / 1000ULL),
    };

    esp_h264_enc_out_frame_t out_frame = {
        .raw_data = {
            .buffer = ctx->h264_buffer,
            .len = (uint32_t)ctx->h264_buffer_len,
        },
    };

    esp_err_t cache_ret = esp_cache_msync(
        trans->buffer,
        trans->received_size > 0 ? trans->received_size : ctx->camera_buffer_len,
        ESP_CACHE_MSYNC_FLAG_DIR_M2C | ESP_CACHE_MSYNC_FLAG_INVALIDATE
    );
    if (cache_ret != ESP_OK) {
        ESP_LOGW(TAG, "camera cache sync failed: %s", esp_err_to_name(cache_ret));
    }

    convert_uyvy_to_ouyy_evyy_scaled(
        trans->buffer,
        ctx->encoder_input,
        config->capture_width,
        config->capture_height,
        config->width,
        config->height
    );
    cache_ret = esp_cache_msync(
        ctx->encoder_input,
        ctx->encoder_input_len,
        ESP_CACHE_MSYNC_FLAG_DIR_C2M
    );
    if (cache_ret != ESP_OK) {
        ESP_LOGW(TAG, "encoder input cache sync failed: %s", esp_err_to_name(cache_ret));
    }

    uint64_t start_us = esp_timer_get_time();
    esp_h264_err_t h264_ret = esp_h264_enc_process(ctx->encoder, &in_frame, &out_frame);
    ESP_RETURN_ON_FALSE(h264_ret == ESP_H264_ERR_OK, ESP_FAIL, TAG, "encode failed: %d", h264_ret);

    uint64_t elapsed_us = esp_timer_get_time() - start_us;
    uint32_t packets = inspect_encoded_stream(ctx, ctx->h264_buffer, out_frame.length, frame_index < 3, true);
    const char *frame_type = out_frame.frame_type == ESP_H264_FRAME_TYPE_IDR ? "IDR" : "P";

    if (frame_index < 3U || (frame_index % 60U) == 0U) {
        ESP_LOGI(TAG, "frame=%" PRIu32 " type=%s raw=%u h264=%" PRIu32 " packets=%" PRIu32 " encode_ms=%" PRIu32,
                 frame_index,
                 frame_type,
                 (unsigned)(trans->received_size > 0 ? trans->received_size : ctx->camera_buffer_len),
                 (uint32_t)out_frame.length,
                 packets,
                 (uint32_t)(elapsed_us / 1000ULL));
    }

    if (h264_bytes_out != NULL) {
        *h264_bytes_out = (uint32_t)out_frame.length;
    }
    if (packets_out != NULL) {
        *packets_out = packets;
    }

    return ESP_OK;
}

static esp_err_t start_stream(camera_h264_stream_ctx_t *ctx)
{
    ESP_RETURN_ON_ERROR(esp_cam_ctlr_enable(ctx->cam_ctlr), TAG, "CSI enable failed");
    ESP_RETURN_ON_ERROR(configure_isp_color_pipeline(ctx->isp), TAG, "ISP color pipeline failed");
    ESP_RETURN_ON_ERROR(esp_isp_enable(ctx->isp), TAG, "ISP enable failed");
    ESP_RETURN_ON_ERROR(esp_cam_ctlr_start(ctx->cam_ctlr), TAG, "CSI start failed");

    int stream_on = 1;
    ESP_RETURN_ON_ERROR(
        esp_cam_sensor_ioctl(ctx->sensor, ESP_CAM_SENSOR_IOC_S_STREAM, &stream_on),
        TAG,
        "sensor stream start failed"
    );
    return ESP_OK;
}

static void stop_stream(camera_h264_stream_ctx_t *ctx)
{
    if (ctx->sensor != NULL) {
        int stream_off = 0;
        esp_cam_sensor_ioctl(ctx->sensor, ESP_CAM_SENSOR_IOC_S_STREAM, &stream_off);
    }
    if (ctx->cam_ctlr != NULL) {
        esp_cam_ctlr_stop(ctx->cam_ctlr);
    }
    if (ctx->isp != NULL) {
        esp_isp_disable(ctx->isp);
    }
    if (ctx->cam_ctlr != NULL) {
        esp_cam_ctlr_disable(ctx->cam_ctlr);
    }
}

static esp_err_t capture_one_frame(camera_h264_stream_ctx_t *ctx, esp_cam_ctlr_trans_t *trans)
{
    if (xQueueReceive(ctx->done_frames, trans, pdMS_TO_TICKS(1000)) != pdTRUE) {
        return ESP_ERR_TIMEOUT;
    }
    return ESP_OK;
}

static void release_camera_frame(camera_h264_stream_ctx_t *ctx, esp_cam_ctlr_trans_t *trans)
{
    if (trans != NULL && trans->buffer != NULL && ctx->free_buffers != NULL) {
        uint8_t *buffer = (uint8_t *)trans->buffer;
        (void)xQueueSend(ctx->free_buffers, &buffer, 0);
    }
}

static void cleanup(camera_h264_stream_ctx_t *ctx, const camera_probe_config_t *camera_config)
{
    stop_stream(ctx);

    if (ctx->encoder != NULL) {
        esp_h264_enc_close(ctx->encoder);
        esp_h264_enc_del(ctx->encoder);
    }
    if (ctx->h264_buffer != NULL) {
        heap_caps_free(ctx->h264_buffer);
    }
    if (ctx->encoder_input != NULL) {
        heap_caps_free(ctx->encoder_input);
    }
    if (ctx->packet_scratch != NULL) {
        heap_caps_free(ctx->packet_scratch);
    }
    for (size_t i = 0; i < CAMERA_BUFFER_COUNT; i++) {
        if (ctx->camera_buffers[i] != NULL) {
            heap_caps_free(ctx->camera_buffers[i]);
        }
    }
    if (ctx->free_buffers != NULL) {
        vQueueDelete(ctx->free_buffers);
    }
    if (ctx->done_frames != NULL) {
        vQueueDelete(ctx->done_frames);
    }
    if (ctx->isp != NULL) {
        esp_isp_del_processor(ctx->isp);
    }
    if (ctx->cam_ctlr != NULL) {
        esp_cam_ctlr_del(ctx->cam_ctlr);
    }
    if (ctx->mipi_ldo != NULL) {
        esp_ldo_release_channel(ctx->mipi_ldo);
    }
    if (ctx->sensor != NULL) {
        esp_cam_sensor_del_dev(ctx->sensor);
    }
    if (ctx->sccb != NULL) {
        esp_sccb_del_i2c_io(ctx->sccb);
    }
    if (ctx->i2c_bus != NULL) {
        i2c_del_master_bus(ctx->i2c_bus);
    }
    if (ctx->xclk != NULL) {
        esp_cam_sensor_xclk_stop(ctx->xclk);
        esp_cam_sensor_xclk_free(ctx->xclk);
    }
    if (camera_config != NULL) {
        gpio_set_level(camera_config->power_enable_pin, 0);
    }
}

esp_err_t camera_h264_stream_run(
    const camera_probe_config_t *camera_config,
    const camera_h264_stream_config_t *h264_config
)
{
    ESP_RETURN_ON_FALSE(camera_config != NULL, ESP_ERR_INVALID_ARG, TAG, "camera config is NULL");
    ESP_RETURN_ON_FALSE(h264_config != NULL, ESP_ERR_INVALID_ARG, TAG, "H.264 config is NULL");

    camera_h264_stream_ctx_t ctx = {0};
    esp_err_t ret = ESP_OK;
    uint64_t stream_start_us = 0;
    uint64_t next_frame_us = 0;
    uint64_t frame_interval_us = h264_config->fps > 0 ? 1000000ULL / h264_config->fps : 0;
    uint32_t total_h264_bytes = 0;
    uint32_t total_packets = 0;
    uint32_t skipped_backlog_frames = 0;

    ESP_LOGI(TAG, "camera -> H.264 SPI stream starting");
    ESP_GOTO_ON_ERROR(init_sensor(camera_config, h264_config, &ctx), cleanup_label, TAG, "sensor init failed");
    ESP_GOTO_ON_ERROR(init_capture(h264_config, &ctx), cleanup_label, TAG, "capture init failed");
    ESP_GOTO_ON_ERROR(init_encoder(h264_config, &ctx), cleanup_label, TAG, "encoder init failed");

    h264d_spi_transport_config_t spi_config = H264D_SPI_TRANSPORT_DEFAULT_CONFIG();
    ESP_GOTO_ON_ERROR(h264d_spi_transport_init(&spi_config), cleanup_label, TAG, "SPI transport init failed");
    ESP_GOTO_ON_ERROR(start_stream(&ctx), cleanup_label, TAG, "stream start failed");

    stream_start_us = esp_timer_get_time();
    next_frame_us = stream_start_us;
    uint32_t frame = 0;
    while (h264_config->frame_count == 0 || frame < h264_config->frame_count) {
        esp_cam_ctlr_trans_t trans = {0};
        ESP_GOTO_ON_ERROR(capture_one_frame(&ctx, &trans), cleanup_label, TAG, "camera frame capture failed");

        uint64_t now_us = esp_timer_get_time();
        if (frame_interval_us > 0 && now_us < next_frame_us) {
            release_camera_frame(&ctx, &trans);
            continue;
        }
        next_frame_us = now_us + frame_interval_us;

        uint32_t queue_depth = h264d_spi_transport_queue_depth();
        if (queue_depth > SPI_BACKLOG_SKIP_THRESHOLD_PACKETS) {
            skipped_backlog_frames++;
            release_camera_frame(&ctx, &trans);
            if ((skipped_backlog_frames % 30U) == 1U) {
                ESP_LOGW(TAG, "skip capture backlog=%" PRIu32 " skipped=%" PRIu32,
                         queue_depth,
                         skipped_backlog_frames);
            }
            continue;
        }

        uint32_t h264_bytes = 0;
        uint32_t packets = 0;
        esp_err_t frame_ret = encode_frame(&ctx, h264_config, &trans, frame, &h264_bytes, &packets);
        release_camera_frame(&ctx, &trans);
        ESP_GOTO_ON_ERROR(frame_ret, cleanup_label, TAG, "frame encode failed");

        total_h264_bytes += h264_bytes;
        total_packets += packets;

        if (frame < 3U || (frame % 60U) == 0U) {
            uint32_t sent_packets = 0;
            uint32_t dropped_packets = 0;
            h264d_spi_transport_get_stats(&sent_packets, &dropped_packets);
            ESP_LOGI(TAG, "spi stats sent=%" PRIu32 " dropped=%" PRIu32 " queue=%" PRIu32 " skipped=%" PRIu32,
                     sent_packets,
                     dropped_packets,
                     h264d_spi_transport_queue_depth(),
                     skipped_backlog_frames);
        }
        frame++;
    }

    uint64_t elapsed_us = esp_timer_get_time() - stream_start_us;
    uint32_t kbps = elapsed_us > 0 ? (uint32_t)((total_h264_bytes * 8ULL * 1000ULL) / elapsed_us) : 0;
    uint32_t fps_x10 = elapsed_us > 0 ? (uint32_t)((h264_config->frame_count * 10000000ULL) / elapsed_us) : 0;
    ESP_LOGI(TAG, "stream frames=%u avg_fps=%u.%u h264_bytes=%" PRIu32 " packets=%" PRIu32 " bitrate=%" PRIu32 " kbps skipped=%" PRIu32,
             h264_config->frame_count,
             fps_x10 / 10U,
             fps_x10 % 10U,
             total_h264_bytes,
             total_packets,
             kbps,
             skipped_backlog_frames);
    ESP_LOGI(TAG, "camera -> H.264 SPI stream stopped");

cleanup_label:
    cleanup(&ctx, camera_config);
    return ret;
}
