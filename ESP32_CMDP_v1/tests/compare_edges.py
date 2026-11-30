"""Reproduce deterministic transition edge and allocator-failure checks.

Run from any directory with Python 3. No third-party Python modules are needed.
This compiles a separate host test library; it does not execute the full horizon
comparison, access a device, or establish ESP timing, power, or deployment claims.
"""
from copy import deepcopy
import ctypes as C
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "reference"))
import run_integration as ri

I, D, L, S, B, U = C.c_int, C.c_double, C.c_int64, C.c_size_t, C.c_bool, C.c_uint


def fields(names, kind):
    return [(name, kind) for name in names.split()]


class Action(C.Structure):
    _fields_ = fields("bitrate_kbps frame_rate_fps gop_images aggregation_records recovery_mode", I)


class Job(C.Structure):
    _fields_ = (fields("image_id reference_id", L) + fields("capture_s", D)
                + fields("encoded_bytes records units aggregation", I)
                + fields("is_idr", B) + fields("psnr_y_db finish_s", D))


class Queue(C.Structure):
    _fields_ = [("jobs", C.POINTER(Job)), ("count", S), ("capacity", S)]


class State(C.Structure):
    _fields_ = (fields("time_s", D) + fields("next_tick", L)
                + fields("frame_credit availability_credit", D)
                + fields("generated_count", L) + fields("gop_phase active_gop", I)
                + fields("previous_generated rx_reference decoder_reference", L)
                + fields("decoder_synchronized", B) + [("queues", Queue * 3)]
                + fields("has_last_decoded", B) + fields("last_decoded_capture_s", D))


class Scene(C.Structure):
    _fields_ = [("name", C.c_char_p)] + fields(
        "duration_s available_image_fraction decoded_image_mean_bytes reference_psnr_y_db", D)


class Config(C.Structure):
    _fields_ = (fields("nominal_fps reference_bitrate_kbps reference_gop record_bytes "
                      "payload_bytes h4dx_header_bytes application_limit_bytes", I)
                + fields("spi_clock_hz uart_baud", D) + fields("uart_bits_per_byte", I)
                + [("capacities", I * 3)]
                + fields("occupancy_threshold latency_max_ms cpu_cost_max service_bps "
                         "request_interval_ms delivery_ratio idr_p_ratio size_exponent "
                         "quality_gain_db freshness_limit_ms latency_offset_ms", D)
                + fields("parameter_sets_present rebase_capture_clock", B)
                + fields("gamma", D) + [("change_weights", D * 5), ("change_ranges", D * 4)]
                + fields("quality_weight latency_weight age_weight undecodable_weight "
                         "change_weight quality_norm latency_norm age_norm", D))


class Outcome(C.Structure):
    _fields_ = (fields("duration_s", D) + fields("generated_images decoded_images", I)
                + fields("decoded_bytes", L)
                + fields("decoded_fps bitrate_kbps psnr_y_db latency_ms maximum_latency_ms "
                         "queue_pressure end_queue_pressure video_age_ms decodable_fraction", D)
                + fields("invalid_forwarded forwarded_images", I) + fields("cpu_cost", D)
                + fields("internal_events", I) + [("drops", I * 6)] + fields("pending_images", I))


MODES = {"retain": 0, "drop_old": 1, "idr_gated": 2}
DROPS = ["source_overflow", "radio_overflow", "uart_overflow", "stale", "incomplete", "recovery_gate"]


def c_action(action):
    return Action(action.bitrate_kbps, action.frame_rate_fps, action.gop_images,
                  action.aggregation_records, MODES[action.recovery_mode])


