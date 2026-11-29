#include "h264d_spi_transport.h"

#include "driver/gpio.h"
#include "driver/spi_slave.h"
#include "esp_attr.h"
#include "esp_cache.h"
#include "esp_check.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"

#include <inttypes.h>
#include <string.h>

static const char *TAG = "h264d_spi";

#define SPI_HOST SPI2_HOST
#define SPI_MODE 0
#define SPI_DMA SPI_DMA_CH_AUTO
#define SPI_TASK_STACK 4096
#define SPI_TASK_PRIORITY 6
#define SPI_SEND_TIMEOUT_TICKS 0
#define SPI_TRANSFER_TIMEOUT_TICKS (pdMS_TO_TICKS(500))
#define SPI_MAX_RETRIES 8
#define LOW_LATENCY_MAX_BACKLOG_PACKETS 1536U
#define LOW_LATENCY_MAX_P_PACKETS 512U

typedef struct {
    uint8_t bytes[H264D_PACKET_SIZE];
} h264d_spi_packet_t;

static uint8_t *s_tx_dma;
static uint8_t *s_rx_dma;

static QueueHandle_t s_queue;
static TaskHandle_t s_task;
static int s_ready_pin = -1;
static uint32_t s_queue_len;
static volatile bool s_running;
static bool s_wait_for_idr;
static uint16_t s_sequence;
static uint32_t s_sent_packets;
static uint32_t s_dropped_packets;
static uint8_t s_sps[H264D_PAYLOAD_SIZE];
static uint8_t s_pps[H264D_PAYLOAD_SIZE];
static size_t s_sps_len;
static size_t s_pps_len;

static void set_ready(bool ready)
{
    if (s_ready_pin >= 0) {
        gpio_set_level(s_ready_pin, ready ? 1 : 0);
    }
}

static void spi_task(void *arg)
{
    h264d_spi_packet_t packet = {0};

    while (s_running) {
        if (xQueueReceive(s_queue, &packet, portMAX_DELAY) != pdTRUE) {
            continue;
        }

        uint16_t sequence = (uint16_t)packet.bytes[4] | ((uint16_t)packet.bytes[5] << 8);
        bool sent = false;

        for (int retry = 0; s_running && !sent && retry < SPI_MAX_RETRIES; retry++) {
            memcpy(s_tx_dma, packet.bytes, H264D_PACKET_SIZE);
            memset(s_rx_dma, 0, H264D_PACKET_SIZE);

            /* With DMA the CPU cache must be written back before the DMA
             * descriptor is submitted, and invalidated after the transfer. */
            esp_cache_msync(s_tx_dma, H264D_PACKET_SIZE,
                            ESP_CACHE_MSYNC_FLAG_DIR_C2M);

            spi_slave_transaction_t trans = {
                .length = H264D_PACKET_SIZE * 8,
                .tx_buffer = s_tx_dma,
                .rx_buffer = s_rx_dma,
            };

            set_ready(true);
            esp_err_t ret = spi_slave_queue_trans(SPI_HOST, &trans, SPI_TRANSFER_TIMEOUT_TICKS);
            if (ret != ESP_OK) {
                set_ready(false);
                s_dropped_packets++;
                if (retry == 0) {
                    ESP_LOGW(TAG, "queue failed: %s", esp_err_to_name(ret));
                }
                continue;
            }

            spi_slave_transaction_t *done = NULL;
            ret = spi_slave_get_trans_result(SPI_HOST, &done, SPI_TRANSFER_TIMEOUT_TICKS);
            set_ready(false);
            if (ret != ESP_OK) {
                s_dropped_packets++;
                if (retry == 0) {
                    ESP_LOGW(TAG, "transfer failed: %s", esp_err_to_name(ret));
                }
                continue;
            }

            /* Invalidate cache so the CPU sees what the DMA actually received,
             * useful if the nRF ever echoes anything back on MISO. */
            esp_cache_msync(s_rx_dma, H264D_PACKET_SIZE,
                            ESP_CACHE_MSYNC_FLAG_DIR_M2C |
                            ESP_CACHE_MSYNC_FLAG_INVALIDATE);

            sent = true;
            s_sent_packets++;
        }

        if (!sent) {
            ESP_LOGW(TAG, "drop packet seq=%u no spi transfer", sequence);
        }
    }

    set_ready(false);
    vTaskDelete(NULL);
}

