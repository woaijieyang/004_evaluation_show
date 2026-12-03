'''记录入口的数据契约：坏输入在调用处报错，不污染异步写入线程。'''
import threading
import io
import json
import urllib.request
import zipfile
import numpy as np
import pytest
from PIL import Image
from test_pipeline import environment
from b2d_show.common import create_run
from b2d_show.sdk import EvaluationRecorder
from b2d_show.storage import RouteRecorder


@pytest.fixture
def recorder(environment,monkeypatch):
    run,_=create_run(environment,'test_sdk','recording contract','fixture',[],dataset='fixture',count=1,kind='test')
    monkeypatch.setenv('E2E_SHOW_RUN_DIR',str(run))
    value=EvaluationRecorder();value.start_route({'route_index':0})
    yield value
    value.close()


def test_image_is_a_snapshot_before_background_encoding(environment,monkeypatch):
    release=threading.Event();consume=RouteRecorder._consume
    def delayed(self):
        release.wait(3)
        consume(self)
    monkeypatch.setattr(RouteRecorder,'_consume',delayed)
    run,_=create_run(environment,'test_sdk','image ownership','fixture',[],kind='test')
    monkeypatch.setenv('E2E_SHOW_RUN_DIR',str(run))
    value=EvaluationRecorder();value.start_route({'route_index':0})
    path=value.route.path
    pixels=np.zeros((36,64,3),dtype=np.uint8);pixels[...,0]=240
    try:
        value.record({'carla_frame':10,'sim_time':.5},{'front':(10,pixels)})
        pixels[:]=0
    finally:
        release.set();value.close()
    with Image.open(next((path/'images').glob('*.jpg'))) as image:
        assert np.asarray(image)[...,0].mean()>220,'调用者复用buffer不能改变已提交图像'


@pytest.mark.parametrize('bad',[
    {'carla_frame':True,'sim_time':.5},
    {'carla_frame':10,'sim_time':float('nan')},
    {'carla_frame':10,'sim_time':.5,'pose':{'xyz':[0,1],'yaw':0}},
    {'carla_frame':10,'sim_time':.5,'control':{'throttle':float('inf')}},
])
def test_bad_frame_is_rejected_before_enqueue_and_writer_survives(recorder,bad):
    with pytest.raises(ValueError):recorder.record(bad)
    assert recorder.route.count==0 and recorder.route.writer_error is None
    assert recorder.record({'carla_frame':10,'sim_time':.5})


@pytest.mark.parametrize('field,value',[
    ('actors',[None]),
    ('actors',[{'xyz':[1,2]}]),
    ('actors',[{'xyz':[1,2,3],'extent':[1,-1,1]}]),
    ('traffic_lights',[{'xyz':[1,2]}]),
    ('traffic_lights',[{'xyz':[1,2,3],'state':False}]),
    ('ego_box',{'vertices':[[0,0,0]]*7}),
    ('velocity',[1,2]),
    ('speed_mps',-1),
    ('ego_traffic_light',{'at_light':'false','state':'Green'}),
    ('criteria',[None]),
    ('criteria',[{'name':'Collision','events':[None]}]),
    ('sensor_frames',{'front':True}),
])
def test_scene_geometry_is_rejected_before_it_can_break_the_viewer(recorder,field,value):
    with pytest.raises(ValueError):
        recorder.record({'carla_frame':10,'sim_time':.5,field:value})
    assert recorder.route.count==0 and recorder.route.writer_error is None
    assert recorder.record({'carla_frame':10,'sim_time':.5})


def test_sdk_frame_rejects_feature_objects_without_expanding_them(recorder):
    expanded=[]
    class FeatureProxy:
        __slots__=()
        def tolist(self):
            expanded.append(True)
            return [0,1,2]
    with pytest.raises(ValueError,match='JSON'):
        recorder.record({'carla_frame':10,'sim_time':.5,'hidden_features':FeatureProxy()})
    assert not expanded,'SDK不能在容量检查前调用大型特征的tolist'
    assert recorder.route.count==0


