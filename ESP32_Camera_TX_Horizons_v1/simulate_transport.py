"""Conditional packet-level replay, not hardware emulation or a latency measurement.

Replay archived H1/H2/H3 source workloads through source-informed SPI, H4DX
aggregation and DECT packet scheduling. The model supplies available H.264 jobs;
it supplies neither sensor/encoder timings nor all original hardware traffic.
"""
from pathlib import Path
from collections import deque
import csv
import heapq
import json
import math
import statistics

ROOT = Path(__file__).resolve().parent
TBS_MCS4 = [18, 117, 217, 311, 407, 503, 604, 700]
P_CAMERA = 0.441
P_ESP = 0.4059
P_NRF_WAIT = 0.1369
P_NRF_TX = 0.8695


def percentile(values, p):
    values = sorted(values)
    x = (len(values) - 1) * p
    lo = math.floor(x)
    hi = math.ceil(x)
    return values[lo] + (values[hi] - values[lo]) * (x - lo)


def simulate(case, spi_us=174.0, parameter_records=2):
    """One ideal NAL/image, optional two short SPS/PPS records per IDR.

    Source code transport is fixed A=10. A=8 is the explicitly modeled
    adaptation required by the archived planner actions, not firmware executed
    on a drone. All six replays have constant aggregation within each case.
    """
    jobs = case['jobs']
    aggregations = {j['aggregation'] for j in jobs}
    assert len(aggregations) == 1, 'Need explicit pending-bundle policy on A changes'
    aggregation = aggregations.pop()
    assert aggregation in (8, 10)
    events, esp, radio = [], deque(), deque()
    pending = []
    sequence = 0
    generation = 0
    next_tx = 0.0
    spi_busy = tx_wake = False
    peak_esp = peak_radio = 0
    tx_intervals = []
    frame_map = {}
    total_records = 0
    bundle_rows = []

    def push(t, event, data=None):
        nonlocal sequence
        sequence += 1
        heapq.heappush(events, (t, sequence, event, data))

    for job in jobs:
        push(job['time_s'], 'frame', job)

    def start_spi(t):
        nonlocal spi_busy
        if esp and not spi_busy:
            item = esp.popleft()
            fid = item[0]
            frame_map[fid].setdefault('first_spi_start_s', t)
            spi_busy = True
            push(t + spi_us / 1e6, 'spi_done', item)

    def schedule_tx(t):
        nonlocal tx_wake
        if radio and not tx_wake:
            tx_wake = True
            push(max(t, next_tx), 'tx_start')

    def flush(t):
        nonlocal pending, generation, peak_radio
        if not pending:
            return
        assert len(radio) < 128, 'Radio drop requires explicit recovery modeling'
        radio.append(tuple(pending))
        peak_radio = max(peak_radio, len(radio))
        pending = []
        generation += 1
        schedule_tx(t)

    while events:
        t, _, event, data = heapq.heappop(events)
        if event == 'frame':
            fid = data['image_id']
            n = math.ceil(data['bytes'] / 54)
            n += parameter_records if data['idr'] else 0
            # Fail instead of silently claiming loss-free replay if source
            # discard conditions could become active.
            assert len(esp) <= 384, 'Source skip condition reached'
            assert data['idr'] or math.ceil(data['bytes'] / 54) <= 512
            assert not data['idr'] or not esp, 'IDR would purge queued records'
            assert len(esp) + n <= 2048
            frame_map[fid] = {
                'image_id': fid, 'h264_available_s': t,
                'encoded_bytes': data['bytes'], 'is_idr': data['idr'],
                'record_count': n, 'records_received': 0, 'records_transmitted': 0,
            }
            esp.extend((fid, k) for k in range(n))
            total_records += n
            peak_esp = max(peak_esp, len(esp))
            start_spi(t)
        elif event == 'spi_done':
            spi_busy = False
            fid = data[0]
            frame = frame_map[fid]
            frame['records_received'] += 1
            if frame['records_received'] == frame['record_count']:
                frame['last_spi_finish_s'] = t
            if not pending:
                generation += 1
                push(t + 0.010, 'flush', generation)
            pending.append(data)
            if len(pending) == aggregation:
                flush(t)
            start_spi(t)
        elif event == 'flush':
            if data == generation:
                flush(t)
        elif event == 'tx_start':
            tx_wake = False
            if not radio:
                continue
            bundle = radio.popleft()
            size = 8 + 64 * len(bundle)
            subslots = next(i + 1 for i, capacity in enumerate(TBS_MCS4) if size <= capacity)
            duration = subslots * 0.010 / 48
            if tx_intervals:
                assert t >= tx_intervals[-1][1] - 1e-12
            finish = t + duration
            tx_intervals.append((t, finish))
            bundle_rows.append({'start_s': t, 'finish_s': finish, 'bytes': size,
                                'records': len(bundle), 'subslots': subslots})
            push(finish, 'tx_done', bundle)
            next_tx = t + 0.0021
            schedule_tx(t)
        elif event == 'tx_done':
            for fid, _ in data:
                frame = frame_map[fid]
                frame['records_transmitted'] += 1
                if frame['records_transmitted'] == frame['record_count']:
                    frame['last_tx_finish_s'] = t
        else:
            raise AssertionError(event)

    frames = list(frame_map.values())
    for frame in frames:
        assert frame['records_received'] == frame['record_count']
        assert frame['records_transmitted'] == frame['record_count']
        frame['transport_latency_ms'] = 1000 * (frame['last_tx_finish_s'] - frame['h264_available_s'])
        frame['spi_elapsed_ms'] = 1000 * (frame['last_spi_finish_s'] - frame['h264_available_s'])
        frame['tx_tail_after_spi_ms'] = 1000 * (frame['last_tx_finish_s'] - frame['last_spi_finish_s'])
    T = case['duration_s']
    complete_T = max(T, max(frame['last_tx_finish_s'] for frame in frames))
    tx_in_window = sum(max(0, min(b, T) - max(a, 0)) for a, b in tx_intervals)
    tx_total = sum(b-a for a,b in tx_intervals)
    E_radio = P_NRF_WAIT*T + (P_NRF_TX-P_NRF_WAIT)*tx_in_window
    E = (P_CAMERA + P_ESP)*T + E_radio
    complete_E = (P_CAMERA+P_ESP+P_NRF_WAIT)*complete_T + (P_NRF_TX-P_NRF_WAIT)*tx_total
    latencies = [f['transport_latency_ms'] for f in frames]
    result = {
        'scene': case['scene'], 'horizon': case['horizon'], 'duration_s': T,
        'aggregation_records': aggregation, 'synthetic_images': len(frames),
        'encoded_bytes': sum(f['encoded_bytes'] for f in frames),
        'h264d_records': total_records, 'h4dx_packets': len(tx_intervals),
        'spi_record_service_us_assumption': spi_us,
        'extra_parameter_records_per_idr_assumption': parameter_records,
        'mean_transport_latency_ms': statistics.mean(latencies),
        'median_transport_latency_ms': statistics.median(latencies),
        'p95_transport_latency_ms': percentile(latencies, .95),
        'max_transport_latency_ms': max(latencies),
        'mean_spi_elapsed_ms': statistics.mean(f['spi_elapsed_ms'] for f in frames),
        'mean_tx_tail_after_spi_ms': statistics.mean(f['tx_tail_after_spi_ms'] for f in frames),
        'allocated_tx_duration_s_in_window': tx_in_window,
        'allocated_tx_fraction': tx_in_window/T,
        'nrf_reference_energy_J_in_window': E_radio,
        'camera_reference_energy_J_in_window': P_CAMERA*T,
        'esp_reference_energy_J_in_window': P_ESP*T,
        'component_reference_energy_J_in_window': E,
        'component_reference_average_power_W': E/T,
        'complete_observation_and_drain_s': complete_T,
        'complete_observation_and_drain_reference_energy_J': complete_E,
        'amortized_reference_energy_J_per_synthetic_image': complete_E/len(frames),
        'images_completed_after_window': sum(f['last_tx_finish_s'] > T for f in frames),
        'peak_queued_esp_records': peak_esp, 'peak_queued_nrf_packets': peak_radio,
        'drops': 0,
        'evidence': 'conditional synthetic transport replay; no capture/encoding or physical planner timing; not measured board energy',
    }
    assert math.isclose(result['mean_transport_latency_ms'], result['mean_spi_elapsed_ms'] + result['mean_tx_tail_after_spi_ms'], abs_tol=1e-10)
    assert 0 <= tx_in_window <= T
    assert sum(b['records'] for b in bundle_rows) == total_records
    return result, frames, bundle_rows


