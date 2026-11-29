#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/hwinfo.h>
#include <zephyr/drivers/spi.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/ring_buffer.h>
#include <zephyr/sys/util.h>

#include <modem/nrf_modem_lib.h>
#include <nrf_modem_dect_phy.h>

#include <errno.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define H264D_PACKET_SIZE 64U
#define H264D_HEADER_SIZE 10U
#define H264D_PAYLOAD_SIZE (H264D_PACKET_SIZE - H264D_HEADER_SIZE)
#define H264D_MAGIC0 0xA5U
#define H264D_MAGIC1 0x5AU
#define H264D_VERSION 0x01U
#define H264D_NAL_BUFFER_SIZE 65536U

#define DECT_VIDEO_MAGIC0 'H'
#define DECT_VIDEO_MAGIC1 '4'
#define DECT_VIDEO_MAGIC2 'D'
#define DECT_VIDEO_MAGIC3 'X'
#define DECT_VIDEO_VERSION 1U
#define DECT_VIDEO_HEADER_SIZE 8U
#define DECT_VIDEO_MAX_PACKETS 10U
#define DECT_VIDEO_MAX_SIZE (DECT_VIDEO_HEADER_SIZE + (DECT_VIDEO_MAX_PACKETS * H264D_PACKET_SIZE))
#define DECT_VIDEO_PHY_MAX_SIZE 700U
#define TX_DECT_THREAD_PRIORITY 3
#define TX_SPI_THREAD_PRIORITY 8

#define SPI_CS_PIN 7U
#define H264D_UART_NODE DT_ALIAS(h264d_uart)

BUILD_ASSERT(CONFIG_H264D_DECT_BUNDLE_PACKETS <= DECT_VIDEO_MAX_PACKETS);
BUILD_ASSERT(DT_NODE_HAS_STATUS(H264D_UART_NODE, okay), "h264d-uart alias must point to an enabled UART");

#if defined(CONFIG_H264D_DECT_ROLE_TX)
#define H264D_DECT_ACTIVE_CARRIER CONFIG_H264D_DECT_VIDEO_TX_CARRIER
#else
#define H264D_DECT_ACTIVE_CARRIER CONFIG_H264D_DECT_VIDEO_RX_CARRIER
#endif

enum h264d_packet_type {
	H264D_PACKET_IDLE = 0x00,
	H264D_PACKET_NAL_SINGLE = 0x01,
	H264D_PACKET_NAL_FIRST = 0x02,
	H264D_PACKET_NAL_CONT = 0x03,
	H264D_PACKET_NAL_LAST = 0x04,
	H264D_PACKET_SPS = 0x10,
	H264D_PACKET_PPS = 0x11,
};

struct h264d_packet_view {
	enum h264d_packet_type type;
	uint16_t sequence;
	const uint8_t *payload;
	size_t payload_len;
};

struct dect_bundle {
	uint16_t len;
	uint8_t data[DECT_VIDEO_PHY_MAX_SIZE];
};

/* Header type 1. Bit order follows Nordic DECT PHY samples. */
struct phy_ctrl_field_common {
	uint32_t packet_length : 4;
	uint32_t packet_length_type : 1;
	uint32_t header_format : 3;
	uint32_t short_network_id : 8;
	uint32_t transmitter_id_hi : 8;
	uint32_t transmitter_id_lo : 8;
	uint32_t df_mcs : 3;
	uint32_t reserved : 1;
	uint32_t transmit_power : 4;
	uint32_t pad : 24;
};

static uint16_t device_id;
static volatile bool modem_exit;
static volatile int last_operation_error;
static uint64_t modem_time;
static uint32_t next_handle = 1;
static const struct device *uart_dev = DEVICE_DT_GET(H264D_UART_NODE);

K_SEM_DEFINE(operation_sem, 0, 1);

#if defined(CONFIG_H264D_DECT_ROLE_TX)
K_MSGQ_DEFINE(tx_bundle_queue, sizeof(struct dect_bundle), CONFIG_H264D_DECT_TX_QUEUE_LEN, 4);
K_SEM_DEFINE(tx_spi_start_sem, 0, 1);
static const struct device *spi_dev = DEVICE_DT_GET(DT_NODELABEL(spi3));
static const struct device *gpio0_dev = DEVICE_DT_GET(DT_NODELABEL(gpio0));
static const struct gpio_dt_spec ready_gpio = GPIO_DT_SPEC_GET(DT_ALIAS(h264d_ready), gpios);
static const struct spi_config spi_cfg = {
	.frequency = CONFIG_H264D_DECT_SPI_FREQUENCY_HZ,
	.operation = SPI_OP_MODE_MASTER | SPI_WORD_SET(8) | SPI_TRANSFER_MSB,
	.slave = 0,
};
static uint8_t spi_rx_packet[H264D_PACKET_SIZE] __aligned(4);
static uint8_t spi_tx_dummy[H264D_PACKET_SIZE] __aligned(4);
static struct dect_bundle tx_pending_bundle;
static uint8_t tx_pending_count;
static uint16_t tx_bundle_sequence;
static int64_t tx_bundle_opened_us;
static uint16_t tx_last_spi_sequence;
static uint32_t tx_spi_reads;
static uint32_t tx_spi_packets;
static uint32_t tx_spi_valid_packets;
static uint32_t tx_spi_transfer_errors;
static uint32_t tx_spi_duplicates;
static uint32_t tx_spi_gaps;
static uint16_t tx_spi_last_gap_delta;
static int tx_spi_last_error;
static uint32_t tx_bundles_queued;
static uint32_t tx_bundles_sent;
static uint32_t tx_queue_drops;
static uint32_t tx_send_errors;
static uint32_t tx_operation_errors;
static uint32_t tx_parse_errors;
static bool tx_have_last_spi_sequence;
#endif

