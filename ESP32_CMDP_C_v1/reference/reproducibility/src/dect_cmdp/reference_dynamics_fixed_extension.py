"""Pure event-driven transitions for a NEW, explicitly closed reference model.

No stored model trajectory is read here. Unknown encoder and radio response
parameters are design assumptions, not event-level estimates or firmware facts.
Jobs retain their original action, sizes, and references across action changes.
"""

from collections import Counter, deque
from dataclasses import dataclass, replace
from hashlib import blake2b
from math import ceil, isfinite, log2

from .model import Action, data_units_required, h4dx_size_bytes, records_required
from .reference_reward import action_change, reward_components

EPS = 1e-10


@dataclass(frozen=True)
class SceneParameters:
    name: str
    duration_s: float
    available_image_fraction: float
    decoded_image_mean_bytes: float
    reference_psnr_y_db: float


@dataclass(frozen=True)
class ImageJob:
    image_id: int
    reference_id: int | None
    capture_s: float
    encoded_bytes: int
    records: int
    units: int
    aggregation: int
    is_idr: bool
    psnr_y_db: float
    finish_s: float


@dataclass(frozen=True)
class ChainState:
    time_s: float = 0.0
    next_tick: int = 0
    frame_credit: float = 0.0
    availability_credit: float = 0.0
    generated_count: int = 0
    gop_phase: int = 0
    active_gop: int = 3
    previous_generated: int | None = None
    rx_reference: int | None = None
    decoder_reference: int | None = None
    decoder_synchronized: bool = False
    source: tuple[ImageJob, ...] = ()
    radio: tuple[ImageJob, ...] = ()
    uart: tuple[ImageJob, ...] = ()
    last_decoded_capture_s: float | None = None


def identify_aggregate_parameters(hardware_rows: list[dict], paper: dict) -> list[SceneParameters]:
    """Identify only combinations supported by the available aggregate table."""
    nominal_fps = paper['video']['target_fps']
    identified = []
    for row in hardware_rows:
        fps, bitrate = float(row['decoded_fps']), float(row['bitrate_kbps'])
        if not 0 < fps <= nominal_fps or bitrate <= 0:
            raise ValueError('invalid hardware aggregate')
        identified.append(SceneParameters(
            str(row['scenario']), float(row['duration_s']), fps / nominal_fps,
            1000 * bitrate / (8 * fps), float(row['psnr_y_db'])))
    return identified


def baseline_action(paper: dict) -> Action:
    video = paper['video']
    return Action(video['target_bitrate_kbps'], video['target_fps'],
                  video['gop_images'], 10, 'idr_gated')


def _uniform(seed: int, scene: str, image_id: int) -> float:
    data = f'{seed}:{scene}:{image_id}'.encode('ascii')
    return (int.from_bytes(blake2b(data, digest_size=8).digest(), 'big') + 0.5) / 2**64


def _validate(action: Action, scene: SceneParameters, paper: dict, design: dict) -> None:
    for key, value in (
        ('bitrate_kbps', action.bitrate_kbps), ('frame_rate_fps', action.frame_rate_fps),
        ('gop_images', action.gop_images), ('aggregation_records', action.aggregation_records),
        ('recovery_mode', action.recovery_mode),
    ):
        if value not in paper['action_space'][key]:
            raise ValueError('action outside catalog: ' + key)
    if h4dx_size_bytes(action.aggregation_records) > paper['radio']['application_limit_bytes']:
        raise ValueError('application unit exceeds modem limit')
    closure = design['closure_assumptions']
    if not 0 <= closure['h4dx_delivery_ratio'] <= 1:
        raise ValueError('delivery ratio outside [0,1]')
    if closure['offered_h4dx_service_bps'] <= 0 or closure['idr_to_p_size_ratio'] < 1:
        raise ValueError('invalid service or image-size ratio')
    if closure['within_class_size_cv'] != 0:
        raise ValueError('only the explicitly deterministic within-class closure is implemented')
    if not 0 < scene.available_image_fraction <= 1:
        raise ValueError('invalid combined image-availability fraction')


