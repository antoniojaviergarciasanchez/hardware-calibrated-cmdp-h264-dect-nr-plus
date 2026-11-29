"""Compare repository defaults and matched input; not a DMA energy benchmark."""
from pathlib import Path
from dataclasses import replace
import importlib.util,sys,json,hashlib,struct,copy
import simulate_pipeline as sim

HERE=Path(__file__).resolve().parent
RAW=HERE/'firmware_source'
def write(name,obj):(HERE/name).write_text(json.dumps(obj,indent=2,ensure_ascii=False))

def generate_cases():
    spec=importlib.util.spec_from_file_location('ri',sim.STUDY/'run_integration.py')
    ri=importlib.util.module_from_spec(spec);spec.loader.exec_module(ri)
    scenes,design=ri.params('a0_control');cases=[]
    for label,action in [('standard_defaults',ri.A0),('dma_defaults',replace(ri.A0,bitrate_kbps=300,gop_images=5))]:
        for scene in scenes:
            events=[]
            def trace(frame,event,arg):
                if frame.f_code.co_name=='admit' and event=='return' and arg is True and frame.f_globals.get('__name__')==ri.model.__name__:
                    if frame.f_locals['stage']==0:
                        j=frame.f_locals['job'];events.append({'time_s':frame.f_locals['at'],'bytes':j.encoded_bytes,'idr':j.is_idr,'image_id':j.image_id})
                return trace
            state=ri.model.ChainState()
            for k in range(12):
                sys.settrace(trace)
                try:state,row=ri.transition(state,action,scene,design,scene.duration_s/12)
                finally:sys.settrace(None)
            cases.append({'name':label+'_'+scene.name,'profile':label,'scene':scene.name,'horizon':0,'duration_s':scene.duration_s,'frames':events})
    write('variant_synthetic_inputs.json',cases)
    return cases

def main():
    # Both full, unmodified source trees are included for portable comparison.
    names=set(p.relative_to(RAW/'esp32_p4_h264_spi') for p in (RAW/'esp32_p4_h264_spi').rglob('*') if p.is_file()) | set(p.relative_to(RAW/'DMA_Enabled') for p in (RAW/'DMA_Enabled').rglob('*') if p.is_file())
    diff=[]
    for name in sorted(names):
        a=RAW/'esp32_p4_h264_spi'/name;b=RAW/'DMA_Enabled'/name
        if not a.exists() or not b.exists() or a.read_bytes()!=b.read_bytes():
            diff.append({'file':str(name),'standard_sha256':hashlib.sha256(a.read_bytes()).hexdigest() if a.exists() else None,'dma_sha256':hashlib.sha256(b.read_bytes()).hexdigest() if b.exists() else None})
    write('variant_source_differences.json',diff)
    binary=HERE/'archived_binary'/'esp32_p4_eye_h264_spi_app.bin'
    if binary.exists():
        data=binary.read_bytes();magic=struct.pack('<I',0xABCD5432);assert data.count(magic)==1
        off=data.index(magic)
        def string(offset,length):return data[off+offset:off+offset+length].split(b'\0')[0].decode('ascii')
        desc={'path':str(binary.relative_to(HERE)),'size_bytes':len(data),'descriptor_offset':off,'project_name':string(48,32),'version':string(16,32),'time':string(80,16),'date':string(96,16),'idf_ver':string(112,32),'sha256':hashlib.sha256(data).hexdigest(),'scope':'identifies archived binary, not the flashed unit or experimental recording'}
        assert desc['project_name']=='esp32_p4_h264_spi';write('archived_binary_descriptor.json',desc)
    cases=json.loads((HERE/'variant_synthetic_inputs.json').read_text()) if (HERE/'variant_synthetic_inputs.json').exists() else generate_cases()
    rows=[sim.simulate(c) for c in cases]
    # CPU, DMA descriptors and cache-operation costs are absent from this model.
    matched=[]
    for c in cases:
        if c['profile']=='standard_defaults':
            a=sim.simulate(c);b=sim.simulate(copy.deepcopy(c));assert a==b
            matched.append({'scene':c['scene'],'same_input_same_ideal_transport_result':True,'dma_saving_quantified':False})
    assert all(not(r['frame_skips'] or r['packet_drops'] or r['radio_queue_drops']) for r in rows)
    write('variant_load_results.json',rows);write('matched_input_check.json',matched)
    print(json.dumps([{k:r[k] for k in ['case','tx_duty_fraction','nrf_reference_average_W','three_component_reference_average_W','peak_esp_queue_data_bytes','peak_nrf_queue_struct_bytes']} for r in rows],indent=2))

if __name__=='__main__':main()
