#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "camera_h264_stream.h"
#include "camera_probe.h"
#include "h264d_packet.h"

static const char *TAG = "h264d_esp32p4";

void app_main(void)
{
    ESP_LOGI(TAG, "ESP32-P4 H264D SPI sender starting");
    ESP_LOGI(TAG, "packet_size=%u header_size=%u payload_size=%u",
             H264D_PACKET_SIZE, H264D_HEADER_SIZE, H264D_PAYLOAD_SIZE);

    int ret = h264d_packet_self_test();
    if (ret != 0) {
        ESP_LOGE(TAG, "H264D self-test failed: %d", ret);
    } else {
        ESP_LOGI(TAG, "H264D self-test passed");
    }

    camera_probe_config_t camera_config = CAMERA_PROBE_DEFAULT_CONFIG();
    esp_err_t camera_ret = camera_probe_run(&camera_config);
    if (camera_ret != ESP_OK) {
        ESP_LOGE(TAG, "camera probe failed: %s", esp_err_to_name(camera_ret));
    } else {
        esp_err_t detect_ret = camera_probe_detect_sensor(&camera_config);
        if (detect_ret != ESP_OK) {
            ESP_LOGE(TAG, "camera detect/query failed: %s", esp_err_to_name(detect_ret));
        } else {
            camera_h264_stream_config_t h264_config = CAMERA_H264_STREAM_DEFAULT_CONFIG();
            esp_err_t h264_ret = camera_h264_stream_run(&camera_config, &h264_config);
            if (h264_ret != ESP_OK) {
                ESP_LOGE(TAG, "camera -> H.264 SPI stream failed: %s", esp_err_to_name(h264_ret));
            } else {
                ESP_LOGI(TAG, "camera -> H.264 SPI stream stopped");
            }
        }
    }

    while (1) {
        vTaskDelay(pdMS_TO_TICKS(5000));
        ESP_LOGI(TAG, "alive");
    }
}
