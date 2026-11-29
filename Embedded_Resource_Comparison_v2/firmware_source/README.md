# H.264 DECT Video Experiment

This folder is isolated from the current working Raspberry Pi camera path. The existing JPEG video sender, receiver, and movement runtime remain unchanged.

Goal:

```text
ESP32-P4-EYE camera -> ESP32-P4 H.264 encoder -> SPI -> nRF9151 -> DECT NR+ -> nRF9151 -> host viewer
```

The ESP32-P4 owns camera capture and H.264 encoding. The nRF9151 owns DECT NR+ transmission. The host viewer reconstructs a valid H.264 byte stream from received DECT packets.

Direct SPI validation path:

```text
ESP32-P4-EYE camera -> H.264 -> 64-byte SPI packets -> nRF9151 -> USB UART -> PC ffplay
```

This proves the camera, hardware H.264 encoder, SPI electrical link, nRF9151 packet parser, and PC receiver path.

Current verified DECT implementation:

```text
ESP32-P4-EYE camera -> H.264 -> SPI -> TX nRF9151 -> DECT NR+ -> RX nRF9151 -> PC UART -> ffplay
```

Carrier assignments:

| Platform | DECT carrier |
|----------|-------------|
| Car video TX/RX | 1670 |
| Drone video TX/RX | 1671 |
| Car control TX/RX | 1668 |

The DECT firmware lives in `nrf9151_dect_video`. The old UART validation firmware remains in `nrf9151_spi_bridge`.

Verified output is 1008x576 H.264 with a 200 kbit/s target through DECT,
received from the Nordic RX UART at 921600 baud and decoded by `ffplay`.

## Quick Start

### Board layout

| Board | Serial | COM (primary) | Role |
|-------|--------|---------------|------|
| nRF9151 DK | 1051219070 | COM21 | TX — receives SPI from ESP32, sends DECT |
| nRF9151 DK | 1051202270 | COM9 | RX — receives DECT, outputs H.264 over UART |
| ESP32-P4 EYE | 30:ED:A0:E2:1D:BB | COM19 | Camera + H.264 encoder + SPI sender |

### Flash (coche, carrier 1670)

```powershell
nrfutil device program --firmware flash/video_tx_nrf9151_car_1670.hex --serial-number 1051219070
nrfutil device program --firmware flash/video_rx_nrf9151_car_1670.hex --serial-number 1051202270
```

### Flash (dron, carrier 1671)

```powershell
nrfutil device program --firmware flash/video_tx_nrf9151_drone_1671.hex --serial-number <SNR_TX>
nrfutil device program --firmware flash/video_rx_nrf9151_drone_1671.hex --serial-number <SNR_RX>
```

### Flash ESP32-P4 EYE

```powershell
python -m esptool --chip esp32p4 --port COM19 --baud 921600 --before default-reset --after hard-reset write-flash --flash-mode dio --flash-size 2MB --flash-freq 80m 0x2000 flash/esp32_p4_eye_h264_spi_bootloader.bin 0x8000 flash/esp32_p4_eye_h264_spi_partition_table.bin 0x10000 flash/esp32_p4_eye_h264_spi_app.bin
```

### View live stream

```powershell
python experimental/h264_dect/tools/h264_usb_receiver.py COM9 --baud 921600 --stdout | ffplay -fflags nobuffer -flags low_delay -framedrop -probesize 32 -analyzeduration 0 -f h264 -
```

## Why New Path

The current working path sends JPEG frames from a USB camera through the Raspberry Pi 5. It works, but JPEG frame size changes heavily with image complexity. Large or complex frames increase packet count and make visible losses more likely.

The new path uses H.264 because it is better suited for continuous video:

- lower average bitrate for similar visual quality
- decoder can recover at keyframes after packet loss
- SPS/PPS and IDR frames provide clear stream recovery points
- ESP32-P4 can handle camera capture and H.264 encoding before data reaches DECT

## Reference Inputs

Local reference folders are intentionally ignored by Git:

```text
esp32-cam/
nrf_previous/
```

Useful findings from those folders:

- ESP32-P4 reference already contains MIPI-CSI camera capture, H.264 encoder code, and SPI slave transport.
- Existing nRF code already has a DECT TX scheduler and `PACKET_SIZE 700`.
- Existing nRF UART RX path is not suitable as the final ESP32 link because UART callbacks can split or merge binary packet data.
- The ESP32-to-nRF link should be SPI, with the nRF as SPI master and ESP32 as SPI slave.

## Active Design

The ESP32-to-nRF SPI link currently uses fixed 64-byte packets. This size matched the stable SPI transfer size observed during bring-up. The DECT side can still aggregate or forward data in larger radio payloads later.