def build_library():
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    path = build / ("libcmdp_edges.dylib" if sys.platform == "darwin" else "libcmdp_edges.so")
    sources = sorted((ROOT / "src").glob("*.c")) + [ROOT / "tests/abi.c"]
    command = [os.environ.get("CC", "cc"), "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
               "-fno-fast-math", "-ffp-contract=off", "-fPIC", "-shared", "-I" + str(ROOT / "include"),
               *map(str, sources), "-lm", "-o", str(path)]
    subprocess.run(command, check=True)
    lib = C.CDLL(str(path))
    for name, typ in [("state", State), ("outcome", Outcome), ("config", Config), ("job", Job)]:
        size = getattr(lib, "test_size_" + name)
        size.restype = S
        assert size() == C.sizeof(typ), ("ABI size", name, size(), C.sizeof(typ))
    P = C.POINTER
    lib.cmdp_state_init.argtypes = [P(State)]
    lib.cmdp_state_init.restype = None
    lib.cmdp_state_free.argtypes = [P(State), C.c_void_p]
    lib.cmdp_state_free.restype = None
    lib.cmdp_load_calibration.argtypes = [U, U, P(Config), P(Scene)]
    lib.cmdp_load_calibration.restype = I
    lib.cmdp_transition.argtypes = [P(State), P(Action), P(Scene), P(Config), D, B,
                                     P(State), P(Outcome), C.c_void_p]
    lib.cmdp_transition.restype = I
    return lib, command, sources


class Comparisons:
    def __init__(self):
        self.count = 0
        self.maximum_error = 0.0

    def equal(self, actual, expected, label):
        self.count += 1
        if isinstance(actual, float) or isinstance(expected, float):
            self.maximum_error = max(self.maximum_error, abs(actual - expected))
            assert math.isclose(actual, expected, rel_tol=2e-11, abs_tol=2e-8), (
                label, actual, expected)
        else:
            assert actual == expected, (label, actual, expected)

    def state(self, actual, expected):
        for name in ["time_s", "next_tick", "frame_credit", "availability_credit", "generated_count",
                     "gop_phase", "active_gop", "decoder_synchronized"]:
            self.equal(getattr(actual, name), getattr(expected, name), "state." + name)
        for name in ["previous_generated", "rx_reference", "decoder_reference"]:
            value = getattr(expected, name)
            self.equal(getattr(actual, name), -1 if value is None else value, "state." + name)
        self.equal(actual.has_last_decoded, expected.last_decoded_capture_s is not None, "last_decoded")
        if actual.has_last_decoded:
            self.equal(actual.last_decoded_capture_s, expected.last_decoded_capture_s, "last_capture")
        for i, name in enumerate(["source", "radio", "uart"]):
            jobs = getattr(expected, name)
            self.equal(actual.queues[i].count, len(jobs), name + ".count")
            for j, job in enumerate(jobs):
                for field, _ in Job._fields_:
                    value = getattr(job, field)
                    self.equal(getattr(actual.queues[i].jobs[j], field),
                               -1 if value is None else value, name + "." + field)

    def outcome(self, actual, expected):
        for name, _ in Outcome._fields_:
            if name == "drops":
                for i, drop in enumerate(DROPS):
                    self.equal(actual.drops[i], expected["drops"].get(drop, 0), "drop." + drop)
            else:
                self.equal(getattr(actual, name), expected[name], "outcome." + name)


