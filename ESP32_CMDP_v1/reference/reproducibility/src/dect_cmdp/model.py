from dataclasses import dataclass
from math import ceil
from typing import Iterable


@dataclass(frozen=True)
class Action:
    bitrate_kbps: int
    frame_rate_fps: int
    gop_images: int
    aggregation_records: int
    recovery_mode: str


@dataclass(frozen=True)
class QueueState:
    h264d_records: float
    h4dx_units: float
    uart_bytes: float


@dataclass(frozen=True)
class QueueCapacities:
    h264d_records: float
    h4dx_units: float
    uart_bytes: float


def h4dx_size_bytes(aggregation_records: int, header_bytes: int = 8, record_bytes: int = 64) -> int:
    return header_bytes + record_bytes * aggregation_records


def records_required(encoded_size_bytes: int, payload_bytes: int = 54) -> int:
    if encoded_size_bytes < 0:
        raise ValueError("encoded_size_bytes must be nonnegative")
    return ceil(encoded_size_bytes / payload_bytes)


def data_units_required(encoded_size_bytes: int, aggregation_records: int, payload_bytes: int = 54) -> int:
    if aggregation_records <= 0:
        raise ValueError("aggregation_records must be positive")
    return ceil(records_required(encoded_size_bytes, payload_bytes) / aggregation_records)


def uart_serialization_ms(byte_count: int, baud: int = 921_600, bits_per_byte: int = 10) -> float:
    if byte_count < 0 or baud <= 0 or bits_per_byte <= 0:
        raise ValueError("invalid UART arguments")
    return 1000.0 * bits_per_byte * byte_count / baud


def successful_goodput_bps(offered_service_bps: float, delivery_ratio: float) -> float:
    if offered_service_bps < 0 or not 0.0 <= delivery_ratio <= 1.0:
        raise ValueError("service must be nonnegative and delivery_ratio must be in [0, 1]")
    return offered_service_bps * delivery_ratio


def h4dx_service_units(
    offered_service_bps: float,
    epoch_s: float,
    unit_size_bytes: int,
    request_interval_s: float,
) -> int:
    if min(offered_service_bps, epoch_s, unit_size_bytes, request_interval_s) <= 0:
        raise ValueError("service arguments must be positive")
    capacity_bound = int(offered_service_bps * epoch_s // (8 * unit_size_bytes))
    pacing_bound = int(epoch_s // request_interval_s)
    return min(capacity_bound, pacing_bound)


def image_incomplete_probability(delivery_ratio: float, data_units: int) -> float:
    if not 0.0 <= delivery_ratio <= 1.0 or data_units < 0:
        raise ValueError("delivery_ratio must be in [0, 1] and data_units nonnegative")
    return 1.0 - delivery_ratio**data_units


def clipped_queue_next(current: float, arrivals: float, service: float, dropped: float, capacity: float) -> float:
    if capacity <= 0:
        raise ValueError("capacity must be positive")
    return min(capacity, max(0.0, current + arrivals - service - dropped))


def queue_pressure(state: QueueState, capacities: QueueCapacities) -> float:
    ratios = (
        state.h264d_records / capacities.h264d_records,
        state.h4dx_units / capacities.h4dx_units,
        state.uart_bytes / capacities.uart_bytes,
    )
    return max(ratios)


def psnr_y_db(source: Iterable[int], decoded: Iterable[int], max_sample: int = 255) -> float:
    source = list(source)
    decoded = list(decoded)
    if len(source) != len(decoded) or not source:
        raise ValueError("source and decoded samples must have equal nonzero length")
    mse = sum((float(a) - float(b)) ** 2 for a, b in zip(source, decoded)) / len(source)
    if mse == 0:
        return float("inf")
    from math import log10

    return 10.0 * log10(max_sample**2 / mse)

