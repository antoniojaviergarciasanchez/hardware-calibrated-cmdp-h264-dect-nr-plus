# ESP32-P4 H.264 SPI Sender

Experimental ESP32-P4-EYE firmware for the future H.264 video path:

```text
MIPI-CSI camera -> ESP32-P4 H.264 encoder -> H264D packets -> SPI slave -> nRF9151
```

The current milestone validates the camera sensor, MIPI-CSI capture path, ESP32-P4 hardware H.264 encoder, 64-byte H264D SPI packets, and live SPI transfer to the nRF9151.

## Build

Use the ESP-IDF terminal:

```powershell
cd C:\Users\josed\Desktop\DECTmo\experimental\h264_dect\esp32_p4_h264_spi
idf.py set-target esp32p4
idf.py build
idf.py -p COM19 flash monitor
```

Expected monitor output:

```text
ESP32-P4 H264D SPI sender starting
H264D self-test passed
ESP32-P4-EYE camera probe starting
camera address 0x30: FOUND
sensor detected: OV2710
sensor supports 2 format(s)
camera -> H.264 SPI stream starting
capture ready: 1280x720 YUV422/UYVY buffer=1843200
encoder ready: 1008x576 fps=10 bitrate=200000 gop=3 qp=30..44
ready: packet=64 queue=2048 SCLK=6 MOSI=8 MISO=10 CS=7 READY=34
frame=0 type=IDR raw=1843200 h264=... packets=... encode_ms=...
frame=1 type=P raw=1843200 h264=... packets=... encode_ms=...
spi stats sent=... dropped=0
```

## Milestones

1. H264D packet self-test on ESP32-P4.
2. Camera electrical probe: power, XCLK, SCCB/I2C sensor response.
3. Sensor driver detection and format query.
4. Camera frame capture.
5. H.264 NAL extraction and packet counting.
6. SPI slave transport with READY GPIO. Done.
7. nRF9151 SPI master reads fixed 64-byte H264D packets. Done.
8. nRF9151 forwards raw Annex-B H.264 over USB/UART for PC validation. Done.
9. DECT TX/RX end-to-end video.

## Current Packet Contract

Each SPI packet is exactly 64 bytes:

```text
byte 0-1: 0xA5 0x5A magic
byte 2:   version = 1
byte 3:   packet type
byte 4-5: sequence, little-endian
byte 6-7: payload length, little-endian
byte 8-9: payload CRC16, little-endian
byte 10..: payload, padded with 0xFF
```

See `../protocol.md` for complete protocol.

## ESP32-P4-EYE Camera Pins

Current camera probe uses the ESP32-P4-EYE camera wiring from the board guide:

```text
GPIO11: camera XCLK
GPIO12: camera power enable
GPIO13: camera I2C/SCCB SCL
GPIO14: camera I2C/SCCB SDA
```

The current stream captures 1280x720 frames continuously, scales to 1008x576, encodes selected frames to H.264 at 10 FPS and 200 kbps target bitrate, fragments SPS/PPS/IDR/P NAL units into 64-byte H264D SPI packets, and feeds them to the nRF9151 when READY flow control allows.
