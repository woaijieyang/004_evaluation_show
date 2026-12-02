"""用户反馈的回归测试；数据为隔离fixture，不能当作模型评测结果。"""
import copy
import datetime
import json
import os
from pathlib import Path
import time
import pytest
from test_pipeline import environment, record
from b2d_show.common import atomic_json, create_run
from b2d_show.cli import cleanup

def make_task(config,index,age_hours,workers=1):
    root=Path(config['storage_root']);task=root/('task_'+str(index));task.mkdir()
    ended=datetime.datetime.fromtimestamp(time.time()-age_hours*3600,datetime.timezone.utc).isoformat()
    atomic_json(task/'run.json',{'run_id':task.name,'task_id':task.name,'status':'finished','created_at':ended,'ended_at':ended,'pinned':False})
    for i in range(workers):
        route=task/'routes'/('route_'+str(i));(route/'images').mkdir(parents=True)
        (route/'images/fixture.jpg').write_bytes(b'test-cache-not-an-image')
        atomic_json(route/'route.json',{'route_id':route.name,'frames_written':1,'status':'ended'})
    return task

def test_latest_ten_tasks_protected_regardless_of_worker_count(environment):
    cfg=environment;cfg['retention']={'keep_latest_tasks':10,'ttl_hours':12}
    tasks=[make_task(cfg,i,40-i,workers=3 if i==11 else 1) for i in range(12)]
    result=cleanup(cfg,apply=True)
    assert {r['run_id'] for r in result['runs']}=={'task_0','task_1'}
    assert all((p/'routes/route_0/images/fixture.jpg').exists() for p in tasks[2:])
    assert len(list(tasks[-1].glob('routes/*/images/fixture.jpg')))==3

def test_extra_task_within_twelve_hours_is_not_deleted(environment):
    cfg=environment;cfg['retention']={'keep_latest_tasks':0,'ttl_hours':12}
    task=make_task(cfg,1,11.5)
    assert cleanup(cfg,apply=True)['runs']==[]
    assert (task/'routes/route_0/images/fixture.jpg').exists()

def test_user_can_disable_expiry(environment):
    cfg=environment;cfg['retention']={'keep_latest_tasks':0,'ttl_hours':None}
    make_task(cfg,1,10000)
    assert cleanup(cfg,apply=True)['runs']==[]

def test_explicit_task_identity_reuses_task_not_gpu(environment):
    cfg=environment
    first,_=create_run(cfg,'bench2drive_0915','same task','TCP',['eval','gpu0'],task_id='shared_eval')
    second,meta=create_run(cfg,'bench2drive_0915','same task','TCP',['eval','gpu1'],task_id='shared_eval')
    assert first==second and meta['task_id']=='shared_eval'
    assert len(list(first.parent.glob('shared_eval/run.json')))==1
    with pytest.raises(ValueError):create_run(cfg,'bench2drive_0915','same task','VAD',['eval'],task_id='shared_eval')

def test_actions_are_explicit_one_based_indices(environment):
    route=record(environment)
    rows=[json.loads(x) for x in (route.path/'telemetry.jsonl').read_text().splitlines()]
    assert [x['action_index'] for x in rows]==[1,2,3]
    assert json.loads((route.path/'route.json').read_text())['total_actions']==3

def test_offline_package_contains_complete_task_and_local_viewer(environment):
    import zipfile
    from b2d_show.video import export_task_archive
    route=record(environment);result=export_task_archive(route.run_dir)
    assert result['status']=='ready'
    with zipfile.ZipFile(route.run_dir/'exports/task-replay.zip') as archive:
        names=archive.namelist();assert 'index.html' in names and 'task-data.js' in names
        assert any(n.startswith('routes/'+route.route_id) and n.endswith('.jpg') for n in names)
        assert 'window.E2E_OFFLINE' in archive.read('task-data.js').decode()
        assert b'file://' in archive.read('OFFLINE_README.txt')


@pytest.mark.parametrize('identity',['viewer_fingerprint','archive_source_fingerprint'])
def test_archive_rejects_sources_changed_during_export(environment,monkeypatch,identity):
    import zipfile
    from b2d_show import video
    route=record(environment)
    changed=False
    original=zipfile.ZipFile.writestr

    def write_and_change(archive,name,*args,**kwargs):
        nonlocal changed
        result=original(archive,name,*args,**kwargs)
        if name=='task-data.js':changed=True
        return result

    monkeypatch.setattr(video,identity,lambda *args:'after' if changed else 'before')
    monkeypatch.setattr(zipfile.ZipFile,'writestr',write_and_change)
    result=video.export_task_archive(route.run_dir)
    assert result['status']=='error'
    assert '导出期间' in result['error']
    assert not (route.run_dir/'exports/task-replay.zip').exists()
    assert not (route.run_dir/'exports/task-replay.partial.zip').exists()
    assert (route.path/'frames.sqlite3').is_file()

def test_mp4_default_and_optional_parallel_layout(environment):
    from b2d_show.video import export_video
    route=record(environment)
    main=export_video(route.path)
    assert main['status']=='ready' and main['layout']['include_other_cameras'] is False and main['layout']['bev_sensor']=='bev'
    alternate=export_video(route.path,{'include_other_cameras':True,'include_world_map':True,'include_model_prediction':True})
    from b2d_show.video import PRESENTATION_VERSION
    assert alternate['status']=='ready' and alternate['layout']['include_world_map'] and alternate['presentation_version']==PRESENTATION_VERSION