def write_csv(path, rows):
    with path.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main():
    data = json.loads((ROOT/'synthetic_inputs.json').read_text())
    output = ROOT/'results'
    output.mkdir(exist_ok=True)
    results, sensitivity = [], []
    for case in data['cases']:
        r, frames, bundles = simulate(case)
        results.append(r)
        stem = f"{case['scene']}_H{case['horizon']}"
        write_csv(output/(stem+'_frames.csv'), frames)
        write_csv(output/(stem+'_packets.csv'), bundles)
        for spi_us, params in [(64.0,2), (174.0,0), (64.0,0)]:
            row, _, _ = simulate(case, spi_us, params)
            sensitivity.append(row)
    (output/'transport_summary.json').write_text(json.dumps(results, indent=2))
    write_csv(output/'transport_summary.csv', results)
    (output/'transport_sensitivity.json').write_text(json.dumps(sensitivity, indent=2))
    (output/'checks.json').write_text(json.dumps({
        'cases': len(results), 'sensitivity_cases': len(sensitivity),
        'all_records_transmitted_exactly_once': True,
        'tx_intervals_nonoverlapping': True,
        'no_source_skip_purge_overflow_or_radio_overflow': True,
        'means_decompose_as_spi_plus_radio_tail': True,
        'all_packets_fit_MCS4_TBS_and_700byte_limit': True,
        'capture_and_encoding_time_measured': False,
        'physical_planner_schedule_integrated': False,
        'full_board_electrical_energy_measured': False,
    }, indent=2))
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
