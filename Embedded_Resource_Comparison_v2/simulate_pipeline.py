"""Source-informed packet/queue simulation. Not an ESP/Arm instruction emulator.

Uses calibrated synthetic encoded-image arrivals, actual H264D C packetizer,
source-derived SPI delays, H4DX aggregation and DECT subslot lengths.
No claim of measured power, complete firmware RAM, or planner CPU execution.
"""
from pathlib import Path
from collections import deque
from dataclasses import asdict
import csv, ctypes, hashlib, heapq, importlib.util, json, math, shutil, subprocess, sys

HERE=Path(__file__).resolve().parent
SOURCE=HERE/'firmware_source'
STUDY=Path('/Users/antonio/Library/Mobile Documents/com~apple~CloudDocs/Sincronizacion/Investigaciones Ultimas/OJ-COMS/REVISION DEFINITIVA/Supplementary_Material/05_calibration_horizons')
def dump(name,obj):
    (HERE/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2))

def generate_inputs():
    spec=importlib.util.spec_from_file_location('archived_integration',STUDY/'run_integration.py')
    ri=importlib.util.module_from_spec(spec);spec.loader.exec_module(ri)
    cases=[];verification=[]
    for fit,act in [('a0_control',ri.A0),('a1_only',ri.A1),('a2_only',ri.A2)]:
        scenes,design=ri.params(fit)
        with (STUDY/'results'/f'{fit}_catalog434'/'trajectories.csv').open() as f: archived=list(csv.DictReader(f))
        for scene in scenes:
            for horizon in [0]:
                events=[]
                def trace(frame,event,arg):
                    if frame.f_code.co_name=='admit' and event=='return' and arg is True and frame.f_globals.get('__name__')==ri.model.__name__:
                        loc=frame.f_locals
                        if loc['stage']==0:
                            j=loc['job'];events.append({'time_s':loc['at'],'bytes':j.encoded_bytes,'idr':j.is_idr,'image_id':j.image_id})
                    return trace
                state=ri.model.ChainState()
                rows=sorted([r for r in archived if r['scenario']==scene.name and int(r['horizon'])==horizon],key=lambda r:int(r['window'])) if horizon else []
                for k in range(12):
                    a=act if not horizon else ri.model.Action(int(float(rows[k]['selected_target_bitrate_kbps'])),int(rows[k]['frame_rate_fps']),int(rows[k]['gop_images']),int(rows[k]['aggregation_records']),rows[k]['recovery_mode'])
                    # Same transition with and without instrumentation: exact equality.
                    plain_state,plain_row=ri.transition(state,a,scene,design,scene.duration_s/12)
                    sys.settrace(trace)
                    try:new,row=ri.transition(state,a,scene,design,scene.duration_s/12)
                    finally:sys.settrace(None)
                    assert asdict(new)==asdict(plain_state) and row==plain_row
                    if horizon:
                        for key in ['generated_images','decoded_images','decoded_bytes','latency_ms','psnr_y_db']:
                            assert math.isclose(float(row[key]),float(rows[k][key]),rel_tol=1e-12,abs_tol=1e-10),(fit,scene.name,horizon,key)
                    state=new
                cases.append({'name':f'{fit}_{scene.name}_'+(f'H{horizon}' if horizon else 'fixed'), 'calibration':fit,'scene':scene.name,'horizon':horizon,'duration_s':scene.duration_s,'frames':events})
                verification.append({'case':cases[-1]['name'],'instrumented_and_original_transitions_identical':True,'archived_video_metrics_reproduced': 'not applicable to fixed-load generation'})
    dump('synthetic_inputs.json',cases);dump('replay_verification.json',verification)
    return cases