def drop_and_recovery_checks(lib):
    comparisons = Comparisons()
    scenarios = []
    for variant in ("source_overflow", "radio_overflow", "uart_overflow", "stale", "missing_parameter_sets"):
        for mode in MODES:
            cfg, cs = Config(), Scene()
            assert lib.cmdp_load_calibration(0, 1, C.byref(cfg), C.byref(cs)) == 0
            scenes, design = ri.params("a0_control")
            scene = scenes[1]
            original_paper = ri.PAPER
            ri.PAPER = deepcopy(original_paper)
            cstate = State()
            lib.cmdp_state_init(C.byref(cstate))
            pstate = ri.model.ChainState()
            totals = {name: 0 for name in DROPS}
            forwarded_invalid = 0
            try:
                if variant.endswith("_overflow"):
                    stage = {"source_overflow": 0, "radio_overflow": 1, "uart_overflow": 2}[variant]
                    cap = [10, 1, 10][stage]
                    cfg.capacities[stage] = cap
                    ri.PAPER["queues"][["h264d_records", "h4dx_units", "uart_bytes"][stage]] = cap
                elif variant == "stale":
                    cfg.freshness_limit_ms = 0
                    design["closure_assumptions"]["freshness_limit_ms"] = 0
                else:
                    cfg.parameter_sets_present = False
                    design["closure_assumptions"]["parameter_sets_present"] = False
                pa = ri.replace(ri.A0, recovery_mode=mode)
                ca = c_action(pa)
                for _ in range(2):
                    nxt, out = State(), Outcome()
                    lib.cmdp_state_init(C.byref(nxt))
                    try:
                        rc = lib.cmdp_transition(C.byref(cstate), C.byref(ca), C.byref(cs), C.byref(cfg),
                                                 15.0, True, C.byref(nxt), C.byref(out), None)
                        assert rc == 0, (variant, mode, rc)
                        pn, po = ri.transition(pstate, pa, scene, design, 15.0)
                        comparisons.state(nxt, pn)
                        comparisons.outcome(out, po)
                        for i, drop in enumerate(DROPS):
                            totals[drop] += out.drops[i]
                        forwarded_invalid += out.invalid_forwarded
                    except BaseException:
                        lib.cmdp_state_free(C.byref(nxt), None)
                        raise
                    lib.cmdp_state_free(C.byref(cstate), None)
                    cstate, pstate = nxt, pn
                if variant.endswith("_overflow"):
                    assert totals[variant] > 0, ("branch not exercised", variant, mode)
                elif variant == "stale" and mode == "drop_old":
                    assert totals["stale"] > 0, ("stale branch not exercised", mode)
                elif variant == "missing_parameter_sets":
                    assert totals["recovery_gate"] > 0 if mode == "idr_gated" else forwarded_invalid > 0
                scenarios.append({"variant": variant, "recovery_mode": mode, "transitions": 2,
                                  "drops": totals, "invalid_forwarded": forwarded_invalid})
            finally:
                lib.cmdp_state_free(C.byref(cstate), None)
                ri.PAPER = original_paper
    return {"transitions": 30, "scalar_comparisons": comparisons.count,
            "maximum_absolute_float_difference": comparisons.maximum_error, "scenarios": scenarios}


def error_preservation_checks(lib):
    cfg, cs = Config(), Scene()
    assert lib.cmdp_load_calibration(0, 0, C.byref(cfg), C.byref(cs)) == 0
    src, dst, out = State(), State(), Outcome()
    lib.cmdp_state_init(C.byref(src))
    lib.cmdp_state_init(C.byref(dst))
    out.duration_s = 123.0
    ca = c_action(ri.A0)
    cases = []
    for which in ("unsupported_delivery_ratio", "nonfinite_duration", "action_outside_catalog"):
        cfg.delivery_ratio = 0.9 if which == "unsupported_delivery_ratio" else 1.0
        ca.frame_rate_fps = 9 if which == "action_outside_catalog" else 10
        dt = float("nan") if which == "nonfinite_duration" else 5.0
        before = (bytes(src), bytes(dst), bytes(out))
        rc = lib.cmdp_transition(C.byref(src), C.byref(ca), C.byref(cs), C.byref(cfg), dt,
                                 True, C.byref(dst), C.byref(out), None)
        assert rc == (-3 if which == "unsupported_delivery_ratio" else -1), (which, rc)
        assert before == (bytes(src), bytes(dst), bytes(out)), which
        cases.append({"case": which, "status": rc, "input_and_outputs_unchanged": True})
    return cases