def transition(state: ChainState, action: Action, scene: SceneParameters,
               paper: dict, design: dict, duration_s: float,
               loss_seed: int | None = None, generate: bool = True) -> tuple[ChainState, dict]:
    """Propagate [time,time+duration) with FIFO stages and explicit whole-image losses.

    Stages serialize 64-byte source records, padded H4DX image batches, and raw
    H.264 output bytes. An image is one atomic complete-NAL recovery job. The
    state includes queue contents, coding phase, and reference IDs: nine scalar
    telemetry summaries alone would not preserve this model's Markov property.
    """
    _validate(action, scene, paper, design)
    if duration_s <= 0 or not isfinite(duration_s):
        raise ValueError('positive finite transition duration required')
    start, end = state.time_s, state.time_s + duration_s
    source, radio, uart = deque(state.source), deque(state.radio), deque(state.uart)
    queues = [source, radio, uart]
    capacities = (paper['queues']['h264d_records'], paper['queues']['h4dx_units'], paper['queues']['uart_bytes'])
    occupancy = [sum(getattr(job, attr) for job in queue)
                 for queue, attr in zip(queues, ('records', 'units', 'encoded_bytes'))]
    peak_pressure = max(value / cap for value, cap in zip(occupancy, capacities))
    closure = design['closure_assumptions']
    offset_ms = design['execution']['latency_offset_ms']
    seed = design['execution']['execution_loss_seed'] if loss_seed is None else loss_seed
    nominal_fps = paper['video']['target_fps']
    # Fixed-action evaluation only: support acquisition above the a0 reference rate.
    clock_fps = max(nominal_fps, action.frame_rate_fps)
    tick, frame_credit = state.next_tick, state.frame_credit
    available_credit = state.availability_credit
    count, phase, last_generated = state.generated_count, state.gop_phase, state.previous_generated
    if action.gop_images != state.active_gop:
        phase = 0  # New GOP configuration starts with a new IDR; queued jobs are unchanged.
    rx_reference, decoder_reference = state.rx_reference, state.decoder_reference
    synchronized = state.decoder_synchronized
    last_decoded = state.last_decoded_capture_s
    drops = Counter()
    n_generated = n_decoded = decoded_bytes = invalid_forwarded = forwarded = 0
    latency_sum = quality_sum = 0.0
    latency_max = 0.0
    event_count = 0
    initial_pending = sum(len(queue) for queue in queues)

    def work_s(job, stage):
        if stage == 0:
            return job.records * paper['interfaces']['h264d_record_bytes'] * 8 / paper['interfaces']['spi_clock_hz']
        if stage == 1:
            unit = h4dx_size_bytes(job.aggregation)
            return job.units * max(8 * unit / closure['offered_h4dx_service_bps'],
                                   paper['radio']['request_interval_ms'] / 1000)
        return job.encoded_bytes * paper['interfaces']['uart_bits_per_byte'] / paper['interfaces']['uart_baud']

    def admit(job, stage, at):
        nonlocal peak_pressure
        amount = (job.records, job.units, job.encoded_bytes)[stage]
        if occupancy[stage] + amount > capacities[stage]:
            drops[('source_overflow', 'radio_overflow', 'uart_overflow')[stage]] += 1
            return False
        queue = queues[stage]
        finish = max(at, queue[-1].finish_s if queue else at) + work_s(job, stage)
        queue.append(replace(job, finish_s=finish))
        occupancy[stage] += amount
        peak_pressure = max(peak_pressure, occupancy[stage] / capacities[stage])
        return True

    def expired(job, at):
        return (action.recovery_mode == 'drop_old' and not job.is_idr
                and 1000 * (at - job.capture_s) > closure['freshness_limit_ms'])

    while True:
        capture_time = tick / clock_fps if generate else float('inf')
        candidates = [capture_time, *(queue[0].finish_s if queue else float('inf') for queue in queues)]
        at = min(candidates)
        if at >= end - EPS:
            break
        if at < start - EPS:
            raise ValueError('state contains an event before its current time')
        # Complete downstream stages first at a shared timestamp, freeing queue capacity.
        for stage in (2, 1, 0):
            queue = queues[stage]
            if not queue or abs(queue[0].finish_s - at) > EPS:
                continue
            event_count += 1
            job = queue.popleft()
            occupancy[stage] -= (job.records, job.units, job.encoded_bytes)[stage]
            if expired(job, at):
                drops['stale'] += 1
                if stage == 2:
                    rx_reference = None
                continue
            if stage == 0:
                admit(job, 1, at)
            elif stage == 1:
                probability = closure['h4dx_delivery_ratio'] ** job.units
                if probability < 1 and _uniform(seed, scene.name, job.image_id) >= probability:
                    drops['incomplete'] += 1
                    rx_reference = None
                    continue
                valid_reference = ((job.is_idr and closure['parameter_sets_present'])
                                   or (not job.is_idr and rx_reference is not None
                                       and rx_reference == job.reference_id))
                if action.recovery_mode == 'idr_gated' and not valid_reference:
                    drops['recovery_gate'] += 1
                    continue
                if admit(job, 2, at):
                    rx_reference = job.image_id if valid_reference else None
                else:
                    rx_reference = None
            else:
                forwarded += 1
                valid = ((job.is_idr and closure['parameter_sets_present'])
                         or (not job.is_idr and synchronized and decoder_reference == job.reference_id))
                if not valid:
                    invalid_forwarded += 1
                    synchronized, decoder_reference = False, None
                    continue
                synchronized, decoder_reference = True, job.image_id
                n_decoded += 1
                decoded_bytes += job.encoded_bytes
                latency = 1000 * (at - job.capture_s) + offset_ms
                latency_sum += latency
                latency_max = max(latency_max, latency)
                quality_sum += job.psnr_y_db
                last_decoded = job.capture_s
        if abs(capture_time - at) <= EPS:
            event_count += 1
            tick += 1
            frame_credit += action.frame_rate_fps / clock_fps
            if frame_credit < 1 - EPS:
                continue
            frame_credit -= 1
            available_credit += scene.available_image_fraction
            if available_credit < 1 - EPS:
                continue
            available_credit -= 1
            count += 1
            n_generated += 1
            is_idr = phase == 0
            phase = (phase + 1) % action.gop_images
            ratio = closure['idr_to_p_size_ratio']
            p_reference = scene.decoded_image_mean_bytes / (1 + (ratio - 1) / paper['video']['gop_images'])
            size_scale = (action.bitrate_kbps / paper['video']['target_bitrate_kbps']
                          * (nominal_fps / action.frame_rate_fps) ** closure['frame_rate_size_exponent'])
            size = max(1, round(p_reference * size_scale * (ratio if is_idr else 1)))
            quality = scene.reference_psnr_y_db + closure['quality_gain_db_per_bitrate_doubling'] * log2(size_scale)
            job = ImageJob(count, last_generated, at, size, records_required(size),
                           data_units_required(size, action.aggregation_records),
                           action.aggregation_records, is_idr, quality, at)
            last_generated = count
            admit(job, 0, at)

    if not generate:
        tick = max(tick, ceil(end * clock_fps - EPS))
    oldest_capture = min((job.capture_s for queue in queues for job in queue), default=None)
    ages = [0.0]
    if oldest_capture is not None:
        ages.append(1000 * (end - oldest_capture))
    if last_decoded is not None:
        ages.append(1000 * (end - last_decoded))
    elif n_generated or initial_pending:
        ages.append(1000 * duration_s)
    age_ms = max(ages) + offset_ms
    classified = n_decoded + invalid_forwarded + sum(drops.values())
    latency_mean = latency_sum / n_decoded if n_decoded else age_ms
    outcome = {
        'duration_s': duration_s,
        'generated_images': n_generated,
        'decoded_images': n_decoded,
        'decoded_bytes': decoded_bytes,
        'decoded_fps': n_decoded / duration_s,
        'bitrate_kbps': 8 * decoded_bytes / (1000 * duration_s),
        'psnr_y_db': quality_sum / n_decoded if n_decoded else 0.0,
        'latency_ms': latency_mean,
        'maximum_latency_ms': latency_max,
        'queue_pressure': peak_pressure,
        'end_queue_pressure': max(value / cap for value, cap in zip(occupancy, capacities)),
        'video_age_ms': age_ms,
        'decodable_fraction': n_decoded / classified if classified else 0.0,
        'invalid_forwarded': invalid_forwarded,
        'forwarded_images': forwarded,
        'cpu_cost': 1.0,
        'cpu_cost_kind': 'normalized 432-candidate enumeration budget, not CPU time',
        'internal_events': event_count,
        'drops': dict(drops),
        'pending_images': sum(len(queue) for queue in queues),
        'provenance': 'new_reference_model_output_not_hardware',
    }
    result = ChainState(end, tick, frame_credit, available_credit, count, phase, action.gop_images,
                        last_generated, rx_reference, decoder_reference, synchronized,
                        tuple(source), tuple(radio), tuple(uart), last_decoded)
    return result, outcome


