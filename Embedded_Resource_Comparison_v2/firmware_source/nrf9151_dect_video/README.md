# nRF9151 DECT H.264 Video

Production DECT firmware for the ESP32-P4-EYE H.264 path.

```text
TX role: ESP32-P4-EYE -> 64-byte SPI H264D packets -> nRF9151 -> DECT NR+
RX role: DECT NR+ -> nRF9151 -> H4D1 UART records -> Raspberry Pi 5 / ffplay
```

The old validation app remains available:

```text
experimental/h264_dect/nrf9151_spi_bridge
```

Use that one when you want SPI-to-UART without DECT.

Source defaults and distributed profiles:

```text
Source default:    1669
Car video TX/RX:  1670
Drone video TX/RX:1671
Movement TX/RX:   1668
Network ID:       91
UART baud:        921600
```

Use matching TX/RX firmware from `flash/`. Never mix car, drone, and movement
carriers.

## Build

The source defaults to carrier `1669`. The deployed car and drone profiles use
the prebuilt carrier-specific images in `flash/`. Rebuilding either deployed
profile requires setting both `CONFIG_H264D_DECT_VIDEO_TX_CARRIER` and
`CONFIG_H264D_DECT_VIDEO_RX_CARRIER` to `1670` or `1671`.

Open an nRF Connect terminal, then:

```powershell
cd C:\Users\josed\Desktop\DECTmo\experimental\h264_dect\nrf9151_dect_video

west build -b nrf9151dk/nrf9151/ns -d build_tx -p always --extra-conf prj_tx.conf .
west build -b nrf9151dk/nrf9151/ns -d build_rx -p always --extra-conf prj_rx.conf .
```

For an nRF9161 DK receiver, use:

```powershell
west build -b nrf9161dk/nrf9161/ns -d build_rx_9161 -p always --extra-conf prj_rx.conf .
```

Flash TX firmware to the nRF wired to the ESP32-P4-EYE:

```powershell
west flash -d build_tx
```

Flash RX firmware to the nRF wired to the Raspberry Pi 5:

```powershell
west flash -d build_rx
```

If two DKs are connected, use the nRF Connect extension Flash button per connected device, or pass the correct runner serial number.

If plain PowerShell cannot find `west`, use the nRF Connect terminal or the VS Code nRF Connect Build/Flash buttons.

For temporary UART counters, add `--extra-conf prj_debug.conf` when building. Do not use the debug config for final demos unless you need diagnostics.

Verified recovery images are versioned in:

```text
flash/video_tx_nrf9151_car_1670.hex
flash/video_rx_nrf9151_car_1670.hex
flash/video_tx_nrf9151_drone_1671.hex
flash/video_rx_nrf9151_drone_1671.hex
```

See `flash/README.md` for reflashing commands.

## Wiring

ESP32-P4-EYE to TX nRF:

```text
ESP32 GPIO6  SCLK  -> nRF P0.16
ESP32 GPIO8  MOSI  -> nRF P0.17
ESP32 GPIO10 MISO  -> nRF P0.19
ESP32 GPIO7  CS    -> nRF P0.07
ESP32 GPIO34 READY -> nRF P0.06
GND                -> GND
```

RX nRF to Raspberry Pi 5:

```text
USB-C/J-Link -> Pi 5 USB
```

## Pi 5 Viewer

Install once:

```bash
sudo apt update
sudo apt install -y ffmpeg python3-serial
```

Find RX nRF port:

```bash
python3 -m serial.tools.list_ports -v
```

Show on Pi monitor:

```bash
cd ~/Desktop/DECTmo
python3 experimental/h264_dect/tools/h264_usb_receiver.py /dev/ttyACM1 --baud 921600 --stdout \
  | ffplay -fflags nobuffer -flags low_delay -framedrop -probesize 32 -analyzeduration 0 -f h264 -
```

Show on laptop while RX nRF is connected to headless Pi:

```bash
ssh qartia@PI_IP "cd ~/Desktop/DECTmo && python3 experimental/h264_dect/tools/h264_usb_receiver.py /dev/ttyACM1 --baud 921600 --stdout" \
  | ffplay -fflags nobuffer -flags low_delay -framedrop -probesize 32 -analyzeduration 0 -f h264 -
```

Change `/dev/ttyACM1` to the J-Link CDC data port found by list-ports.

## Radio Strategy

TX groups up to ten 64-byte H264D SPI packets in one DECT PDU:

```text
8-byte DECT video header + N * 64-byte H264D packets, N <= 10
```

The bundle flush timeout is 10 ms by default. This keeps latency low while avoiding half-empty DECT transmissions that waste the 700-byte physical payload. The TX queue holds short bursts so one large IDR frame does not get broken by queue overflow.

The TX firmware runs DECT transmission at a higher scheduler priority than SPI polling. This is required: SPI can continuously produce packets, and if it starves the DECT worker the receiver only sees SPS/PPS records and never receives complete IDR/P frames.

The DECT PHY reports the full physical transport block length on RX. RX therefore accepts the padded 700-byte PDU, validates the H264D bundle header and packet count, then ignores padding outside the valid bundle length.

RX validates each H264D packet again, reassembles complete H.264 NAL units, drops incomplete NALs after gaps, and waits for the next IDR before showing dependent P-slices. This keeps visual corruption off the decoded video.

The current ESP32-P4-EYE quality profile is 1008x576, 10 FPS, 200 kbit/s
target bitrate, GOP 3, and QP 30..44. End-to-end validation produced a
decodable H.264 stream containing IDR and P frames. Quantitative results are in
`METRICS.md`.