def test_sdk_frame_keeps_numpy_rgb_in_the_separate_image_channel(recorder):
    image=np.zeros((8,12,3),dtype=np.uint8)
    with pytest.raises(ValueError,match='JSON'):
        recorder.record({'carla_frame':10,'sim_time':.5,'raw_pixels':image})
    assert recorder.route.count==0
    assert recorder.record({'carla_frame':10,'sim_time':.5},{'front':(10,image)})


@pytest.mark.parametrize('image',[
    (10,np.zeros((2,2,4),dtype=np.uint8)),
    (10,np.zeros((2,2,3),dtype=np.float32)),
    (11,np.zeros((2,2,3),dtype=np.uint8)),
])
def test_invalid_or_future_image_is_rejected_at_the_caller(recorder,image):
    with pytest.raises(ValueError):recorder.record({'carla_frame':10,'sim_time':.5},{'front':image})
    assert recorder.route.count==0


@pytest.mark.parametrize('bad',[{'carla_frame':9,'sim_time':.6},{'carla_frame':11,'sim_time':.4}])
def test_route_clock_cannot_go_backwards(recorder,bad):
    recorder.record({'carla_frame':10,'sim_time':.5})
    with pytest.raises(ValueError,match='回退'):recorder.record(bad)
    assert recorder.route.count==1
    assert recorder.record({'carla_frame':11,'sim_time':.6})


def test_sdk_without_wrapper_has_an_actionable_error(monkeypatch):
    monkeypatch.delenv('E2E_SHOW_RUN_DIR',raising=False)
    with pytest.raises(RuntimeError,match='b2d-show.sh run'):
        EvaluationRecorder()


def test_configured_camera_roles_are_shared_by_http_and_offline_archive(environment):
    from b2d_show.server import ShowServer
    from b2d_show.video import export_task_archive
    environment['retention']={'keep_latest_tasks':20,'ttl_hours':48}
    run,_=create_run(environment,'test_sdk','camera protocol','fixture',[],dataset='fixture',count=1,kind='test')
    sensors=[{'id':'rgb_0','type':'sensor.camera.rgb','yaw':-90,'pitch':0},
             {'id':'overhead_custom','type':'sensor.camera.rgb','yaw':0,'pitch':-90,
              'x':0,'y':0,'z':50,'width':64,'height':36,'fov':70}]
    recorder=RouteRecorder(run,{'route_index':0,'sensors':sensors,'visualization_sensors':sensors},environment['capture'])
    recorder.submit({'carla_frame':10,'sim_time':.5,'pose':{'xyz':[0,0,0],'yaw':0}},
                    {'rgb_0':(10,np.full((36,64,3),120,dtype=np.uint8)),
                     'overhead_custom':(10,np.full((36,64,3),160,dtype=np.uint8))})
    recorder.close({'official_result':{'status':'PROTOCOL_FIXTURE'}})
    server=ShowServer(environment);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        base='http://127.0.0.1:'+str(server.server_address[1])+'/api/runs/'+run.name+'/routes/'+recorder.route_id
        with urllib.request.urlopen(base+'/frame?seq=0') as response:frame=json.load(response)['frame']
        cameras={a['sensor_id']:a for a in frame['display_images']}
        assert cameras['rgb_0']['camera']['direction']=='left'
        assert cameras['overhead_custom']['camera']['role']=='simulator_bev'
        with urllib.request.urlopen(base+'/assets/'+str(cameras['overhead_custom']['id'])+'?view=bev-v1') as response:
            assert response.headers['Content-Type']=='image/png'
            with Image.open(io.BytesIO(response.read())) as picture:assert picture.width==1024
    finally:
        server.shutdown();server.server_close();server.exports.shutdown();thread.join()
    result=export_task_archive(run)
    assert result['status']=='ready',result
    with zipfile.ZipFile(run/'exports/task-replay.zip') as archive:
        manifest=json.loads(archive.read('task-data.js').decode().split('=',1)[1].strip().rstrip(';'))
        assert manifest['policy']=={'keep_latest_tasks':20,'ttl_hours':48,'data_types':['images','video','archive'],'max_cache_gb':50}
        text=archive.read('routes/'+recorder.route_id+'/data.js').decode()
        bundle=json.loads(text.split('=',1)[1].strip().rstrip(';'))
        assert {a['sensor_id']:a['camera'] for a in bundle['assets']}=={key:row['camera'] for key,row in cameras.items()}
        observer=next(a for a in bundle['assets'] if a['camera']['role']=='simulator_bev')
        assert observer['path'].endswith('.bev.png') and observer['raw_path'].endswith('.jpg')