#if defined(CONFIG_H264D_DECT_ROLE_RX)
K_MSGQ_DEFINE(rx_bundle_queue, sizeof(struct dect_bundle), CONFIG_H264D_DECT_RX_QUEUE_LEN, 4);
#define UART_TX_RING_SIZE 16384U
RING_BUF_DECLARE(uart_tx_ring, UART_TX_RING_SIZE);
static uint8_t sps_cache[H264D_PAYLOAD_SIZE];
static uint8_t pps_cache[H264D_PAYLOAD_SIZE];
static uint8_t nal_buffer[H264D_NAL_BUFFER_SIZE];
static uint32_t uart_tx_overflows;
static size_t sps_len;
static size_t pps_len;
static size_t nal_len;
static uint16_t last_h264d_sequence;
static uint8_t nal_current_type;
static uint32_t rx_pdc_packets;
static uint32_t rx_pcc_packets;
static uint32_t rx_pcc_crc_errors;
static uint32_t rx_pdc_crc_errors;
static uint32_t rx_invalid_bundles;
static uint32_t rx_queue_drops;
static uint32_t rx_records;
static uint32_t rx_gaps;
static bool have_last_h264d_sequence;
static bool nal_open;
static bool nal_dropped;
static bool need_idr = true;
#endif

#if defined(CONFIG_H264D_DECT_ROLE_RX)
static void uart_write_bytes(const uint8_t *data, size_t len);
#endif

static void debug_write(const char *text)
{
	if (!IS_ENABLED(CONFIG_H264D_DECT_DEBUG_UART) || !device_is_ready(uart_dev)) {
		return;
	}

#if defined(CONFIG_H264D_DECT_ROLE_RX)
	size_t len = strlen(text);

	if (len > 0U) {
		uart_write_bytes((const uint8_t *)text, len);
	}
#else
	while (*text != '\0') {
		uart_poll_out(uart_dev, *text++);
	}
#endif
}

static void debug_line(const char *fmt, ...)
{
	char buffer[256];
	va_list args;
	int len;

	if (!IS_ENABLED(CONFIG_H264D_DECT_DEBUG_UART)) {
		return;
	}

	va_start(args, fmt);
	len = vsnprintf(buffer, sizeof(buffer), fmt, args);
	va_end(args);

	if (len <= 0) {
		return;
	}

	buffer[MIN((size_t)len, sizeof(buffer) - 2U)] = '\n';
	buffer[MIN((size_t)len + 1U, sizeof(buffer) - 1U)] = '\0';
	debug_write(buffer);
}

static uint16_t crc16_ccitt(const uint8_t *data, size_t len)
{
	uint16_t crc = 0xFFFFU;

	for (size_t i = 0; i < len; i++) {
		crc ^= (uint16_t)data[i] << 8;
		for (uint8_t bit = 0; bit < 8; bit++) {
			if ((crc & 0x8000U) != 0) {
				crc = (uint16_t)((crc << 1) ^ 0x1021U);
			} else {
				crc <<= 1;
			}
		}
	}

	return crc;
}

static bool h264d_packet_type_is_valid(uint8_t type)
{
	return type == H264D_PACKET_IDLE ||
	       type == H264D_PACKET_NAL_SINGLE ||
	       type == H264D_PACKET_NAL_FIRST ||
	       type == H264D_PACKET_NAL_CONT ||
	       type == H264D_PACKET_NAL_LAST ||
	       type == H264D_PACKET_SPS ||
	       type == H264D_PACKET_PPS;
}

