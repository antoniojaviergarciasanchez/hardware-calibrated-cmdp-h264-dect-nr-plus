#include "camera_probe.h"

#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "esp_cam_sensor_xclk.h"
#include "esp_cam_sensor.h"
#include "esp_cam_sensor_types.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_sccb_i2c.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "ov2710.h"

#include <inttypes.h>

static const char *TAG = "camera_probe";

static esp_err_t enable_camera_power(int power_enable_pin)
{
    gpio_config_t io_conf = {
        .pin_bit_mask = 1ULL << power_enable_pin,
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&io_conf), TAG, "camera power GPIO config failed");
    ESP_RETURN_ON_ERROR(gpio_set_level(power_enable_pin, 1), TAG, "camera power enable failed");

    ESP_LOGI(TAG, "camera power enabled on GPIO%d", power_enable_pin);
    vTaskDelay(pdMS_TO_TICKS(20));
    return ESP_OK;
}

static esp_err_t start_camera_xclk(
    int xclk_pin,
    uint32_t xclk_hz,
    esp_cam_sensor_xclk_handle_t *out_handle
)
{
    ESP_RETURN_ON_ERROR(
        esp_cam_sensor_xclk_allocate(ESP_CAM_SENSOR_XCLK_ESP_CLOCK_ROUTER, out_handle),
        TAG,
        "XCLK allocation failed"
    );

    esp_cam_sensor_xclk_config_t xclk_config = {
        .esp_clock_router_cfg = {
            .xclk_pin = xclk_pin,
            .xclk_freq_hz = xclk_hz,
        },
    };

    esp_err_t ret = esp_cam_sensor_xclk_start(*out_handle, &xclk_config);
    if (ret != ESP_OK) {
        esp_cam_sensor_xclk_free(*out_handle);
        *out_handle = NULL;
        ESP_RETURN_ON_ERROR(ret, TAG, "XCLK start failed");
    }

    ESP_LOGI(TAG, "camera XCLK started on GPIO%d at %" PRIu32 " Hz", xclk_pin, xclk_hz);
    vTaskDelay(pdMS_TO_TICKS(10));
    return ESP_OK;
}

static esp_err_t create_i2c_bus(
    const camera_probe_config_t *config,
    i2c_master_bus_handle_t *out_bus
)
{
    i2c_master_bus_config_t bus_config = {
        .clk_source = I2C_CLK_SRC_DEFAULT,
        .i2c_port = I2C_NUM_0,
        .scl_io_num = config->scl_pin,
        .sda_io_num = config->sda_pin,
        .glitch_ignore_cnt = 7,
        .flags.enable_internal_pullup = true,
    };

    ESP_RETURN_ON_ERROR(i2c_new_master_bus(&bus_config, out_bus), TAG, "I2C bus init failed");
    ESP_LOGI(TAG, "camera SCCB/I2C ready SDA=GPIO%d SCL=GPIO%d", config->sda_pin, config->scl_pin);
    return ESP_OK;
}

static esp_err_t create_sccb_io(
    i2c_master_bus_handle_t bus,
    uint8_t address,
    uint32_t i2c_hz,
    esp_sccb_io_handle_t *out_sccb
)
{
    sccb_i2c_config_t sccb_config = {
        .dev_addr_length = I2C_ADDR_BIT_LEN_7,
        .device_address = address,
        .scl_speed_hz = i2c_hz,
    };

    return sccb_new_i2c_io(bus, &sccb_config, out_sccb);
}

static bool probe_address(i2c_master_bus_handle_t bus, uint8_t address)
{
    esp_err_t ret = i2c_master_probe(bus, address, 100);
    ESP_LOGI(TAG, "camera address 0x%02x: %s", address, ret == ESP_OK ? "FOUND" : "no response");
    return ret == ESP_OK;
}

