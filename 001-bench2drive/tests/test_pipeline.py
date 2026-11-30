"""隔离的合成协议测试；测试图片不进入正式run目录，不冒充CARLA观测。"""
import copy
import json
from pathlib import Path
import sqlite3
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import pytest

from b2d_show.common import atomic_json, clean_id, load_config, within
from b2d_show.storage import RouteRecorder, connect_route
from b2d_show.server import ShowServer
from b2d_show import integration

@pytest.fixture
def environment(tmp_path):
    config=load_config();config['storage_root']=str(tmp_path/'runs');config['service']['port']=0
    config['workspace_root']=str(tmp_path)
    # 测试独立定义SDK profile，不依赖个人部署配置或实际CARLA安装。
    config['profiles']['test_sdk']={'simulator':'protocol_fixture','carla_version':'fixture-v1',
        'carla_root':'','benchmark':'fixture','benchmark_version':'test-only','benchmark_root':'',
        'integration':'sdk','supported_carla_versions':['fixture-v1'],'scope_engine_cleanup':False,'engine_extra_args':[]}
    config['_source']=str(tmp_path/'test_config.json');atomic_json(Path(config['_source']),config)
    root=Path(config['storage_root']);root.mkdir()
    for rid in ['run_a','run_b']:
        run=root/rid;run.mkdir();atomic_json(run/'run.json',{'run_id':rid,'label':'PROTOCOL TEST ONLY','model':'fixture','created_at':'2026-11-30T00:00:00+00:00','status':'finished','pinned':False,'profile':{}})
    return config

def record(config,rid='run_a'):
    r=RouteRecorder(Path(config['storage_root'])/rid,{'route_index':1,'repetition':0,'fixture':True},config['capture'])
    pixels=np.zeros((36,64,3),dtype=np.uint8);pixels[...,0]=220
    for i in range(3):
        r.submit({'carla_frame':100+i,'sim_time':i*.25,'pose':{'xyz':[i,0,0],'yaw':0},'control':{'throttle':.4,'brake':0,'steer':.1},'speed_mps':1.2}, {'front':(100+i,pixels.copy())} if i in [0,2] else {})
    atomic_json(r.path/'map.json',{'roads':[],'reference_route':[{'xyz':[0,0,0]},{'xyz':[10,0,0]}]})
    r.close({'official_result':{'status':'TEST_FIXTURE'},'fixture':True});return r

def test_trace_sqlite_image_frame_alignment(environment):
    r=record(environment);conn=connect_route(r.path)
    rows=conn.execute('SELECT * FROM frames ORDER BY seq').fetchall();assets=conn.execute('SELECT * FROM assets ORDER BY seq').fetchall();conn.close()
    assert [x['carla_frame'] for x in rows]==[100,101,102]
    assert [x['sensor_frame'] for x in assets]==[100,102]
    assert [json.loads(l)['seq'] for l in (r.path/'telemetry.jsonl').read_text().splitlines()]==[0,1,2]
    assert json.loads((r.path/'route.json').read_text())['frames_written']==3
    assert json.loads((r.path/'result.json').read_text())['official_result']['status']=='TEST_FIXTURE'

def test_queue_full_is_explicit(environment):
    config=copy.deepcopy(environment);config['capture']['queue_size']=1
    r=RouteRecorder(Path(config['storage_root'])/'run_a',{'route_index':2},config['capture'])
    accepted=[r.submit({'carla_frame':i,'sim_time':i*.05}) for i in range(100)]
    r.close();meta=json.loads((r.path/'route.json').read_text())
    assert meta['dropped_frames']==accepted.count(False)>0
    assert meta['frames_written']==sum(accepted)

def test_path_boundaries(tmp_path):
    with pytest.raises(ValueError):clean_id('../run')
    with pytest.raises(ValueError):within(tmp_path,tmp_path/'../outside')
    (tmp_path/'link').symlink_to('/etc')
    with pytest.raises(ValueError):within(tmp_path,tmp_path/'link/passwd')

def test_http_run_route_isolation_and_held_observation(environment):
    ra=record(environment,'run_a');rb=record(environment,'run_b');server=ShowServer(environment)
    t=threading.Thread(target=server.serve_forever,daemon=True);t.start();base='http://127.0.0.1:'+str(server.server_address[1])
    def get(path,headers=None):
        return urllib.request.urlopen(urllib.request.Request(base+path,headers=headers or {}))
    path='/api/runs/run_a/routes/'+ra.route_id
    try:
        with get(path+'/frame?seq=1') as response:frame=json.load(response)['frame']
        assert frame['carla_frame']==101 and frame['display_images'][0]['sensor_frame']==100 and frame['display_images'][0]['seq']==0
        with pytest.raises(urllib.error.HTTPError) as e:get('/api/runs/run_a/routes/'+rb.route_id+'/frame')
        assert e.value.code==404
        with pytest.raises(urllib.error.HTTPError) as e:get('/api/health',{'Host':'malicious.example'})
        assert e.value.code==403
        req=urllib.request.Request(base+'/api/runs/run_a/pin',data=b'{"pinned":true}',headers={'Content-Type':'application/json','Origin':'https://evil.example'},method='POST')
        with pytest.raises(urllib.error.HTTPError) as e:urllib.request.urlopen(req)
        assert e.value.code==403
        with get(path+'/assets/1') as response:assert response.headers['Content-Type']=='image/jpeg' and response.read().startswith(b'\xff\xd8')
    finally:server.shutdown();server.server_close();server.exports.shutdown();t.join()