static int h264d_parse_packet(const uint8_t packet[H264D_PACKET_SIZE], struct h264d_packet_view *view)
{
	size_t payload_len;
	uint16_t expected_crc;
	uint16_t actual_crc;

	if (packet[0] != H264D_MAGIC0 || packet[1] != H264D_MAGIC1 ||
	    packet[2] != H264D_VERSION || !h264d_packet_type_is_valid(packet[3])) {
		return -EINVAL;
	}

	payload_len = (size_t)packet[6] | ((size_t)packet[7] << 8);
	if (payload_len > H264D_PAYLOAD_SIZE) {
		return -EINVAL;
	}

	expected_crc = (uint16_t)packet[8] | ((uint16_t)packet[9] << 8);
	actual_crc = crc16_ccitt(&packet[H264D_HEADER_SIZE], payload_len);
	if (actual_crc != expected_crc) {
		return -EBADMSG;
	}

	view->type = (enum h264d_packet_type)packet[3];
	view->sequence = (uint16_t)packet[4] | ((uint16_t)packet[5] << 8);
	view->payload = &packet[H264D_HEADER_SIZE];
	view->payload_len = payload_len;
	return 0;
}

#if defined(CONFIG_H264D_DECT_ROLE_RX)
static bool dect_bundle_is_valid(const struct dect_bundle *bundle)
{
	uint8_t count;
	uint16_t expected_len;

	if (bundle->len < DECT_VIDEO_HEADER_SIZE || bundle->len > DECT_VIDEO_PHY_MAX_SIZE) {
		return false;
	}
	if (bundle->data[0] != DECT_VIDEO_MAGIC0 || bundle->data[1] != DECT_VIDEO_MAGIC1 ||
	    bundle->data[2] != DECT_VIDEO_MAGIC2 || bundle->data[3] != DECT_VIDEO_MAGIC3 ||
	    bundle->data[4] != DECT_VIDEO_VERSION) {
		return false;
	}

	count = bundle->data[5];
	if (count == 0U || count > DECT_VIDEO_MAX_PACKETS) {
		return false;
	}

	expected_len = (uint16_t)(DECT_VIDEO_HEADER_SIZE + (count * H264D_PACKET_SIZE));
	return bundle->len >= expected_len;
}
#endif

static void dect_event_set_result(int err)
{
	last_operation_error = err;
	if (err != 0) {
		modem_exit = true;
	}
	k_sem_give(&operation_sem);
}

static void on_init(const struct nrf_modem_dect_phy_init_event *evt)
{
	dect_event_set_result(evt->err);
}

static void on_configure(const struct nrf_modem_dect_phy_configure_event *evt)
{
	dect_event_set_result(evt->err);
}

static void on_activate(const struct nrf_modem_dect_phy_activate_event *evt)
{
	dect_event_set_result(evt->err);
}

static void on_cancel(const struct nrf_modem_dect_phy_cancel_event *evt)
{
	last_operation_error = evt->err;
	k_sem_give(&operation_sem);
}

static void on_op_complete(const struct nrf_modem_dect_phy_op_complete_event *evt)
{
	last_operation_error = evt->err;
#if defined(CONFIG_H264D_DECT_ROLE_TX)
	if (evt->err != 0) {
		tx_operation_errors++;
	}
#endif
	k_sem_give(&operation_sem);
}

#if defined(CONFIG_H264D_DECT_ROLE_RX)
static void on_pcc(const struct nrf_modem_dect_phy_pcc_event *evt)
{
	ARG_UNUSED(evt);
	rx_pcc_packets++;
}

static void on_pcc_crc_err(const struct nrf_modem_dect_phy_pcc_crc_failure_event *evt)
{
	ARG_UNUSED(evt);
	rx_pcc_crc_errors++;
}

static void on_pdc_crc_err(const struct nrf_modem_dect_phy_pdc_crc_failure_event *evt)
{
	ARG_UNUSED(evt);
	rx_pdc_crc_errors++;
}

static void on_pdc(const struct nrf_modem_dect_phy_pdc_event *evt)
{
	struct dect_bundle bundle = {0};

	if (evt->len > sizeof(bundle.data)) {
		return;
	}

	bundle.len = evt->len;
	memcpy(bundle.data, evt->data, evt->len);

	if (!dect_bundle_is_valid(&bundle)) {
		rx_invalid_bundles++;
		return;
	}

	bundle.len = (uint16_t)(DECT_VIDEO_HEADER_SIZE + (bundle.data[5] * H264D_PACKET_SIZE));

	if (k_msgq_put(&rx_bundle_queue, &bundle, K_NO_WAIT) != 0) {
		rx_queue_drops++;
	}
	rx_pdc_packets++;
}
#endif

static void dect_phy_event_handler(const struct nrf_modem_dect_phy_event *evt)
{
	modem_time = evt->time;

	switch (evt->id) {
	case NRF_MODEM_DECT_PHY_EVT_INIT:
		on_init(&evt->init);
		break;
	case NRF_MODEM_DECT_PHY_EVT_CONFIGURE:
		on_configure(&evt->configure);
		break;
	case NRF_MODEM_DECT_PHY_EVT_ACTIVATE:
		on_activate(&evt->activate);
		break;
	case NRF_MODEM_DECT_PHY_EVT_COMPLETED:
		on_op_complete(&evt->op_complete);
		break;
	case NRF_MODEM_DECT_PHY_EVT_CANCELED:
		on_cancel(&evt->cancel);
		break;
#if defined(CONFIG_H264D_DECT_ROLE_RX)
	case NRF_MODEM_DECT_PHY_EVT_PCC:
		on_pcc(&evt->pcc);
		break;
	case NRF_MODEM_DECT_PHY_EVT_PCC_ERROR:
		on_pcc_crc_err(&evt->pcc_crc_err);
		break;
	case NRF_MODEM_DECT_PHY_EVT_PDC:
		on_pdc(&evt->pdc);
		break;
	case NRF_MODEM_DECT_PHY_EVT_PDC_ERROR:
		on_pdc_crc_err(&evt->pdc_crc_err);
		break;
#endif
	default:
		break;
	}
}