```text
64 byte SPI packet
  10 byte H264D header
  0..54 byte H.264 payload
  0xFF padding bytes
```

See `protocol.md` for exact byte layout.

## Current Encoder Config

| Parameter | Value |
|-----------|-------|
| Capture | 1280×720 (OV2710 CSI) |
| Encode | 1008×576 |
| FPS | 10 |
| Bitrate | 200 kbps |
| GOP | 3 (IDR every 300 ms) |
| QP range | 30–44 |
| SPI packet | 64 bytes (54 payload) |
| DECT carrier | 1670 car / 1671 drone |
| DECT MCS | 4 |
| DECT bundle | 10 SPI packets / 700-byte PDU |
| TX interval | 2100 µs |
| UART baud | 921600 |

## Stream Stability Improvements

### 2026-05-28b — Real-time pass

Root cause of remaining freezes on fast scene changes: the RX UART output used
`uart_poll_out` which blocked the receive thread for the full transmission
time of a NAL. At 921600 baud a 15 KB IDR frame blocks the thread for
~163 ms; during that window DECT bundles pile up in the queue and may overflow.

A separate failure mode: if the bundle carrying SPS/PPS was lost (drop-new
on overflow), the next IDR arrived at the decoder without parameters and the
decoder froze waiting for them.

Fixes applied:

- **Interrupt-driven UART TX** on the RX nRF9151 with a 16 KB ring buffer.
  `uart_irq_callback` drains the ring directly from the ISR via
  `uart_fifo_fill`, so the RX bundle processing thread no longer blocks on
  byte-level UART output. `CONFIG_UART_INTERRUPT_DRIVEN=y` enabled in
  `prj.conf`.
- **SPS/PPS resend before every IDR** at the RX. Cached SPS and PPS NAL units
  are emitted on the UART immediately before each IDR record, so the decoder
  can always start a new GOP even if the original parameter set bundle was
  dropped.
- **GOP 10 → 5** in the ESP32 encoder: IDR every 0.5 s instead of 1 s.
  Halves the worst-case recovery window after any decoder reset.
- **Removed the 64 KB `uart_record` staging buffer** in the RX. The H4D1
  record header, NAL payload and trailer are written directly to the UART
  ring buffer in three calls. Freed RAM is reused for the ring buffer.

### 2026-05-28 — Queue stability pass

Root cause of freeze-then-jump: both queues used drop-oldest policy. A dropped bundle mid-NAL created a sequence gap, which triggered `need_idr = true`, halting all P-frames until the next natural IDR (up to 1 s).

Fixes applied:

- **Drop-new queue policy** on both TX (`tx_bundle_queue`) and RX (`rx_bundle_queue`): in-flight NAL data is never overwritten by newer arrivals.
- **Gap-tolerant IDR recovery**: sequence gap only triggers `need_idr = true` if a NAL was actively being assembled (`nal_open`). Gaps between frames no longer force IDR wait.
- **RX queue depth 16 → 64**: buffers ~134 ms of incoming bundles, absorbing the UART polling latency during large IDR frame emission (~120 ms at 300 kbps).
- **Encoder bitrate 450 → 300 kbps**: reduces IDR frame size ~33%, cutting UART blocking time proportionally.

## Measured performance

Reproducible static, moving-scene, three-minute stability, and end-to-end
latency measurements are documented in the repository root
[`METRICS.md`](../../METRICS.md). The measured monitor-to-decoder latency is
481.417 ms on average across 60 transitions; do not replace it with an
unmeasured sum of nominal stage delays.

## Implementation Phases

1. Validate packet format and host-side reassembly with local tests.
2. Build ESP32-P4 sender firmware that captures H.264 NAL units and exposes fixed packets over SPI. Done.
3. Build nRF9151 bridge firmware that reads SPI packets and forwards raw Annex-B H.264 over USB/UART for PC validation. Done.
4. Replace the nRF9151 UART writer with the DECT NR+ TX enqueue path. Done in `nrf9151_dect_video` TX role.
5. Build nRF9151 receiver firmware that writes received H.264 data to host USB/UART without binary logs. Done in `nrf9151_dect_video` RX role.
6. Build host receiver that reconstructs H.264 and displays it with low-latency decoding. Done with `tools/h264_usb_receiver.py` and `ffplay`.
7. Stream stability pass: drop-new queues, gap-tolerant IDR, larger RX buffer, lower bitrate. Done.

## Safety Rule

Do not merge this path into the active `control/pi5_controller` runtime until the H.264 pipeline is proven end-to-end. Current demo code must remain usable.