def test_observer_preserves_control_and_calls_once(monkeypatch):
    calls=[];control=object();captured=[]
    monkeypatch.setattr(integration,'snapshot_control',lambda *x:captured.append(x))
    class Agent:
        def __call__(self):calls.append(1);return control
    integration.patch(Agent,'__call__',integration.wrap_agent_call)
    integration.patch(Agent,'__call__',integration.wrap_agent_call)
    assert Agent()() is control and len(calls)==1 and len(captured)==1

def test_model_prediction_snapshot_not_mutated_by_controller():
    class TCP:pass
    points=np.array([[[1.,2.],[3.,4.]]]);integration.STATE['active']=True
    def extract(module, output):
        return {'source':'user adapter','coordinates':'local xy','paths':[{'name':'trajectory','points':output['pred_wp'][0].tolist()}]}
    integration.latest_prediction(TCP(),{'pred_wp':points}, extract)
    points[:]=999
    assert integration.STATE['prediction']['paths'][0]['points']==[[1.,2.],[3.,4.]]
    integration.STATE['active']=False


def test_prediction_interface_rejects_unselected_batch_axis():
    from b2d_show.sdk import publish_prediction
    with pytest.raises(ValueError, match='points'):
        publish_prediction({'source':'fixture','coordinates':'local xy',
            'paths':[{'name':'wrong batch','points':[[[1,2],[3,4]]]}]})


def test_prediction_interface_keeps_independent_unbatched_points():
    from b2d_show.sdk import publish_prediction
    points=[[1.,2.],[3.,4.]]
    publish_prediction({'source':'fixture','coordinates':'local xy',
        'paths':[{'name':'selected','points':points}]})
    points[0][0]=999
    assert integration.STATE['prediction']['paths'][0]['points'][0]==[1.,2.]

def test_export_decodes_completely(environment):
    from b2d_show.video import export_video
    route=record(environment);result=export_video(route.path)
    assert result['status']=='ready' and result['frames']>=5 and result['bytes']>1000
    assert not (route.path/'video/replay.partial.mp4').exists()

def test_retention_keeps_metadata_and_pins(environment):
    from b2d_show.cli import cleanup
    ra=record(environment,'run_a');rb=record(environment,'run_b')
    path=Path(environment['storage_root'])/'run_b/run.json';meta=json.loads(path.read_text());meta['pinned']=True;atomic_json(path,meta)
    environment['retention']={'keep_latest_tasks':0,'ttl_hours':0}
    preview=cleanup(environment);assert len(preview['runs'])==1 and (ra.path/'images').is_dir()
    result=cleanup(environment,apply=True);assert len(result['runs'])==1
    assert not (ra.path/'images').exists() and (ra.path/'frames.sqlite3').exists() and (ra.path/'telemetry.jsonl').exists()
    assert (rb.path/'images').is_dir()

def test_b2dvl_bubble_adapter_observes_return_without_rewrite(environment,monkeypatch):
    from types import SimpleNamespace
    run_dir=Path(environment['storage_root'])/'run_a';monkeypatch.setattr(integration,'RUN',{'run_dir':str(run_dir)})
    class Bubble:
        def __init__(self,words):self.words=words
        def get_full_words(self):return self.words
    answer=Bubble('test answer; protocol fixture only')
    def fn(self,question,qid,frame):return answer
    wrapped=integration.wrap_vl(fn)
    assert wrapped(object(),Bubble('test question'),42,'frame_001') is answer
    events=[json.loads(x) for p in run_dir.glob('vl_events_*') for x in p.read_text().splitlines()]
    assert events[-1]['data']['source_frame']=='frame_001' and events[-1]['data']['question']=='test question'
    assert 'CARLA frame association' in events[-1]['data']['frame_alignment']

def test_config_version_mismatch_is_not_silently_accepted(environment):
    from b2d_show.common import create_run
    cfg=copy.deepcopy(environment);cfg['profiles']['bench2drive_0915']['carla_version']='1.0'
    with pytest.raises(ValueError):create_run(cfg,'bench2drive_0915','bad version','model',['true'])

def test_owned_engine_cleanup_never_stops_unrelated_group(environment):
    import os,subprocess
    from b2d_show.cli import cleanup_owned_engines
    run=Path(environment['storage_root'])/'run_a'
    owned=subprocess.Popen(['bash','-c','while true; do sleep 1; done','CarlaUE4.sh','-carla-rpc-port=1',str(run)],start_new_session=True)
    unrelated=subprocess.Popen(['sleep','30'],start_new_session=True)
    try:
        ticks=(Path('/proc')/str(owned.pid)/'stat').read_text().rpartition(')')[2].split()[19]
        atomic_json(run/('owned_engine_'+str(owned.pid)+'.json'),{'pid':owned.pid,'start_ticks':ticks})
        # 错误的启动时间必须拒绝，即使PID和名称相同。
        atomic_json(run/'owned_engine_wrong.json',{'pid':unrelated.pid,'start_ticks':'wrong'})
        result=cleanup_owned_engines(run);owned.wait(timeout=5)
        assert unrelated.poll() is None
        assert any(x['pid']==owned.pid and x['state']=='owned_group_stopped' for x in result)
    finally:
        if owned.poll() is None:os.killpg(owned.pid,15);owned.wait()
        unrelated.terminate();unrelated.wait()