esp_err_t h264d_spi_transport_init(const h264d_spi_transport_config_t *config)
{
    ESP_RETURN_ON_FALSE(config != NULL, ESP_ERR_INVALID_ARG, TAG, "config is NULL");
    ESP_RETURN_ON_FALSE(!s_running, ESP_ERR_INVALID_STATE, TAG, "already running");

    s_ready_pin = config->ready_pin;

    s_tx_dma = heap_caps_aligned_calloc(
        64,
        H264D_PACKET_SIZE,
        sizeof(uint8_t),
        MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL
    );
    s_rx_dma = heap_caps_aligned_calloc(
        64,
        H264D_PACKET_SIZE,
        sizeof(uint8_t),
        MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL
    );
    ESP_RETURN_ON_FALSE(s_tx_dma != NULL && s_rx_dma != NULL, ESP_ERR_NO_MEM, TAG, "DMA buffers failed");

    gpio_config_t ready_cfg = {
        .pin_bit_mask = 1ULL << config->ready_pin,
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&ready_cfg), TAG, "ready GPIO failed");
    set_ready(false);

    gpio_set_pull_mode(config->mosi_pin, GPIO_PULLUP_ONLY);
    gpio_set_pull_mode(config->sclk_pin, GPIO_PULLUP_ONLY);
    gpio_set_pull_mode(config->cs_pin, GPIO_PULLUP_ONLY);

    spi_bus_config_t bus_cfg = {
        .mosi_io_num = config->mosi_pin,
        .miso_io_num = config->miso_pin,
        .sclk_io_num = config->sclk_pin,
        .quadwp_io_num = -1,
        .quadhd_io_num = -1,
        .max_transfer_sz = H264D_PACKET_SIZE,
        .flags = SPICOMMON_BUSFLAG_SLAVE,
    };

    spi_slave_interface_config_t slave_cfg = {
        .mode = SPI_MODE,
        .spics_io_num = config->cs_pin,
        .queue_size = 2,
    };

    esp_err_t ret = spi_slave_initialize(SPI_HOST, &bus_cfg, &slave_cfg, SPI_DMA);
    ESP_RETURN_ON_ERROR(ret, TAG, "SPI slave init failed");

    s_queue = xQueueCreateWithCaps(
        config->queue_len,
        sizeof(h264d_spi_packet_t),
        MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT
    );
    if (s_queue == NULL) {
        spi_slave_free(SPI_HOST);
        return ESP_ERR_NO_MEM;
    }

    s_sequence = 0;
    s_queue_len = config->queue_len;
    s_wait_for_idr = false;
    s_sps_len = 0;
    s_pps_len = 0;
    s_sent_packets = 0;
    s_dropped_packets = 0;
    s_running = true;

    BaseType_t task_ret = xTaskCreate(
        spi_task,
        "h264d_spi",
        SPI_TASK_STACK,
        NULL,
        SPI_TASK_PRIORITY,
        &s_task
    );
    if (task_ret != pdPASS) {
        s_running = false;
        vQueueDelete(s_queue);
        s_queue = NULL;
        spi_slave_free(SPI_HOST);
        return ESP_ERR_NO_MEM;
    }

    ESP_LOGI(
        TAG,
        "ready: packet=%u queue=%" PRIu32 " SCLK=%d MOSI=%d MISO=%d CS=%d READY=%d",
        H264D_PACKET_SIZE,
        config->queue_len,
        config->sclk_pin,
        config->mosi_pin,
        config->miso_pin,
        config->cs_pin,
        config->ready_pin
    );
    return ESP_OK;
}

static esp_err_t enqueue_packet(
    h264d_packet_type_t type,
    const uint8_t *payload,
    size_t payload_len
)
{
    h264d_spi_packet_t packet = {0};
    int ret = h264d_build_packet(type, s_sequence++, payload, payload_len, packet.bytes);
    if (ret != 0) {
        s_dropped_packets++;
        return ESP_ERR_INVALID_ARG;
    }

    /*
     * H.264 cannot tolerate random missing chunks, but blocking camera capture
     * also overflows CSI. If SPI is saturated, drop new packets and wait for the
     * next IDR/SPS/PPS set instead of crashing the camera pipeline.
     */
    if (xQueueSend(s_queue, &packet, SPI_SEND_TIMEOUT_TICKS) != pdTRUE) {
        s_dropped_packets++;
        return ESP_ERR_TIMEOUT;
    }
    return ESP_OK;
}

static size_t packets_needed_for_nal(size_t nal_len)
{
    if (nal_len == 0) {
        return 0;
    }
    return (nal_len + H264D_PAYLOAD_SIZE - 1U) / H264D_PAYLOAD_SIZE;
}

static uint8_t nal_type(const uint8_t *nal)
{
    return nal[0] & 0x1FU;
}