static int wait_operation(k_timeout_t timeout)
{
	int ret = k_sem_take(&operation_sem, timeout);

	if (ret != 0) {
		return ret;
	}
	if (modem_exit) {
		return last_operation_error != 0 ? last_operation_error : -EIO;
	}
	return last_operation_error;
}

static int dect_init(void)
{
	int ret;
	static struct nrf_modem_dect_phy_config_params config = {
		.band_group_index = ((H264D_DECT_ACTIVE_CARRIER >= 525 &&
				      H264D_DECT_ACTIVE_CARRIER <= 551) ? 1 : 0),
		.harq_rx_process_count = 4,
		.harq_rx_expiry_time_us = 5000000,
	};

	ret = nrf_modem_lib_init();
	if (ret != 0) {
		return ret;
	}

	ret = nrf_modem_dect_phy_event_handler_set(dect_phy_event_handler);
	if (ret != 0) {
		return ret;
	}

	ret = nrf_modem_dect_phy_init();
	if (ret != 0) {
		return ret;
	}
	ret = wait_operation(K_SECONDS(5));
	if (ret != 0) {
		return ret;
	}

	ret = nrf_modem_dect_phy_configure(&config);
	if (ret != 0) {
		return ret;
	}
	ret = wait_operation(K_SECONDS(5));
	if (ret != 0) {
		return ret;
	}

	ret = nrf_modem_dect_phy_activate(NRF_MODEM_DECT_PHY_RADIO_MODE_LOW_LATENCY);
	if (ret != 0) {
		return ret;
	}
	ret = wait_operation(K_SECONDS(5));
	if (ret != 0) {
		return ret;
	}

	hwinfo_get_device_id((void *)&device_id, sizeof(device_id));
	return 0;
}

#if defined(CONFIG_H264D_DECT_ROLE_TX)
static uint8_t dect_packet_length_for_size(uint16_t payload_len)
{
	static const int16_t tbs_bytes[5][16] = {
		{0, 17, 33, 50, 67, 83, 99, 115, 133, 149, 165, 181, 197, 213, 233, 249},
		{4, 37, 69, 103, 137, 169, 201, 233, 263, 295, 327, 359, 391, 423, 463, 495},
		{7, 57, 107, 157, 205, 253, 295, 343, 399, 447, 495, 540, 596, 644, 692, -1},
		{11, 77, 141, 209, 271, 335, 399, 463, 532, 596, 660, -1, -1, -1, -1, -1},
		{18, 117, 217, 311, 407, 503, 604, 700, -1, -1, -1, -1, -1, -1, -1, -1},
	};
	uint8_t mcs = CONFIG_H264D_DECT_MCS;

	for (uint8_t i = 0; i < 16; i++) {
		if (tbs_bytes[mcs][i] >= payload_len) {
			return i;
		}
	}

	return UINT8_MAX;
}

static int dect_send_bundle(const struct dect_bundle *bundle)
{
	uint8_t packet_length = dect_packet_length_for_size(bundle->len);

	if (packet_length == UINT8_MAX) {
		return -EMSGSIZE;
	}

	struct phy_ctrl_field_common header = {
		.header_format = 0x0,
		.packet_length_type = 0x0,
		.packet_length = packet_length,
		.short_network_id = (CONFIG_H264D_DECT_NETWORK_ID & 0xff),
		.transmitter_id_hi = (device_id >> 8),
		.transmitter_id_lo = (device_id & 0xff),
		.df_mcs = CONFIG_H264D_DECT_MCS,
		.reserved = 0,
		.transmit_power = CONFIG_H264D_DECT_TX_POWER,
	};
	struct nrf_modem_dect_phy_tx_params tx = {
		.start_time = 0,
		.handle = next_handle++,
		.network_id = CONFIG_H264D_DECT_NETWORK_ID,
		.phy_type = 0,
		.lbt_rssi_threshold_max = 0,
		.carrier = CONFIG_H264D_DECT_VIDEO_TX_CARRIER,
		.lbt_period = 0,
		.phy_header = (union nrf_modem_dect_phy_hdr *)&header,
		.data = (uint8_t *)bundle->data,
		.data_size = bundle->len,
	};
	int ret = nrf_modem_dect_phy_tx(&tx);

	if (ret != 0) {
		return ret;
	}

	return 0;
}