def test_data_modules_do_not_import_the_http_server():
    import ast
    from pathlib import Path
    from b2d_show import storage,sdk,video
    for module in [storage,sdk,video]:
        tree=ast.parse(Path(module.__file__).read_text())
        assert not any(isinstance(node,ast.ImportFrom) and node.module=='server' for node in ast.walk(tree)),module.__name__


def test_camera_direction_uses_actual_extrinsics_before_sensor_name():
    from b2d_show.simulator import camera_description
    actual=camera_description('CAM_FRONT',{'yaw':-90,'pitch':0})
    assert actual['direction']=='left','方向应依据真实外参，不应被具有误导性的ID覆盖'
    assert actual['label']=='LEFT / 左视 · CAM_FRONT','保留原始ID，便于核对调用方配置'
    assert camera_description('CAM_BACK_LEFT',{})['direction']=='rear_left'
    assert camera_description('rgb_0',{})['direction']=='unknown'


def test_exported_video_caption_explains_direction_for_nonsemantic_sensor_id(environment,monkeypatch):
    from PIL import ImageDraw
    from b2d_show.video import export_video
    from b2d_show.common import create_run
    run,_=create_run(environment,'test_sdk','video direction','fixture',[],kind='test')
    specs=[{'id':'rgb_0','type':'sensor.camera.rgb','yaw':-90,'pitch':0}]
    recorder=RouteRecorder(run,{'route_index':0,'sensors':specs},environment['capture'])
    recorder.submit({'carla_frame':9,'sim_time':.4})
    recorder.submit({'carla_frame':10,'sim_time':.5},{'rgb_0':(10,np.zeros((16,32,3),np.uint8))})
    recorder.close({'official_result':{'status':'PROTOCOL_FIXTURE'}})
    labels=[];draw_text=ImageDraw.ImageDraw.text
    def observe_text(self,xy,text,*args,**kwargs):
        labels.append(str(text))
        return draw_text(self,xy,text,*args,**kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw,'text',observe_text)
    result=export_video(recorder.path,{'main_sensor':'rgb_0'})
    assert result['status']=='ready',result
    assert any('MAIN: LEFT / rgb_0' in label and 'sensor 10' in label for label in labels)
    assert 'NO RECORDED IMAGE' in labels and 'NO RECORDED BEV' not in labels


def test_multicamera_video_headers_fit_panel_and_keep_source_frame(environment,monkeypatch):
    from PIL import ImageDraw
    from b2d_show.video import export_video
    from b2d_show.common import create_run
    run,_=create_run(environment,'test_sdk','video header fit','fixture',[],kind='test')
    ids=['front_'+('camera_segment_'*4)]+['camera_'+str(i) for i in range(4)]
    specs=[{'id':name,'type':'sensor.camera.rgb','yaw':0,'pitch':0} for name in ids]
    recorder=RouteRecorder(run,{'route_index':0,'sensors':specs},environment['capture'])
    pixels=np.zeros((16,32,3),np.uint8)
    recorder.submit({'carla_frame':10,'sim_time':.5},{name:(10,pixels) for name in ids})
    recorder.close({'official_result':{'status':'PROTOCOL_FIXTURE'}})
    boxes=[];captions=[];rectangle=ImageDraw.ImageDraw.rectangle;text=ImageDraw.ImageDraw.text
    def observe_box(self,xy,*args,**kwargs):
        if kwargs.get('fill')=='#1d3649':boxes.append(tuple(xy))
        return rectangle(self,xy,*args,**kwargs)
    def observe_text(self,xy,value,*args,**kwargs):
        if ' | sensor ' in str(value):captions.append((self.textbbox(xy,str(value),font=kwargs['font']),str(value),kwargs['font'].size))
        return text(self,xy,value,*args,**kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw,'rectangle',observe_box)
    monkeypatch.setattr(ImageDraw.ImageDraw,'text',observe_text)
    result=export_video(recorder.path,{'main_sensor':ids[0],'include_other_cameras':True})
    assert result['status']=='ready',result
    assert captions
    for bounds,label,size in captions:
        panel=next(box for box in boxes if box[0]<=bounds[0]<box[2] and box[1]<=bounds[1]<box[3])
        assert bounds[2]<=panel[2]-5,'标题不能越过本面板右边界'
        assert size>=14 and label.endswith(' | sensor 10')