def feasible(outcome: dict, paper: dict) -> bool:
    """Model-only pointwise tests; CPU is an enumeration proxy, not a deadline."""
    return (outcome['decoded_images'] > 0 and outcome['invalid_forwarded'] == 0
            and outcome['decodable_fraction'] >= 1 - 1e-12
            and outcome['latency_ms'] <= paper['constraints']['latency_max_ms']
            and outcome['queue_pressure'] <= paper['queues']['occupancy_threshold']
            and outcome['cpu_cost'] <= paper['constraints']['cpu_cost_max'])


def select_action(state: ChainState, previous: Action, actions: list[Action],
                  scene: SceneParameters, paper: dict, design: dict,
                  duration_s: float) -> tuple[Action, dict, list[dict]]:
    """Enumerate all candidates with explicit reward terms and deterministic ties."""
    if len(actions) > design['execution']['candidate_evaluation_budget']:
        raise ValueError('candidate catalog exceeds the declared enumeration budget')
    selected, best = None, None
    records = []
    for index, action in enumerate(actions):
        _, predicted = transition(state, action, scene, paper, design, duration_s,
                                  design['execution']['planning_loss_seed'])
        delta = action_change(previous, action, paper, design)
        terms = reward_components(predicted, delta, design)
        ok = feasible(predicted, paper)
        key = (terms['total'], -predicted['queue_pressure'], -predicted['video_age_ms'], -delta, -index)
        records.append({'action_id': index, 'feasible': ok, 'reward': terms['total'],
                        'action_change': delta, 'latency_ms': predicted['latency_ms'],
                        'queue_pressure': predicted['queue_pressure'],
                        'decoded_fps': predicted['decoded_fps'], 'psnr_y_db': predicted['psnr_y_db'],
                        **{'reward_' + k: v for k, v in terms.items() if k != 'total'}})
        if ok and (best is None or key > best):
            selected, best = action, key
    if selected is None:
        selected = Action(min(paper['action_space']['bitrate_kbps']),
                          min(paper['action_space']['frame_rate_fps']),
                          min(paper['action_space']['gop_images']),
                          min(paper['action_space']['aggregation_records']), 'idr_gated')
    return selected, {'evaluated': len(records), 'feasible_count': sum(r['feasible'] for r in records),
                      'fallback_used': best is None}, records