static void tx_queue_bundle(const struct dect_bundle *bundle)
{
	if (k_msgq_put(&tx_bundle_queue, bundle, K_NO_WAIT) != 0) {
		tx_queue_drops++;
	}
	tx_bundles_queued++;
}

static void tx_bundle_reset(void)
{
	memset(&tx_pending_bundle, 0, sizeof(tx_pending_bundle));
	tx_pending_bundle.data[0] = DECT_VIDEO_MAGIC0;
	tx_pending_bundle.data[1] = DECT_VIDEO_MAGIC1;
	tx_pending_bundle.data[2] = DECT_VIDEO_MAGIC2;
	tx_pending_bundle.data[3] = DECT_VIDEO_MAGIC3;
	tx_pending_bundle.data[4] = DECT_VIDEO_VERSION;
	tx_pending_bundle.len = DECT_VIDEO_HEADER_SIZE;
	tx_pending_count = 0;
	tx_bundle_opened_us = k_uptime_get() * 1000;
}

static void tx_bundle_flush(void)
{
	if (tx_pending_count == 0U) {
		return;
	}

	tx_pending_bundle.data[5] = tx_pending_count;
	tx_pending_bundle.data[6] = (uint8_t)(tx_bundle_sequence & 0xFFU);
	tx_pending_bundle.data[7] = (uint8_t)((tx_bundle_sequence >> 8) & 0xFFU);
	tx_bundle_sequence++;
	tx_queue_bundle(&tx_pending_bundle);
	tx_bundle_reset();
}

static void tx_bundle_append(const uint8_t packet[H264D_PACKET_SIZE])
{
	if (tx_pending_count == 0U) {
		tx_bundle_reset();
	}

	memcpy(&tx_pending_bundle.data[tx_pending_bundle.len], packet, H264D_PACKET_SIZE);
	tx_pending_bundle.len += H264D_PACKET_SIZE;
	tx_pending_count++;

	if (tx_pending_count >= CONFIG_H264D_DECT_BUNDLE_PACKETS) {
		tx_bundle_flush();
	}
}

static bool tx_bundle_expired(void)
{
	int64_t now_us = k_uptime_get() * 1000;

	return tx_pending_count > 0U &&
	       (now_us - tx_bundle_opened_us) >= CONFIG_H264D_DECT_BUNDLE_FLUSH_US;
}

static bool ready_high_wait_us(uint32_t timeout_us)
{
	int64_t deadline_us = (k_uptime_get() * 1000) + timeout_us;

	while (gpio_pin_get_dt(&ready_gpio) <= 0) {
		if ((k_uptime_get() * 1000) >= deadline_us) {
			return false;
		}
		k_busy_wait(50);
	}

	k_busy_wait(50);
	return true;
}

static int spi_read_packet(void)
{
	struct spi_buf tx_buf = {.buf = spi_tx_dummy, .len = sizeof(spi_tx_dummy)};
	struct spi_buf rx_buf = {.buf = spi_rx_packet, .len = sizeof(spi_rx_packet)};
	struct spi_buf_set tx = {.buffers = &tx_buf, .count = 1};
	struct spi_buf_set rx = {.buffers = &rx_buf, .count = 1};
	int ret;

	memset(spi_tx_dummy, 0, sizeof(spi_tx_dummy));

	gpio_pin_set(gpio0_dev, SPI_CS_PIN, 0);
	k_busy_wait(20);
	ret = spi_transceive(spi_dev, &spi_cfg, &tx, &rx);
	k_busy_wait(20);
	gpio_pin_set(gpio0_dev, SPI_CS_PIN, 1);
	k_busy_wait(20);
	return ret;
}

static int spi_ingest_init(void)
{
	int ret;

	if (!device_is_ready(spi_dev) || !device_is_ready(gpio0_dev) || !gpio_is_ready_dt(&ready_gpio)) {
		return -ENODEV;
	}

	ret = gpio_pin_configure(gpio0_dev, SPI_CS_PIN, GPIO_OUTPUT_HIGH);
	if (ret != 0) {
		return ret;
	}

	return gpio_pin_configure_dt(&ready_gpio, GPIO_INPUT);
}