def allocation_failure_checks(lib):
    libc = C.CDLL(None)
    libc.malloc.argtypes, libc.malloc.restype = [S], C.c_void_p
    libc.free.argtypes, libc.free.restype = [C.c_void_p], None
    alloc_callback = C.CFUNCTYPE(C.c_void_p, S, C.c_void_p)
    free_callback = C.CFUNCTYPE(None, C.c_void_p, C.c_void_p)

    class Allocator(C.Structure):
        _fields_ = [("alloc", alloc_callback), ("free", free_callback), ("user", C.c_void_p)]

    cases = []
    for failure_index in range(1, 16):
        tracking = {"calls": 0, "fail_at": 0, "live": {}, "invalid_frees": []}

        def allocate(size, _user):
            tracking["calls"] += 1
            if tracking["calls"] == tracking["fail_at"]:
                return None
            ptr = libc.malloc(size)
            if ptr:
                tracking["live"][ptr] = size
            return ptr

        def release(ptr, _user):
            if ptr:
                if ptr not in tracking["live"]:
                    tracking["invalid_frees"].append(ptr)
                    return  # Record a double/foreign free without crashing Python.
                del tracking["live"][ptr]
                libc.free(ptr)

        allocator = Allocator(alloc_callback(allocate), free_callback(release), None)
        cfg, cs = Config(), Scene()
        assert lib.cmdp_load_calibration(0, 1, C.byref(cfg), C.byref(cs)) == 0
        ca = c_action(ri.A0)
        empty, src, dst, out = State(), State(), State(), Outcome()
        for state in (empty, src, dst):
            lib.cmdp_state_init(C.byref(state))
        try:
            for target in (src, dst):
                assert lib.cmdp_transition(C.byref(empty), C.byref(ca), C.byref(cs), C.byref(cfg),
                                            15.0, True, C.byref(target), C.byref(out), C.byref(allocator)) == 0
            before = (bytes(src), bytes(dst), bytes(out))
            live_before = dict(tracking["live"])
            tracking["fail_at"] = tracking["calls"] + failure_index
            rc = lib.cmdp_transition(C.byref(src), C.byref(ca), C.byref(cs), C.byref(cfg),
                                     15.0, True, C.byref(dst), C.byref(out), C.byref(allocator))
            assert bytes(src) == before[0], ("input changed", failure_index)
            if rc == -2:
                assert bytes(dst) == before[1] and bytes(out) == before[2], failure_index
                assert tracking["live"] == live_before, ("failure leaked allocations", failure_index)
            else:
                assert rc == 0, (failure_index, rc)
        finally:
            for state in (empty, src, dst):
                lib.cmdp_state_free(C.byref(state), C.byref(allocator))
        assert not tracking["live"], ("live allocations after release", failure_index, tracking)
        assert not tracking["invalid_frees"], ("invalid free", failure_index, tracking)
        cases.append({"fail_on_allocation": failure_index, "status": rc,
                      "leaked_allocations": 0, "invalid_frees": 0})
    assert sum(case["status"] == -2 for case in cases) > 0
    return {"cases": cases, "forced_failures": sum(case["status"] == -2 for case in cases),
            "successful_completions": sum(case["status"] == 0 for case in cases)}


def main():
    lib, command, sources = build_library()
    result = {"status": "pass", "scope": "Host C transition parity and error/allocator behavior; "
              "not an ESP timing, memory-capacity, energy, or deployment validation.",
              "compiler_command": command,
              "drop_and_recovery": drop_and_recovery_checks(lib),
              "error_preservation": error_preservation_checks(lib),
              "allocation_failure": allocation_failure_checks(lib),
              "tolerance": {"relative": 2e-11, "absolute": 2e-8}}
    provenance = sources + [ROOT / "include/cmdp.h", Path(__file__),
                            ROOT / "reference/run_integration.py",
                            ROOT / "reference/reproducibility/src/dect_cmdp/reference_dynamics_fixed_extension.py"]
    result["sha256"] = {str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest() for path in provenance}
    target = ROOT / "validation/edge_report.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "pass", "report": str(target),
                      "drop_and_recovery_transitions": result["drop_and_recovery"]["transitions"],
                      "scalar_comparisons": result["drop_and_recovery"]["scalar_comparisons"],
                      "maximum_absolute_float_difference": result["drop_and_recovery"]["maximum_absolute_float_difference"],
                      "error_preservation_cases": len(result["error_preservation"]),
                      "forced_allocation_failures": result["allocation_failure"]["forced_failures"]}, indent=2))


if __name__ == "__main__":
    main()
