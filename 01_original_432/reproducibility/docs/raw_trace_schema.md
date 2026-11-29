# Optional event-level trace schema

The published package runs from the aggregate hardware measurements and model-derived epoch traces included under `data/`. If authorized event-level logs are available, the calibration helpers accept the following normalized records.

## Encoded images

Required columns: `scenario`, `timestamp_s`, `image_id`, `image_class`, `encoded_size_bytes`, `decoded`, `psnr_y_db`, and `latency_ms`.

`image_class` is either `IDR` or `P`. `psnr_y_db` and `latency_ms` may be empty when an image was not decoded or no synchronized latency observation exists.

## H4DX events

Required columns: `scenario`, `timestamp_s`, `sequence_number`, `size_bytes`, `outcome`.

`outcome` is one of `validated`, `missing`, or `crc_rejected`. A missing sequence number is represented as one `missing` row so that sequence jumps spanning multiple units contribute the correct count.

## Queue telemetry

Required columns: `scenario`, `timestamp_s`, `h264d_records`, `h4dx_units`, `uart_bytes`.

The capacities used for normalization are in `configs/paper_config.json`.

No synthetic event log is shipped as though it were hardware evidence. The included aggregate mode is therefore the default reproducibility path.