static void tx_spi_loop(void)
{
	struct h264d_packet_view view;
	int64_t last_debug_ms = k_uptime_get();

	tx_bundle_reset();

	while (1) {
		int spi_ret;

		if (!ready_high_wait_us(500)) {
			if (tx_bundle_expired()) {
				tx_bundle_flush();
			}
			continue;
		}

		spi_ret = spi_read_packet();
		tx_spi_reads++;
		if (spi_ret != 0) {
			tx_spi_transfer_errors++;
			tx_spi_last_error = spi_ret;
		}

		if (h264d_parse_packet(spi_rx_packet, &view) != 0) {
			tx_parse_errors++;
			if (spi_ret != 0) {
				k_sleep(K_USEC(200));
			}
			continue;
		}
		tx_spi_valid_packets++;
		if (view.type == H264D_PACKET_IDLE) {
			continue;
		}

		tx_spi_duplicates += tx_have_last_spi_sequence && view.sequence == tx_last_spi_sequence;
		if (tx_have_last_spi_sequence &&
		    view.sequence != (uint16_t)(tx_last_spi_sequence + 1U)) {
			tx_spi_gaps++;
			tx_spi_last_gap_delta = (uint16_t)(view.sequence - tx_last_spi_sequence);
		}
		tx_last_spi_sequence = view.sequence;
		tx_have_last_spi_sequence = true;

		tx_bundle_append(spi_rx_packet);
		tx_spi_packets++;
		if (tx_bundle_expired()) {
			tx_bundle_flush();
		}
		k_yield();

		if ((k_uptime_get() - last_debug_ms) >= 1000) {
			debug_line("DBG TX read=%u xfer_err=%u last=%d spi=%u valid=%u dup=%u gap=%u delta=%u seq=%u parse_err=%u q=%u sent=%u drop=%u tx_err=%u op_err=%u",
				   tx_spi_reads, tx_spi_transfer_errors, tx_spi_last_error,
				   tx_spi_packets, tx_spi_valid_packets, tx_spi_duplicates,
				   tx_spi_gaps, tx_spi_last_gap_delta, tx_last_spi_sequence,
				   tx_parse_errors, tx_bundles_queued, tx_bundles_sent,
				   tx_queue_drops, tx_send_errors, tx_operation_errors);
			last_debug_ms = k_uptime_get();
		}
	}
}

static void tx_dect_thread(void *p1, void *p2, void *p3)
{
	struct dect_bundle bundle;

	ARG_UNUSED(p1);
	ARG_UNUSED(p2);
	ARG_UNUSED(p3);

	while (1) {
		if (k_msgq_get(&tx_bundle_queue, &bundle, K_FOREVER) != 0) {
			continue;
		}
		if (dect_send_bundle(&bundle) == 0) {
			tx_bundles_sent++;
		} else {
			tx_send_errors++;
		}
		k_sleep(K_USEC(CONFIG_H264D_DECT_TX_INTERVAL_US));
	}
}

static void tx_spi_thread(void *p1, void *p2, void *p3)
{
	ARG_UNUSED(p1);
	ARG_UNUSED(p2);
	ARG_UNUSED(p3);

	(void)k_sem_take(&tx_spi_start_sem, K_FOREVER);
	tx_spi_loop();
}

K_THREAD_DEFINE(tx_dect_thread_id, 4096, tx_dect_thread, NULL, NULL, NULL, TX_DECT_THREAD_PRIORITY, 0, 0);
K_THREAD_DEFINE(tx_spi_thread_id, 4096, tx_spi_thread, NULL, NULL, NULL, TX_SPI_THREAD_PRIORITY, 0, 0);
#endif

#if defined(CONFIG_H264D_DECT_ROLE_RX)
static void uart_tx_irq_handler(const struct device *dev, void *user_data)
{
	ARG_UNUSED(user_data);

	while (uart_irq_update(dev) > 0 && uart_irq_is_pending(dev) > 0) {
		if (uart_irq_tx_ready(dev) <= 0) {
			break;
		}
		uint8_t *chunk = NULL;
		uint32_t claim = ring_buf_get_claim(&uart_tx_ring, &chunk, 64);

		if (claim == 0U) {
			uart_irq_tx_disable(dev);
			break;
		}
		int sent = uart_fifo_fill(dev, chunk, (int)claim);

		if (sent < 0) {
			ring_buf_get_finish(&uart_tx_ring, 0);
			break;
		}
		ring_buf_get_finish(&uart_tx_ring, (uint32_t)sent);
	}
}

static void uart_write_bytes(const uint8_t *data, size_t len)
{
	while (len > 0U) {
		uint32_t written = ring_buf_put(&uart_tx_ring, data, len);

		if (written == 0U) {
			uart_irq_tx_enable(uart_dev);
			uart_tx_overflows++;
			k_sleep(K_MSEC(2));
			continue;
		}
		data += written;
		len -= written;
		uart_irq_tx_enable(uart_dev);
	}
}

static uint8_t nal_type(const uint8_t *nal, size_t len)
{
	return len > 0 ? (nal[0] & 0x1fU) : 0U;
}

static void emit_nal_record(const uint8_t *nal, size_t len)
{
	uint8_t header[8] = {'H', '4', 'D', '1', 0, 0, 0, 0};
	uint8_t trailer = 0x00U;

	if (len == 0U || len > H264D_NAL_BUFFER_SIZE) {
		return;
	}

	header[4] = (uint8_t)(len & 0xFFU);
	header[5] = (uint8_t)((len >> 8) & 0xFFU);
	header[6] = (uint8_t)((len >> 16) & 0xFFU);
	header[7] = (uint8_t)((len >> 24) & 0xFFU);

	uart_write_bytes(header, sizeof(header));
	uart_write_bytes(nal, len);
	uart_write_bytes(&trailer, 1U);
	rx_records++;
}