def test_task_catalog_does_not_scan_media_or_unmatched_route_trees(environment,monkeypatch):
    from b2d_show import storage
    from b2d_show.common import atomic_json
    from b2d_show.server import ShowServer
    route=environment['storage_root']
    from pathlib import Path
    root=Path(route)
    for name,model in [('run_a','Wanted'),('run_b','Other')]:
        file=root/name/'run.json'
        data=json.loads(file.read_text());data.update(model=model,kind='test')
        atomic_json(file,data)
    ignored=root/'run_b/routes/ignored/route.json'
    ignored.parent.mkdir(parents=True)
    atomic_json(ignored,{'route_id':'ignored','status':'starting','frames_written':0})
    def forbidden(path):
        raise AssertionError('目录加载不能递归扫描每个任务的媒体')
    monkeypatch.setattr(storage,'storage_bytes',forbidden)
    original=storage.route_metadata
    def metadata(path):
        assert 'run_b' not in str(path),'搜索未命中的任务不能展开路线'
        return original(path)
    monkeypatch.setattr(storage,'route_metadata',metadata)
    server=ShowServer(environment)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        url='http://127.0.0.1:'+str(server.server_address[1])+'/api/runs?q=Wanted&kind=test'
        with urllib.request.urlopen(url) as response:data=json.load(response)
        assert [item['run_id'] for item in data['runs']]==['run_a']
        assert data['runs'][0]['storage_bytes'] is None,'未统计不能冒充0字节'
    finally:
        server.shutdown();server.server_close();server.exports.shutdown();thread.join()


def test_selected_task_routes_do_not_wait_for_media_capacity(environment, monkeypatch):
    '''慢媒体盘上的容量扫描不能卡住路线、动作计数和任务切换。'''
    import concurrent.futures
    import time
    from pathlib import Path
    from b2d_show import storage
    from b2d_show.server import ShowServer
    run = Path(environment['storage_root']) / 'run_a'
    entered, release = threading.Event(), threading.Event()
    original = Path.rglob
    scans = []
    def slow_media(path, pattern):
        if path == run:
            scans.append(str(path)); entered.set(); release.wait(3)
        return original(path, pattern)
    monkeypatch.setattr(storage, 'SIZE_CACHE', {})
    monkeypatch.setattr(Path, 'rglob', slow_media)
    server = ShowServer(environment)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    def request():
        url = 'http://127.0.0.1:' + str(server.server_address[1]) + '/api/runs/run_a/routes'
        with urllib.request.urlopen(url, timeout=4) as response:
            return json.load(response)
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(request)
            try:
                assert entered.wait(1)
                _, unfinished = concurrent.futures.wait([pending], timeout=.3)
                assert not unfinished, '路线接口仍在等待媒体目录扫描'
                assert pending.result()['run']['storage_bytes'] is None
                for _ in range(3):
                    assert request()['run']['storage_bytes'] is None
                assert len(scans) == 1, '重复刷新不得累积扫描线程'
            finally:
                release.set(); pending.result(timeout=4)
        deadline = time.monotonic() + 2
        while str(run) not in storage.SIZE_CACHE and time.monotonic() < deadline:
            time.sleep(.01)
        assert request()['run']['storage_bytes'] > 0
    finally:
        release.set(); server.shutdown(); server.server_close(); server.exports.shutdown(); thread.join()


