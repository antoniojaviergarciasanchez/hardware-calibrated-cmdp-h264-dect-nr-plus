# DMA-Enabled SPI variant

This is a self-contained ESP-IDF project that mirrors the production
`esp32_p4_h264_spi` firmware with one key change: the SPI slave uses
`SPI_DMA_CH_AUTO` instead of `SPI_DMA_DISABLED`.

## What changed from production

File: `main/h264d_spi_transport.c`

| Parameter | Production | DMA variant |
|-----------|-----------|-------------|
| `SPI_DMA` | `SPI_DMA_DISABLED` | `SPI_DMA_CH_AUTO` |
| `SPI_TRANSFER_TIMEOUT_TICKS` | `portMAX_DELAY` | `pdMS_TO_TICKS(500)` |
| `slave_cfg.queue_size` | `1` | `2` |
| `bus_cfg.flags` | _(none)_ | `SPICOMMON_BUSFLAG_SLAVE` |
| Cache sync | _(none)_ | `esp_cache_msync` C2M before TX, M2C+invalidate after RX |

The DMA buffers (`s_tx_dma`, `s_rx_dma`) are already allocated with
`MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL` and 64-byte alignment in both
variants, so no buffer change is needed.

`slave_cfg.queue_size = 2` allows the SPI DMA controller to have one
descriptor in flight while the task prepares the next, reducing gaps
between transactions.

`SPI_TRANSFER_TIMEOUT_TICKS = 500 ms` replaces `portMAX_DELAY` to avoid
the task hanging permanently if the nRF master stops clocking.

## Build

Open an Espressif IDF shell (or run `export.bat` / `export.ps1`) targeting
the same IDF version used by the production build (`C:/esp/v6.0.1/esp-idf`):

```powershell
$env:IDF_PATH = "C:/esp/v6.0.1/esp-idf"
cd experimental/h264_dect/DMA_Enabled
idf.py set-target esp32p4
idf.py build
```

Or directly with cmake using the Espressif Python environment:

```powershell
$env:IDF_PATH = "C:/esp/v6.0.1/esp-idf"
cd experimental/h264_dect/DMA_Enabled
New-Item -ItemType Directory -Force build | Out-Null
cd build
C:\Espressif\tools\cmake\4.0.3\bin\cmake.exe `
    -G Ninja `
    -DCMAKE_TOOLCHAIN_FILE="C:/esp/v6.0.1/esp-idf/tools/cmake/toolchain-esp32p4.cmake" `
    -DIDF_TARGET=esp32p4 `
    ..
C:\Espressif\tools\cmake\4.0.3\bin\cmake.exe --build .
```

## Flash (COM19 = ESP32-P4 EYE)

```powershell
C:\Espressif\tools\python\v6.0.1\venv\Scripts\python.exe -m esptool `
    --chip esp32p4 --port COM19 --baud 921600 `
    --before default-reset --after hard-reset `
    write-flash --flash-mode dio --flash-size 2MB --flash-freq 80m `
    0x2000  build/bootloader/bootloader.bin `
    0x8000  build/partition_table/partition-table.bin `
    0x10000 build/esp32_p4_h264_spi_dma.bin
```

The nRF9151 TX and RX firmwares are unchanged; use the same
`firmware_hex/2026-05-28b/` hexes.

## View stream (same command as production)

```powershell
python experimental/h264_dect/tools/h264_usb_receiver.py COM9 --baud 921600 --stdout | ffplay -fflags nobuffer -flags low_delay -framedrop -probesize 32 -analyzeduration 0 -f h264 -
```

## What to observe

With DMA enabled, the `encode_ms` log from the ESP32 should stay the same
(encoding is not affected), but the SPI task should show lower CPU load
in a profiler. If DMA is working, `dropped_packets` and `skipped_backlog`
counters should be equal to or lower than the production build under the
same scene conditions.

If DMA is **not** working (transactions never complete, timeout after 500 ms),
you will see repeated `transfer failed` warnings in the ESP32 serial log and
the nRF9151 TX side will log `tx_parse_errors` rising. In that case, try
reducing the SPI clock from 8 MHz to 4 MHz in the nRF9151 TX config:
`CONFIG_H264D_DECT_SPI_FREQUENCY_HZ=4000000`.

## Known DMA bring-up issues

The CTS/RTS hardware handshake on the nRF9151 SPI master interface must not
generate intra-frame CS gaps. The nRF9151 `spi_read_packet` manually drives
CS low before the transaction and releases it 20 µs after. With DMA, the
ESP32 slave DMA descriptor is committed the moment `spi_slave_queue_trans`
returns, so CS must stay low continuously for the full 64-byte transfer.
If CS is released early (e.g., glitch from the nRF firmware), the DMA
descriptor fires with partial data and the CRC check will fail.
