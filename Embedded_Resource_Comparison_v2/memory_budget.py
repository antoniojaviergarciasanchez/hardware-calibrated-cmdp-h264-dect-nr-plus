#!/usr/bin/env python3
"""Extract a partial allocation budget from the available drone firmware.

This is a read-only source analysis, not an emulator or an on-device heap trace.
Run with Python 3.9+; no third-party packages are required.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

DEFAULT_SOURCE = Path(__file__).resolve().parent / 'firmware_source'


class Source:
    def __init__(self, root: Path, relative: str):
        self.path = root / relative
        self.relative = relative
        self.text = self.path.read_text(encoding='utf-8')

    def match(self, pattern: str):
        result = re.search(pattern, self.text, re.MULTILINE | re.DOTALL)
        if not result:
            raise ValueError(f'Expected source construct not found: {self.path}: {pattern}')
        return result

    def integer(self, pattern: str) -> int:
        return int(self.match(pattern).group(1))

    def cite(self, pattern: str) -> dict:
        match = self.match(pattern)
        return {
            'file': self.relative,
            'line': self.text.count('\n', 0, match.start()) + 1,
            'excerpt': match.group(0).strip(),
        }

    def manifest(self) -> dict:
        return {'relative_path': self.relative, 'absolute_path': str(self.path),
                'sha256': hashlib.sha256(self.path.read_bytes()).hexdigest()}


def align(value: int, quantum: int) -> int:
    return (value + quantum - 1) // quantum * quantum


def amount(n: int) -> dict:
    return {'bytes': n, 'KiB': n / 1024, 'MiB': n / 1048576}


def analyze_esp(root: Path, variant: str):
    base = variant + '/'
    camera = Source(root, base + 'main/camera_h264_stream.c')
    header = Source(root, base + 'main/camera_h264_stream.h')
    spi = Source(root, base + 'main/h264d_spi_transport.c')
    spi_header = Source(root, base + 'main/h264d_spi_transport.h')
    packet = Source(root, base + 'main/h264d_packet.h')
    cfg = Source(root, base + 'sdkconfig.defaults')
    files = [camera, header, spi, spi_header, packet, cfg]
    values = {name: header.integer(r'\.' + name + r'\s*=\s*(\d+)')
              for name in ['capture_width', 'capture_height', 'width', 'height', 'fps', 'bitrate', 'gop']}
    count = camera.integer(r'^#define CAMERA_BUFFER_COUNT (\d+)')
    cache = camera.integer(r'^#define CACHE_LINE_SIZE (\d+)')
    packet_size = packet.integer(r'^#define H264D_PACKET_SIZE\s+(\d+)')
    queue_length = spi_header.integer(r'\.queue_len\s*=\s*(\d+)')
    camera.match(r'ctx->camera_buffer_len = align_cache\(\(size_t\)width \* height \* 2U\);')
    camera.match(r'ctx->encoder_input_len = align_cache\(\(size_t\)width \* height \* 3U / 2U\);')
    camera.match(r'ctx->h264_buffer_len = ctx->encoder_input_len;')
    for pointer in ['encoder_input', 'h264_buffer', 'packet_scratch']:
        camera.match(r'ctx->' + pointer + r' = heap_caps_aligned_alloc\([^;]+MALLOC_CAP_SPIRAM \| MALLOC_CAP_8BIT\s*\);')
    camera.match(r'ctx->camera_buffers\[i\] = esp_cam_ctlr_alloc_buffer\([^;]+MALLOC_CAP_SPIRAM \| MALLOC_CAP_DMA \| MALLOC_CAP_8BIT\s*\);')
    spi.match(r'xQueueCreateWithCaps\(\s*config->queue_len,\s*sizeof\(h264d_spi_packet_t\),\s*MALLOC_CAP_SPIRAM \| MALLOC_CAP_8BIT\s*\)')
    spi.match(r'typedef struct \{\s*uint8_t bytes\[H264D_PACKET_SIZE\];\s*\} h264d_spi_packet_t;')
    for pointer in ['s_tx_dma', 's_rx_dma']:
        spi.match(pointer + r' = heap_caps_aligned_calloc\(\s*64,\s*H264D_PACKET_SIZE,\s*sizeof\(uint8_t\),\s*MALLOC_CAP_DMA \| MALLOC_CAP_INTERNAL\s*\);')
    capture = align(align(values['capture_width'], 16) * align(values['capture_height'], 16) * 2, cache)
    encoder = align(align(values['width'], 16) * align(values['height'], 16) * 3 // 2, cache)
    queue_bytes = queue_length * packet_size
    psram = count * capture + 3 * encoder + queue_bytes
    main_stack = cfg.integer(r'^CONFIG_ESP_MAIN_TASK_STACK_SIZE=(\d+)')
    spi_stack = spi.integer(r'^#define SPI_TASK_STACK (\d+)')
    dma_mode = spi.match(r'^#define SPI_DMA (\w+)').group(1)
    spi_driver_queue = spi.integer(r'\.queue_size\s*=\s*(\d+)')
    known = {
        'capture_buffers': {'count': count, 'each': amount(capture), 'combined': amount(count * capture),
                            'format': '1280x720 ISP output YUV422/UYVY, 2 bytes/pixel'},
        'encoder_input': amount(encoder),
        'h264_output_reserved': amount(encoder),
        'packet_scratch': amount(encoder),
        'h264d_queue_data': {'elements': queue_length, 'bytes_per_element': packet_size, **amount(queue_bytes)},
        'explicit_psram_buffers_subtotal': amount(psram),
        'internal_spi_tx_rx_buffers': {'count': 2, 'each_bytes': packet_size, **amount(2 * packet_size)},
        'configured_main_and_spi_task_stacks': {'main_bytes': main_stack, 'spi_bytes': spi_stack,
                                               **amount(main_stack + spi_stack)},
        'selected_buffers_and_configured_stacks_subtotal': amount(psram + 2 * packet_size + main_stack + spi_stack),
    }
    citations = [
        header.cite(r'#define CAMERA_H264_STREAM_DEFAULT_CONFIG\(\)[\s\S]+?\n    \}'),
        camera.cite(r'^#define CAMERA_BUFFER_COUNT \d+'),
        camera.cite(r'ctx->camera_buffer_len = [^;]+;'),
        camera.cite(r'for \(size_t i = 0; i < CAMERA_BUFFER_COUNT; i\+\+\) \{[\s\S]+?camera buffer allocation failed"\);'),
        camera.cite(r'ctx->encoder_input_len = [^;]+;\s*ctx->h264_buffer_len = [^;]+;'),
        camera.cite(r'ctx->encoder_input = heap_caps_aligned_alloc\([^;]+;'),
        camera.cite(r'ctx->h264_buffer = heap_caps_aligned_alloc\([^;]+;'),
        camera.cite(r'ctx->packet_scratch = heap_caps_aligned_alloc\([^;]+;'),
        spi.cite(r's_queue = xQueueCreateWithCaps\([^;]+;'),
        spi_header.cite(r'\.queue_len\s*=\s*\d+'),
        spi.cite(r's_tx_dma = heap_caps_aligned_calloc\([^;]+;'),
        spi.cite(r's_rx_dma = heap_caps_aligned_calloc\([^;]+;'),
        spi.cite(r'^#define SPI_TASK_STACK \d+'),
        cfg.cite(r'^CONFIG_ESP_MAIN_TASK_STACK_SIZE=\d+'),
        cfg.cite(r'^CONFIG_ESP32P4_SELECTS_REV_LESS_V3=y'),
        cfg.cite(r'^CONFIG_CAMERA_OV2710_MIPI_DEFAULT_FMT_RAW10_1280X720_25FPS=y'),
    ]
    return {'variant': variant, 'configuration': values, 'spi_dma_mode': dma_mode,
            'spi_driver_transaction_queue_size': spi_driver_queue,
            'known_allocations': known, 'source_citations': citations}, files


def analyze_nordic(root: Path):
    main = Source(root, 'nrf9151_dect_video/src/main.c')
    cfg = Source(root, 'nrf9151_dect_video/prj.conf')
    kconfig = Source(root, 'nrf9151_dect_video/Kconfig')
    tx = Source(root, 'nrf9151_dect_video/prj_tx.conf')
    phymax = main.integer(r'^#define DECT_VIDEO_PHY_MAX_SIZE (\d+)U')
    packet = main.integer(r'^#define H264D_PACKET_SIZE (\d+)U')
    main.match(r'struct dect_bundle \{\s*uint16_t len;\s*uint8_t data\[DECT_VIDEO_PHY_MAX_SIZE\];\s*\};')
    main.match(r'K_MSGQ_DEFINE\(tx_bundle_queue, sizeof\(struct dect_bundle\), CONFIG_H264D_DECT_TX_QUEUE_LEN, 4\);')
    qlen = kconfig.integer(r'config H264D_DECT_TX_QUEUE_LEN\s+int "[^"]+"\s+default (\d+)')
    structure = align(2 + phymax, 2)
    persistent_buffers = structure * qlen + structure + 2 * packet
    main_stack = cfg.integer(r'^CONFIG_MAIN_STACK_SIZE=(\d+)')
    work_stack = cfg.integer(r'^CONFIG_SYSTEM_WORKQUEUE_STACK_SIZE=(\d+)')
    heap = cfg.integer(r'^CONFIG_HEAP_MEM_POOL_SIZE=(\d+)')
    tx_stack = main.integer(r'K_THREAD_DEFINE\(tx_dect_thread_id, (\d+),')
    spi_stack = main.integer(r'K_THREAD_DEFINE\(tx_spi_thread_id, (\d+),')
    stackheap = main_stack + work_stack + heap + tx_stack + spi_stack
    return {
        'role': 'TX',
        'abi_assumption': 'uint16_t is 2 bytes; uint8_t is 1 byte; ordinary 2-byte struct alignment. K_MSGQ buffer alignment applies to the array start, not padding each 702-byte item.',
        'dect_bundle_structure_bytes': structure,
        'tx_queue': {'elements': qlen, 'each_bytes': structure, **amount(qlen * structure)},
        'pending_bundle': amount(structure),
        'spi_rx_tx_buffers': {'count': 2, 'each_bytes': packet, **amount(2 * packet)},
        'selected_persistent_buffers_subtotal': amount(persistent_buffers),
        'configured_stacks_and_heap': {'main_stack_bytes': main_stack, 'workqueue_stack_bytes': work_stack,
            'tx_dect_stack_bytes': tx_stack, 'tx_spi_stack_bytes': spi_stack, 'heap_pool_bytes': heap,
            **amount(stackheap)},
        'selected_buffers_and_configured_stacks_heap_subtotal': amount(persistent_buffers + stackheap),
        'not_double_counted': 'The tx_dect_thread local bundle resides within its configured stack.',
        'rx_only_excluded': ['16384-byte UART output ring', '65536-byte NAL reassembly buffer', 'RX queue and RX task stacks'],
        'source_citations': [
            main.cite(r'struct dect_bundle \{[^}]+\};'),
            main.cite(r'K_MSGQ_DEFINE\(tx_bundle_queue[^;]+;'),
            kconfig.cite(r'config H264D_DECT_TX_QUEUE_LEN\s+int "[^"]+"\s+default \d+'),
            main.cite(r'static uint8_t spi_rx_packet[^;]+;\s*static uint8_t spi_tx_dummy[^;]+;\s*static struct dect_bundle tx_pending_bundle;'),
            main.cite(r'K_THREAD_DEFINE\(tx_dect_thread_id[^;]+;\s*K_THREAD_DEFINE\(tx_spi_thread_id[^;]+;'),
            cfg.cite(r'CONFIG_MAIN_STACK_SIZE=\d+\s*CONFIG_SYSTEM_WORKQUEUE_STACK_SIZE=\d+\s*CONFIG_HEAP_MEM_POOL_SIZE=\d+'),
            tx.cite(r'CONFIG_H264D_DECT_ROLE_TX=y'),
            main.cite(r'nrf_modem_dect_phy_activate\(NRF_MODEM_DECT_PHY_RADIO_MODE_LOW_LATENCY\)'),
        ]
    }, [main, cfg, kconfig, tx]


def generate(root: Path) -> dict:
    standard, sf = analyze_esp(root, 'esp32_p4_h264_spi')
    dma, df = analyze_esp(root, 'DMA_Enabled')
    nordic, nf = analyze_nordic(root)
    # Semantic regression checks establish the expected source-derived arithmetic.
    assert standard['known_allocations']['explicit_psram_buffers_subtotal']['bytes'] == 8273408
    assert standard['known_allocations']['internal_spi_tx_rx_buffers']['bytes'] == 128
    assert standard['known_allocations']['configured_main_and_spi_task_stacks']['bytes'] == 12288
    assert nordic['dect_bundle_structure_bytes'] == 702
    assert nordic['selected_persistent_buffers_subtotal']['bytes'] == 90686
    assert nordic['configured_stacks_and_heap']['bytes'] == 24576
    assert nordic['selected_buffers_and_configured_stacks_heap_subtotal']['bytes'] == 115262
    assert standard['known_allocations'] == dma['known_allocations']
    assert standard['spi_dma_mode'] == 'SPI_DMA_DISABLED'
    assert dma['spi_dma_mode'] == 'SPI_DMA_CH_AUTO'
    assert (standard['spi_driver_transaction_queue_size'], dma['spi_driver_transaction_queue_size']) == (1, 2)
    return {
        'analysis': 'Partial source-derived allocation budget for the available airborne firmware',
        'source_root': str(root),
        'scope': 'Selected explicit buffers and configured task stacks/heap. Not a compiled linker map, measured high-water mark, complete firmware footprint, or planner-memory benchmark.',
        'excluded_overhead': [
            'ESP32-P4 encoder library internal allocations and reference frames',
            'CSI, ISP, SPI driver state and DMA descriptors',
            'RTOS queue control structures, thread objects, task allocation alignment and other tasks',
            'Other static variables, allocation metadata, allocator fragmentation and code/data placed in PSRAM',
            'Nordic modem-library shared memory, secure firmware, interrupt stacks and other SDK reservations',
            'Planning H=1/2/3: no planner implementation is present in these fixed-profile firmware sources',
        ],
        'experimental_provenance_limit': 'This source matches the documented pipeline and defaults, but the exact source-to-binary-to-recording correspondence has not been independently established.',
        'esp32_standard': standard, 'esp32_dma_variant': dma, 'nrf9151_tx': nordic,
        'dma_comparison': {'selected_buffer_and_stack_totals_identical': True,
            'changes': ['SPI DMA disabled -> automatic DMA channel', 'SPI driver transaction queue depth 1 -> 2'],
            'unquantified': 'Driver/descriptor allocations may change; equal explicit buffers do not establish equal total RAM or power.'},
        'source_manifest': [x.manifest() for x in sf + df + nf],
        'semantic_checks': 'Passed: exact buffer sizes, stack/heap configuration, TX-only partition, and standard/DMA difference assertions.',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, default=DEFAULT_SOURCE)
    parser.add_argument('--output', type=Path, default=Path(__file__).with_name('memory_budget_results.json'))
    args = parser.parse_args()
    result = generate(args.source_root)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({'output': str(args.output),
        'ESP_explicit_PSRAM_bytes': result['esp32_standard']['known_allocations']['explicit_psram_buffers_subtotal']['bytes'],
        'ESP_selected_buffers_and_configured_stacks_bytes': result['esp32_standard']['known_allocations']['selected_buffers_and_configured_stacks_subtotal']['bytes'],
        'Nordic_selected_buffers_bytes': result['nrf9151_tx']['selected_persistent_buffers_subtotal']['bytes'],
        'Nordic_selected_buffers_and_configured_stacks_heap_bytes': result['nrf9151_tx']['selected_buffers_and_configured_stacks_heap_subtotal']['bytes'],
        'semantic_checks': 'passed'}, indent=2))


if __name__ == '__main__':
    main()