static void reset_nal(void)
{
	nal_len = 0;
	nal_current_type = 0;
	nal_open = false;
	nal_dropped = false;
}

static void emit_buffered_nal(void)
{
	if (!nal_open || nal_dropped || nal_len == 0U) {
		if (nal_dropped) {
			need_idr = true;
		}
		reset_nal();
		return;
	}

	if (nal_type(nal_buffer, nal_len) == 5U) {
		if (sps_len > 0U) {
			emit_nal_record(sps_cache, sps_len);
		}
		if (pps_len > 0U) {
			emit_nal_record(pps_cache, pps_len);
		}
		need_idr = false;
	}
	emit_nal_record(nal_buffer, nal_len);
	reset_nal();
}

static void start_nal(const uint8_t *payload, size_t payload_len)
{
	reset_nal();
	nal_open = true;
	nal_current_type = nal_type(payload, payload_len);

	if (payload_len > sizeof(nal_buffer)) {
		nal_dropped = true;
		need_idr = true;
		return;
	}

	memcpy(nal_buffer, payload, payload_len);
	nal_len = payload_len;
}

static void append_nal(const uint8_t *payload, size_t payload_len, bool last)
{
	if (!nal_open || nal_dropped) {
		if (last) {
			if (nal_dropped) {
				need_idr = true;
			}
			reset_nal();
		}
		return;
	}

	if (payload_len > sizeof(nal_buffer) - nal_len) {
		nal_dropped = true;
		need_idr = true;
		if (last) {
			reset_nal();
		}
		return;
	}

	memcpy(&nal_buffer[nal_len], payload, payload_len);
	nal_len += payload_len;
	if (last) {
		emit_buffered_nal();
	}
}

static bool packet_can_start_after_gap(enum h264d_packet_type type)
{
	return type == H264D_PACKET_SPS ||
	       type == H264D_PACKET_PPS ||
	       type == H264D_PACKET_NAL_SINGLE ||
	       type == H264D_PACKET_NAL_FIRST;
}

static bool packet_starts_idr(enum h264d_packet_type type, const uint8_t *payload, size_t payload_len)
{
	return (type == H264D_PACKET_NAL_SINGLE || type == H264D_PACKET_NAL_FIRST) &&
	       payload_len > 0U && (payload[0] & 0x1fU) == 5U;
}

static void handle_h264d_packet(const uint8_t packet[H264D_PACKET_SIZE])
{
	struct h264d_packet_view view;
	uint16_t previous_sequence;
	bool sequence_gap;

	if (h264d_parse_packet(packet, &view) != 0) {
		return;
	}

	if (have_last_h264d_sequence && view.sequence == last_h264d_sequence) {
		return;
	}

	previous_sequence = last_h264d_sequence;
	sequence_gap = have_last_h264d_sequence &&
		       view.sequence != (uint16_t)(previous_sequence + 1U);
	last_h264d_sequence = view.sequence;
	have_last_h264d_sequence = true;

	if (sequence_gap) {
		rx_gaps++;
		if (nal_open) {
			need_idr = true;
		}
		reset_nal();
		if (!packet_can_start_after_gap(view.type)) {
			return;
		}
	}

	switch (view.type) {
	case H264D_PACKET_SPS:
		if (view.payload_len <= sizeof(sps_cache)) {
			memcpy(sps_cache, view.payload, view.payload_len);
			sps_len = view.payload_len;
		}
		emit_nal_record(view.payload, view.payload_len);
		break;
	case H264D_PACKET_PPS:
		if (view.payload_len <= sizeof(pps_cache)) {
			memcpy(pps_cache, view.payload, view.payload_len);
			pps_len = view.payload_len;
		}
		emit_nal_record(view.payload, view.payload_len);
		break;
	case H264D_PACKET_NAL_SINGLE:
		if (need_idr && !packet_starts_idr(view.type, view.payload, view.payload_len)) {
			break;
		}
		if (nal_type(view.payload, view.payload_len) == 5U) {
			if (sps_len > 0U) {
				emit_nal_record(sps_cache, sps_len);
			}
			if (pps_len > 0U) {
				emit_nal_record(pps_cache, pps_len);
			}
			need_idr = false;
		}
		emit_nal_record(view.payload, view.payload_len);
		break;
	case H264D_PACKET_NAL_FIRST:
		if (need_idr && !packet_starts_idr(view.type, view.payload, view.payload_len)) {
			break;
		}
		start_nal(view.payload, view.payload_len);
		break;
	case H264D_PACKET_NAL_CONT:
		if ((need_idr && nal_current_type != 5U) || nal_current_type == 0U) {
			break;
		}
		append_nal(view.payload, view.payload_len, false);
		break;
	case H264D_PACKET_NAL_LAST:
		if ((need_idr && nal_current_type != 5U) || nal_current_type == 0U) {
			reset_nal();
			break;
		}
		append_nal(view.payload, view.payload_len, true);
		break;
	default:
		break;
	}
}