def test_two_workers_create_one_complete_task(environment,tmp_path):
    import subprocess,sys,threading
    from b2d_show.server import ShowServer,run_info
    cfg=environment;server=ShowServer(cfg);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    cfg['service']['port']=server.server_address[1];atomic_json(Path(cfg['_source']),cfg)
    script=tmp_path/'sdk_worker.py'
    script.write_text('''from b2d_show.sdk import EvaluationRecorder
import time,os
rec=EvaluationRecorder()
worker=os.environ['E2E_SHOW_WORKER_ID']
rec.start_route({'route_index':1 if worker=='worker_a' else 2,'route_name':'PROTOCOL FIXTURE '+worker})
for i in range(8):
 rec.record({'carla_frame':100+i,'sim_time':i*.05,'control':{'throttle':.3,'brake':0,'steer':.1}})
 time.sleep(.03)
rec.end_route({'official_result':{'status':'PROTOCOL FIXTURE ONLY'}})
''')
    commands=[];children=[]
    try:
        for worker in ['worker_a','worker_b']:
            command=[sys.executable,'-m','b2d_show.cli','--config',cfg['_source'],'run','--profile','test_sdk','--model','Fixture','--dataset','ProtocolFixture','--count','2','--kind','test','--label','Whole task','--task-id','one_task','--worker-id',worker,'--',sys.executable,str(script)]
            children.append(subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT))
        for child in children:
            output=child.communicate(timeout=30)[0].decode();assert child.returncode==0,output
        task=Path(cfg['storage_root'])/'one_task';info=run_info(task)
        assert info['worker_count']==2 and info['route_count']==2 and info['frames_written']==16 and not info['process_alive']
        assert info['task_complete'] is True and info['finished_routes']==2 and info['kind']=='test'
        assert len(list(task.glob('workers/*/worker.json')))==2
        assert len(list(Path(cfg['storage_root']).glob('one_task/run.json')))==1
    finally:
        for child in children:
            if child.poll() is None:child.terminate();child.wait()
        server.shutdown();server.server_close();server.exports.shutdown();thread.join()

def test_live_task_has_history_and_policy_is_user_configurable(environment):
    import threading,urllib.request,sqlite3
    from b2d_show.server import ShowServer
    route=record(environment);meta=json.loads((route.path/'route.json').read_text());meta['status']='running';atomic_json(route.path/'route.json',meta)
    server=ShowServer(environment);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();url='http://127.0.0.1:'+str(server.server_address[1])
    try:
        with urllib.request.urlopen(url+'/api/runs/run_a/routes/'+route.route_id+'/frame?seq=0') as response:payload=json.load(response)
        assert payload['frame']['action_index']==1
        request=urllib.request.Request(url+'/api/policy',data=b'{"keep_latest_tasks":5,"ttl_hours":2}',headers={'Content-Type':'application/json'},method='POST')
        with urllib.request.urlopen(request) as response:assert json.load(response)=={'keep_latest_tasks':5,'ttl_hours':2,'data_types':['images','video','archive'],'max_cache_gb':50}
        assert json.loads(Path(environment['_source']).read_text())['retention']['keep_latest_tasks']==5
    finally:server.shutdown();server.server_close();server.exports.shutdown();thread.join()

def test_parallel_cold_start_reuses_one_service(environment):
    import subprocess,sys,socket,urllib.request
    cfg=environment
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));cfg['service']['port']=sock.getsockname()[1]
    atomic_json(Path(cfg['_source']),cfg)
    command=[sys.executable,'-m','b2d_show.cli','--config',cfg['_source']]
    children=[subprocess.Popen(command+['start'],stdout=subprocess.PIPE,stderr=subprocess.STDOUT) for _ in range(2)]
    try:
        for child in children:
            text=child.communicate(timeout=20)[0].decode();assert child.returncode==0,text
        with urllib.request.urlopen('http://127.0.0.1:'+str(cfg['service']['port'])+'/api/health') as f:assert json.load(f)['root']==cfg['storage_root']
    finally:subprocess.run(command+['stop'],capture_output=True,timeout=10)

def test_one_worker_finishing_does_not_expire_whole_task(environment):
    import subprocess
    cfg=environment;cfg['retention']={'keep_latest_tasks':0,'ttl_hours':0};task=make_task(cfg,99,40)
    children=[subprocess.Popen(['sleep','30']) for _ in range(2)]
    try:
        for i,child in enumerate(children):
            ticks=(Path('/proc')/str(child.pid)/'stat').read_text().rpartition(')')[2].split()[19]
            atomic_json(task/'workers'/str(i)/'worker.json',{'worker_id':str(i),'pid':child.pid,'start_ticks':ticks,'status':'running'})
        children[0].terminate();children[0].wait()
        assert cleanup(cfg,apply=True)['runs']==[]
        assert (task/'routes/route_0/images/fixture.jpg').exists()
        children[1].terminate();children[1].wait()
        assert cleanup(cfg,apply=True)['runs'][0]['run_id']=='task_99'
    finally:
        for child in children:
            if child.poll() is None:child.terminate();child.wait()