esp_err_t camera_probe_run(const camera_probe_config_t *config)
{
    if (config == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    esp_cam_sensor_xclk_handle_t xclk_handle = NULL;
    i2c_master_bus_handle_t i2c_bus = NULL;
    bool found_sensor = false;

    ESP_LOGI(TAG, "ESP32-P4-EYE camera probe starting");
    ESP_RETURN_ON_ERROR(enable_camera_power(config->power_enable_pin), TAG, "camera power failed");
    ESP_RETURN_ON_ERROR(start_camera_xclk(config->xclk_pin, config->xclk_hz, &xclk_handle), TAG, "camera XCLK failed");
    ESP_RETURN_ON_ERROR(create_i2c_bus(config, &i2c_bus), TAG, "camera I2C failed");

    // Common ESP32-P4-EYE sensor addresses: SC2336/SC202CS at 0x30, OV2710 at 0x36.
    found_sensor |= probe_address(i2c_bus, 0x30);
    found_sensor |= probe_address(i2c_bus, 0x36);

    if (i2c_bus != NULL) {
        i2c_del_master_bus(i2c_bus);
    }
    if (xclk_handle != NULL) {
        esp_cam_sensor_xclk_stop(xclk_handle);
        esp_cam_sensor_xclk_free(xclk_handle);
    }

    if (!found_sensor) {
        ESP_LOGE(TAG, "camera probe failed: no supported sensor address responded");
        return ESP_ERR_NOT_FOUND;
    }

    ESP_LOGI(TAG, "camera probe passed");
    return ESP_OK;
}

esp_err_t camera_probe_detect_sensor(const camera_probe_config_t *config)
{
    if (config == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    esp_cam_sensor_xclk_handle_t xclk_handle = NULL;
    i2c_master_bus_handle_t i2c_bus = NULL;
    esp_sccb_io_handle_t sccb_io = NULL;
    esp_cam_sensor_device_t *sensor = NULL;
    esp_err_t ret = ESP_OK;

    ESP_LOGI(TAG, "OV2710 sensor detect/query starting");
    ESP_GOTO_ON_ERROR(enable_camera_power(config->power_enable_pin), cleanup, TAG, "camera power failed");
    ESP_GOTO_ON_ERROR(start_camera_xclk(config->xclk_pin, config->xclk_hz, &xclk_handle), cleanup, TAG, "camera XCLK failed");
    ESP_GOTO_ON_ERROR(create_i2c_bus(config, &i2c_bus), cleanup, TAG, "camera I2C failed");
    ESP_GOTO_ON_ERROR(create_sccb_io(i2c_bus, OV2710_SCCB_ADDR, config->i2c_hz, &sccb_io), cleanup, TAG, "camera SCCB failed");

    esp_cam_sensor_config_t sensor_config = {
        .sccb_handle = sccb_io,
        .reset_pin = -1,
        .pwdn_pin = -1,
        .xclk_pin = -1,
        .xclk_freq_hz = (int32_t)config->xclk_hz,
        .sensor_port = ESP_CAM_SENSOR_MIPI_CSI,
    };

    sensor = ov2710_detect(&sensor_config);
    ESP_GOTO_ON_FALSE(sensor != NULL, ESP_ERR_NOT_FOUND, cleanup, TAG, "OV2710 detect failed");

    ESP_LOGI(TAG, "sensor detected: %s", esp_cam_sensor_get_name(sensor));

    esp_cam_sensor_format_array_t formats = {0};
    ESP_GOTO_ON_ERROR(esp_cam_sensor_query_format(sensor, &formats), cleanup, TAG, "format query failed");
    ESP_LOGI(TAG, "sensor supports %" PRIu32 " format(s)", formats.count);

    for (uint32_t i = 0; i < formats.count; i++) {
        const esp_cam_sensor_format_t *fmt = &formats.format_array[i];
        ESP_LOGI(TAG, "format[%" PRIu32 "]: %s %ux%u @ %u fps port=%d color=%d",
                 i,
                 fmt->name != NULL ? fmt->name : "?",
                 (unsigned)fmt->width,
                 (unsigned)fmt->height,
                 (unsigned)fmt->fps,
                 (int)fmt->port,
                 (int)fmt->format);
    }

cleanup:
    if (sensor != NULL) {
        esp_cam_sensor_del_dev(sensor);
    }
    if (sccb_io != NULL) {
        esp_sccb_del_i2c_io(sccb_io);
    }
    if (i2c_bus != NULL) {
        i2c_del_master_bus(i2c_bus);
    }
    if (xclk_handle != NULL) {
        esp_cam_sensor_xclk_stop(xclk_handle);
        esp_cam_sensor_xclk_free(xclk_handle);
    }

    return ret;
}