def test_archive_acceptance_does_not_scan_task_media(environment, monkeypatch):
    '''受理导出只查任务资格；慢媒体容量统计留在后台导出中。'''
    from b2d_show import storage, video
    from b2d_show.server import ShowServer
    entered, release = threading.Event(), threading.Event()
    def forbidden_capacity(path):
        raise AssertionError('受理请求不得等待递归媒体容量统计')
    def background_export(run, limits):
        entered.set(); release.wait(3)
        return {'status': 'ready'}
    monkeypatch.setattr(storage, 'storage_bytes', forbidden_capacity)
    monkeypatch.setattr(video, 'export_task_archive', background_export)
    server = ShowServer(environment)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        url = 'http://127.0.0.1:' + str(server.server_address[1]) + '/api/runs/run_a/archive'
        request = urllib.request.Request(url, data=b'{}',
                                         headers={'Content-Type': 'application/json'}, method='POST')
        with urllib.request.urlopen(request, timeout=2) as response:
            assert response.status == 202
            assert json.load(response)['status'] == 'queued'
        assert entered.wait(1)
        assert not release.is_set(), '请求应在后台导出结束前返回'
    finally:
        release.set(); server.shutdown(); server.server_close()
        server.exports.shutdown(); thread.join()


def test_public_vl_message_owns_its_data_and_reports_unknown_fields(monkeypatch):
    from b2d_show.sdk import publish_vl
    from b2d_show import integration
    STATE={}
    monkeypatch.setattr(integration,'STATE',STATE)
    nodes=[{'name':'visible user node'}]
    publish_vl(question='fixture',answer='public text',reasoning_nodes=nodes)
    nodes[0]['name']='mutated'
    assert STATE['vl']['reasoning_nodes'][0]['name']=='visible user node'
    with pytest.raises(ValueError,match='未知'):
        publish_vl(unknown_field='typo')


def test_public_prediction_reports_non_json_data_at_the_caller():
    from b2d_show.sdk import publish_prediction
    with pytest.raises(ValueError,match='JSON'):
        publish_prediction({'source':'fixture','coordinates':'local','paths':[],
                            'unsupported':np.zeros((1,),dtype=np.float32)})


def test_export_cache_uses_the_renderer_protocol_identity(tmp_path,monkeypatch):
    from b2d_show.common import atomic_json,PRESENTATION_VERSION
    from b2d_show.storage import export_status
    (tmp_path/'video').mkdir()
    atomic_json(tmp_path/'video/export.json',{'status':'ready','presentation_version':PRESENTATION_VERSION-1})
    assert export_status(tmp_path)['status']=='stale'
    atomic_json(tmp_path/'video/export.json',{'status':'ready','presentation_version':PRESENTATION_VERSION})
    assert export_status(tmp_path)['status']=='ready'
    from b2d_show import video
    fingerprint=video.viewer_fingerprint()
    monkeypatch.setattr(video,'PRESENTATION_VERSION',PRESENTATION_VERSION+1)
    assert video.viewer_fingerprint()!=fingerprint,'协议变化也应使旧离线包失效'


def test_archive_identity_tracks_new_video_and_layout_without_reading_mp4_bytes(environment,monkeypatch):
    from pathlib import Path
    from test_pipeline import record
    from b2d_show.video import archive_source_fingerprint,export_video
    route=record(environment)
    before=archive_source_fingerprint(route.run_dir)
    result=export_video(route.path)
    assert result['status']=='ready',result
    read_bytes=Path.read_bytes
    def bounded_read(path):
        assert path.suffix!='.mp4','缓存身份查询不能读完整视频到内存'
        return read_bytes(path)
    monkeypatch.setattr(Path,'read_bytes',bounded_read)
    first=archive_source_fingerprint(route.run_dir)
    assert first!=before,'新生成的视频应使已有离线包失效'
    result=export_video(route.path,{'include_controls':False})
    assert result['status']=='ready',result
    assert archive_source_fingerprint(route.run_dir)!=first,'视频布局改变后不能复用旧包'