static void drop_queued_packets(void)
{
    s_dropped_packets += (uint32_t)uxQueueMessagesWaiting(s_queue);
    xQueueReset(s_queue);
}

static void cache_parameter_set(uint8_t type, const uint8_t *nal, size_t nal_len)
{
    if (type == 7U && nal_len <= sizeof(s_sps)) {
        memcpy(s_sps, nal, nal_len);
        s_sps_len = nal_len;
    } else if (type == 8U && nal_len <= sizeof(s_pps)) {
        memcpy(s_pps, nal, nal_len);
        s_pps_len = nal_len;
    }
}

static esp_err_t enqueue_parameter_sets(void)
{
    if (s_sps_len > 0) {
        esp_err_t ret = enqueue_packet(H264D_PACKET_SPS, s_sps, s_sps_len);
        if (ret != ESP_OK) {
            return ret;
        }
    }
    if (s_pps_len > 0) {
        esp_err_t ret = enqueue_packet(H264D_PACKET_PPS, s_pps, s_pps_len);
        if (ret != ESP_OK) {
            return ret;
        }
    }
    return ESP_OK;
}

esp_err_t h264d_spi_transport_send_nal(
    h264d_packet_type_t single_packet_type,
    const uint8_t *nal,
    size_t nal_len
)
{
    ESP_RETURN_ON_FALSE(s_running, ESP_ERR_INVALID_STATE, TAG, "not running");
    ESP_RETURN_ON_FALSE(nal != NULL && nal_len > 0, ESP_ERR_INVALID_ARG, TAG, "empty NAL");

    size_t packets_needed = packets_needed_for_nal(nal_len);
    uint8_t type = nal_type(nal);
    cache_parameter_set(type, nal, nal_len);

    if (s_wait_for_idr && type != 5U && type != 7U && type != 8U) {
        s_dropped_packets += packets_needed;
        return ESP_ERR_TIMEOUT;
    }
    if (type == 1U && packets_needed > LOW_LATENCY_MAX_P_PACKETS) {
        s_dropped_packets += packets_needed;
        return ESP_ERR_TIMEOUT;
    }

    UBaseType_t queued = uxQueueMessagesWaiting(s_queue);
    if (type == 5U && queued > 0) {
        drop_queued_packets();
        s_wait_for_idr = false;
    } else if (type == 1U && queued > LOW_LATENCY_MAX_BACKLOG_PACKETS) {
        s_dropped_packets += packets_needed;
        s_wait_for_idr = true;
        return ESP_ERR_TIMEOUT;
    }

    size_t parameter_packets = type == 5U ? (size_t)(s_sps_len > 0) + (size_t)(s_pps_len > 0) : 0;
    size_t total_packets_needed = packets_needed + parameter_packets;
    if (total_packets_needed > s_queue_len || uxQueueSpacesAvailable(s_queue) < total_packets_needed) {
        s_dropped_packets += packets_needed;
        if (type == 1U || type == 5U) {
            s_wait_for_idr = true;
        }
        return ESP_ERR_TIMEOUT;
    }

    if (type == 5U) {
        esp_err_t ret = enqueue_parameter_sets();
        if (ret != ESP_OK) {
            return ret;
        }
    }

    if (nal_len <= H264D_PAYLOAD_SIZE) {
        return enqueue_packet(single_packet_type, nal, nal_len);
    }

    size_t offset = 0;
    while (offset < nal_len) {
        size_t remaining = nal_len - offset;
        size_t chunk = remaining > H264D_PAYLOAD_SIZE ? H264D_PAYLOAD_SIZE : remaining;
        h264d_packet_type_t type = H264D_PACKET_NAL_CONT;

        if (offset == 0) {
            type = H264D_PACKET_NAL_FIRST;
        } else if (offset + chunk >= nal_len) {
            type = H264D_PACKET_NAL_LAST;
        }

        esp_err_t ret = enqueue_packet(type, &nal[offset], chunk);
        if (ret != ESP_OK) {
            return ret;
        }
        offset += chunk;
    }

    return ESP_OK;
}

bool h264d_spi_transport_is_ready(void)
{
    return s_running;
}

void h264d_spi_transport_get_stats(uint32_t *sent_packets, uint32_t *dropped_packets)
{
    if (sent_packets != NULL) {
        *sent_packets = s_sent_packets;
    }
    if (dropped_packets != NULL) {
        *dropped_packets = s_dropped_packets;
    }
}

uint32_t h264d_spi_transport_queue_depth(void)
{
    if (s_queue == NULL) {
        return 0;
    }
    return (uint32_t)uxQueueMessagesWaiting(s_queue);
}