def compile_and_check_packetizer():
    folder=HERE/'firmware_packetizer';folder.mkdir(exist_ok=True)
    for name in ['h264d_packet.c','h264d_packet.h']:
        shutil.copy2(SOURCE/'esp32_p4_h264_spi'/'main'/name,folder/name)
    suffix='.dylib' if sys.platform=='darwin' else '.so'
    libpath=folder/('libh264d'+suffix)
    subprocess.run(['clang','-shared','-fPIC','-O2',str(folder/'h264d_packet.c'),'-o',str(libpath)],check=True)
    lib=ctypes.CDLL(str(libpath));assert lib.h264d_packet_self_test()==0
    class View(ctypes.Structure):
        _fields_=[('type',ctypes.c_int),('sequence',ctypes.c_uint16),('payload',ctypes.POINTER(ctypes.c_uint8)),('payload_len',ctypes.c_size_t)]
    lib.h264d_build_packet.argtypes=[ctypes.c_int,ctypes.c_uint16,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p]
    lib.h264d_parse_packet.argtypes=[ctypes.c_void_p,ctypes.POINTER(View)]
    tests=0
    for n in [1,53,54,55,108,109,4541,7264,10890]:
        data=bytes((i%251 for i in range(n)));rebuilt=b''
        for seq,start in enumerate(range(0,n,54)):
            chunk=data[start:start+54];buf=ctypes.create_string_buffer(64)
            kind=1 if n<=54 else 2 if start==0 else 4 if start+54>=n else 3
            assert lib.h264d_build_packet(kind,seq,chunk,len(chunk),buf)==0
            view=View();assert lib.h264d_parse_packet(buf,ctypes.byref(view))==0
            rebuilt+=ctypes.string_at(view.payload,view.payload_len)
            corrupt=ctypes.create_string_buffer(buf.raw,64);corrupt[10]=bytes([buf.raw[10]^1])
            assert lib.h264d_parse_packet(corrupt,ctypes.byref(view))==-6
            tests+=1
        assert rebuilt==data
    class Bundle(ctypes.Structure):_fields_=[('len',ctypes.c_uint16),('data',ctypes.c_uint8*700)]
    assert ctypes.sizeof(Bundle)==702
    return {'original_c_self_test_passed':True,'packet_roundtrip_and_corruption_checks':tests,'bundle_size_bytes':702,'compiler':'host clang; not a target firmware build'}

def simulate(case,spi_us=174.0):
    # Encoded-frame jobs are synthetic load; one NAL/frame plus two short parameter
    # records/IDR. No H.264 encoding, firmware scheduler or RF-error emulation.
    q=[];serial=0;esp=deque();radio=deque();spi_busy=False;tx_wake=False
    pending=0;generation=0;next_tx=0.;tx_intervals=[]
    peak_esp=peak_radio=0;frame_skips=packet_drops=radio_drops=packets=sent=encoded=0
    def push(t,kind,data=None):
        nonlocal serial
        serial+=1;heapq.heappush(q,(t,serial,kind,data))
    for frame in case['frames']:push(frame['time_s'],'frame',frame)
    def start_spi(t):
        nonlocal spi_busy
        if esp and not spi_busy:
            esp.popleft();spi_busy=True;push(t+spi_us/1e6,'spi')
    def schedule_tx(t):
        nonlocal tx_wake
        if radio and not tx_wake:
            tx_wake=True;push(max(t,next_tx),'tx')
    def flush(t):
        nonlocal pending,generation,peak_radio,radio_drops
        if not pending:return
        if len(radio)<128:radio.append(8+64*pending);peak_radio=max(peak_radio,len(radio));schedule_tx(t)
        else:radio_drops+=1
        pending=0;generation+=1
    tbs=[18,117,217,311,407,503,604,700]
    assert next(i for i,x in enumerate(tbs) if x>=648)==7
    while q:
        t,_,kind,data=heapq.heappop(q)
        if kind=='frame':
            if len(esp)>384:frame_skips+=1;continue
            n=math.ceil(data['bytes']/54)
            if not data['idr'] and n>512:packet_drops+=n;continue
            if data['idr'] and esp:packet_drops+=len(esp);esp.clear()
            n+=2 if data['idr'] else 0
            if n>2048-len(esp):packet_drops+=n;continue
            esp.extend([None]*n);peak_esp=max(peak_esp,len(esp));encoded+=data['bytes'];start_spi(t)
        elif kind=='spi':
            spi_busy=False;packets+=1
            if not pending:
                generation+=1;push(t+.010,'flush',generation)
            pending+=1
            if pending==10:flush(t)
            start_spi(t)
        elif kind=='flush':
            if data==generation:flush(t)
        elif kind=='tx':
            tx_wake=False
            if not radio:continue
            size=radio.popleft();slots=next(i+1 for i,x in enumerate(tbs) if x>=size)
            duration=slots*.010/48 # mu=1, 48 subslots per10ms frame
            if tx_intervals:assert t>=tx_intervals[-1][1]-1e-12
            tx_intervals.append((t,t+duration));sent+=1;next_tx=t+.0021;schedule_tx(t)
    T=case['duration_s'];tx=sum(max(0,min(b,T)-max(a,0)) for a,b in tx_intervals)
    assert tx<=T and peak_esp<=2048 and peak_radio<=128
    nrf_j=.8695*tx+.1369*(T-tx) # no RX programmed in source TX role
    # Declared source-reference scenario, not measured or guaranteed board max.
    total_j=(.441+.4059)*T+nrf_j
    return {'case':case['name'],'duration_s':T,'synthetic_frames':len(case['frames']),'encoded_load_bytes':encoded,'spi_packets':packets,'dect_bundles_including_tail':sent,'peak_esp_queued_records':peak_esp,'peak_esp_queue_data_bytes':peak_esp*64,'peak_nrf_queued_bundles':peak_radio,'peak_nrf_queue_struct_bytes':peak_radio*702,'frame_skips':frame_skips,'packet_drops':packet_drops,'radio_queue_drops':radio_drops,'tx_airtime_in_observation_s':tx,'tx_duty_fraction':tx/T,'nrf_reference_energy_J':nrf_j,'nrf_reference_average_W':nrf_j/T,'three_component_reference_energy_J':total_j,'three_component_reference_average_W':total_j/T,'spi_record_time_assumption_us':spi_us,'evidence':'synthetic source-informed simulation; not firmware execution or measured energy; no full-board or planner-power claim'}