static void rx_process_bundle(const struct dect_bundle *bundle)
{
	uint8_t count = bundle->data[5];
	const uint8_t *packet = &bundle->data[DECT_VIDEO_HEADER_SIZE];

	ARG_UNUSED(sps_len);
	ARG_UNUSED(pps_len);

	for (uint8_t i = 0; i < count; i++) {
		handle_h264d_packet(packet);
		packet += H264D_PACKET_SIZE;
	}
}

static void rx_uart_thread(void *p1, void *p2, void *p3)
{
	struct dect_bundle bundle;
	int64_t last_debug_ms = k_uptime_get();

	ARG_UNUSED(p1);
	ARG_UNUSED(p2);
	ARG_UNUSED(p3);

	while (1) {
		if (k_msgq_get(&rx_bundle_queue, &bundle, K_FOREVER) != 0) {
			continue;
		}
		if (!dect_bundle_is_valid(&bundle)) {
			continue;
		}
		rx_process_bundle(&bundle);
		if ((k_uptime_get() - last_debug_ms) >= 1000) {
			debug_line("DBG RX pdc=%u bad=%u drop=%u rec=%u gaps=%u",
				   rx_pdc_packets, rx_invalid_bundles, rx_queue_drops,
				   rx_records, rx_gaps);
			last_debug_ms = k_uptime_get();
		}
	}
}

static int dect_receive_once(uint32_t handle)
{
	struct nrf_modem_dect_phy_rx_params rx = {
		.start_time = 0,
		.handle = handle,
		.network_id = CONFIG_H264D_DECT_NETWORK_ID,
		.mode = NRF_MODEM_DECT_PHY_RX_MODE_CONTINUOUS,
		.rssi_interval = NRF_MODEM_DECT_PHY_RSSI_INTERVAL_OFF,
		.link_id = NRF_MODEM_DECT_PHY_LINK_UNSPECIFIED,
		.rssi_level = -60,
		.carrier = CONFIG_H264D_DECT_VIDEO_RX_CARRIER,
		.duration = CONFIG_H264D_DECT_RX_DURATION_S * MSEC_PER_SEC *
			    NRF_MODEM_DECT_MODEM_TIME_TICK_RATE_KHZ,
		.filter.short_network_id = CONFIG_H264D_DECT_NETWORK_ID & 0xff,
		.filter.is_short_network_id_used = IS_ENABLED(CONFIG_H264D_DECT_RX_FILTER_SHORT_NETWORK_ID),
		.filter.receiver_identity = 0,
	};

	return nrf_modem_dect_phy_rx(&rx);
}

static void rx_debug_thread(void *p1, void *p2, void *p3)
{
	ARG_UNUSED(p1);
	ARG_UNUSED(p2);
	ARG_UNUSED(p3);

	while (1) {
		k_sleep(K_SECONDS(2));
		debug_line("DBG RX pcc=%u pcc_crc=%u pdc=%u pdc_crc=%u bad=%u drop=%u rec=%u gaps=%u",
			   rx_pcc_packets, rx_pcc_crc_errors, rx_pdc_packets,
			   rx_pdc_crc_errors, rx_invalid_bundles, rx_queue_drops,
			   rx_records, rx_gaps);
	}
}

static void rx_receive_loop(void)
{
	while (1) {
		int ret = dect_receive_once(next_handle++);

		debug_line("DBG RX start ret=%d", ret);
		if (ret != 0) {
			k_sleep(K_MSEC(100));
			continue;
		}
		(void)wait_operation(K_FOREVER);
	}
}

K_THREAD_DEFINE(rx_uart_thread_id, 4096, rx_uart_thread, NULL, NULL, NULL, 5, 0, 0);
K_THREAD_DEFINE(rx_debug_thread_id, 2048, rx_debug_thread, NULL, NULL, NULL, 7, 0, 0);
#endif

int main(void)
{
	debug_line("DBG boot role=%s", IS_ENABLED(CONFIG_H264D_DECT_ROLE_TX) ? "TX" : "RX");

	int ret = dect_init();

	debug_line("DBG dect_init ret=%d id=%u", ret, device_id);

	if (ret != 0) {
		return 0;
	}

#if defined(CONFIG_H264D_DECT_ROLE_TX)
	ret = spi_ingest_init();
	if (ret != 0) {
		return 0;
	}
	k_sem_give(&tx_spi_start_sem);
	while (1) {
		k_sleep(K_SECONDS(60));
	}
#elif defined(CONFIG_H264D_DECT_ROLE_RX)
	if (!device_is_ready(uart_dev)) {
		return 0;
	}
	uart_irq_rx_disable(uart_dev);
	uart_irq_tx_disable(uart_dev);
	(void)uart_irq_callback_set(uart_dev, uart_tx_irq_handler);
	rx_receive_loop();
#endif

	return 0;
}