def main():
    packet_checks=compile_and_check_packetizer()
    cases=generate_inputs() if not (HERE/'synthetic_inputs.json').exists() else json.loads((HERE/'synthetic_inputs.json').read_text())
    assert all(c['horizon']==0 for c in cases), 'Only fixed A10 firmware profiles are modeled'
    rows=[simulate(c) for c in cases]
    sensitivity=[simulate(c,64) for c in cases] # wire-only optimistic comparison
    assert all(r['packet_drops']==0 and r['frame_skips']==0 and r['radio_queue_drops']==0 for r in rows),'Unexpectedloss: implement and validate IDR wait-state before interpreting'
    dump('pipeline_results.json',rows);dump('spi_wire_only_sensitivity.json',sensitivity)
    power={'OV2710_constructed_reference_W':.09*3.3+(.06+.020)*1.8,'ESP32P4_highest_listed_typical_scenario_W':.123*3.3,'nRF9151_TX_reference_W':.235*3.7,'simultaneous_reference_subtotal_W':.441+.4059+.8695,'all_TX_energy_60s_J':(.441+.4059+.8695)*60,'all_TX_energy_180s_J':(.441+.4059+.8695)*180,'full_bundle_PHY_airtime_s':8*.010/48,'continuous_full_bundle_train_duty':(8*.010/48)/.0021,'NOT_a_guaranteed_maximum':True,'excludes':'regulator losses, additional board circuitry, external-memory activity beyond chip reference, target planner execution; sensor supply rails assumed'}
    dump('power_scenarios.json',power)
    dump('simulation_checks.json',{'packetizer':packet_checks,'cases':len(rows),'within_capacity':True,'no_drops_in_reported_simulations':True,'all_radio_intervals_nonoverlapping':True,'no_mcu_cycle_emulation':True,'assumptions':['standard production source; correspondence to experimental binary not verified','one synthetic NAL per encoded-image job; two parameter records per IDR','instantaneous encoding and packet enqueue; actual CPU cost excluded','ideal SPI174us includes only wire and explicit source delays','ideal10ms bundle timeout; real RTOS time quantization/latency excluded','all modem requests and RF transmissions successful; no retries; start/stop transition latency and energy excluded','no planner execution or H-specific compute energy is simulated','sensor25fpsRAW capture buffers budgeted; transport arrivals are only model-available image jobs, not every raw capture or nominal encoding attempt; original NAL trace and parameter-byte attribution unavailable']})
    print(json.dumps({'cases':len(rows),'packetizer_checks':packet_checks,'power':power,'fixed_cases':[r for r in rows if r['case'].endswith('fixed')]},indent=2))

if __name__=='__main__':main()
