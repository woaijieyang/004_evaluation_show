'''资源边界回归；全部使用独立合成协议数据，不计入模型测评。'''
import json
import threading
import tracemalloc
import zipfile

import numpy as np
import pytest

from b2d_show.common import atomic_json, normalize_retention
from b2d_show.storage import RouteRecorder, connect_route, recording_snapshot
from b2d_show.cli import cleanup
from test_pipeline import environment, record


def test_capture_byte_budget_counts_waiting_and_encoding_frames(environment,monkeypatch):
    gate=threading.Event();consume=RouteRecorder._consume
    monkeypatch.setattr(RouteRecorder,'_consume',lambda self:(gate.wait(5),consume(self)))
    capture=dict(environment['capture'],max_queue_mb=8,max_frame_mb=8,max_camera_width=1920)
    recorder=RouteRecorder(environment['storage_root']+'/run_a',{'route_index':9},capture)
    image=np.zeros((1080,1920,3),np.uint8)
    try:
        assert recorder.submit({'carla_frame':1,'sim_time':0},{'front':(1,image)})
        assert not recorder.submit({'carla_frame':2,'sim_time':.05},{'front':(2,image)})
        assert recorder.queue.qsize()==1<recorder.queue.maxsize
        assert 0<recorder.peak_pending_bytes<=8*1024**2
    finally:gate.set();recorder.close()
    assert recorder.pending_bytes==0 and recorder.dropped==1


def test_oversized_input_is_reduced_before_it_becomes_a_queue_snapshot(environment):
    source=np.zeros((2160,3840,3),np.uint8)
    _,images=recording_snapshot({'carla_frame':1,'sim_time':0},{'front':(1,source)},environment['capture'])
    copy=images['front'][1]
    assert copy.shape==(576,1024,3) and not np.shares_memory(copy,source)
    with pytest.raises(ValueError,match='无效JSON'):
        recording_snapshot({'carla_frame':1,'sim_time':0,'large':'x'*(2*1024**2)})


def test_only_selected_cache_type_expires_without_destroying_images(environment):
    route=record(environment);video=route.path/'video';video.mkdir();(video/'replay.mp4').write_bytes(b'fixture')
    export=route.run_dir/'exports';export.mkdir();(export/'task-replay.zip').write_bytes(b'fixture')
    environment['retention']={'keep_latest_tasks':0,'ttl_hours':0,'data_types':['video']}
    result=cleanup(environment,True)
    assert result['runs'][0]['data_types']==['video']
    assert not video.exists() and (export/'task-replay.zip').exists() and (route.path/'images').exists()
    assert not json.loads((route.path/'route.json').read_text()).get('cache_expired_at')
    assert (route.path/'frames.sqlite3').exists() and (route.path/'telemetry.jsonl').exists()


def test_capacity_pressure_and_archive_only_task_protection(environment):
    route=record(environment);export=route.run_dir/'exports';export.mkdir()
    # sparse文件只测试容量策略，不真实写入GiB测试垃圾。
    with (export/'task-replay.zip').open('wb') as stream:stream.truncate(2*1024**3)
    environment['retention']={'keep_latest_tasks':1,'ttl_hours':None,'data_types':['archive'],'max_cache_gb':1}
    assert cleanup(environment)['over_budget'] is True
    assert not cleanup(environment,True)['runs']
    environment['retention']['keep_latest_tasks']=0
    result=cleanup(environment,True)
    assert result['runs'][0]['reason']=='capacity_pressure' and not result['over_budget']
    assert (route.path/'images').exists()
    with pytest.raises(ValueError):normalize_retention({'data_types':['frames']})
    with pytest.raises(ValueError):normalize_retention({'max_cache_gb':0})


@pytest.mark.parametrize('question', [
    'x' * (300 * 1024),
    '问' * (100 * 1024),
], ids=['ascii', 'unicode'])
def test_offline_chunk_budget_counts_resolved_language(environment, question):
    '''小引用还原成大问答后仍需分块，不能把整段文本堆进单个data.js。'''
    import sqlite3
    from b2d_show.video import export_task_archive
    route = record(environment)
    decision = {'event_id': 'large_public_decision_fixture',
                'question': question, 'answer': '独立协议测试'}
    count = 32
    with sqlite3.connect(route.path/'frames.sqlite3') as conn:
        conn.execute('DELETE FROM frames')
        conn.execute('INSERT INTO decisions VALUES(?,?,?)',
                     (decision['event_id'], 100, json.dumps(decision, ensure_ascii=False)))
        for seq in range(count):
            frame = {'seq': seq, 'action_index': seq+1, 'carla_frame': 100+seq,
                     'sim_time': seq*.05, 'pose': {'xyz': [seq*.01, 0, 0], 'yaw': 0},
                     'vl_reference': {'event_id': decision['event_id']}}
            conn.execute('INSERT INTO frames VALUES(?,?,?,?)',
                         (seq, 100+seq, seq*.05, json.dumps(frame)))
    meta = json.loads((route.path/'route.json').read_text())
    meta.update(total_actions=count, frames_seen=count, frames_written=count)
    atomic_json(route.path/'route.json', meta)
    result = export_task_archive(route.run_dir)
    assert result['status'] == 'ready', result
    with zipfile.ZipFile(route.run_dir/'exports/task-replay.zip') as archive:
        def read_data(name):
            text = archive.read(name).decode()
            return json.loads(text.split('=', 1)[1].strip().rstrip(';'))
        data = read_data('routes/'+route.route_id+'/data.js')
        blocks = [read_data(chunk['path']) for chunk in data.get('chunks', [])] or [data]
        sizes = [len(json.dumps(block['frames'], ensure_ascii=True).encode()) for block in blocks]
        assert max(sizes) <= 4*1024**2+8192, ('引用还原后动作JSON超过约4MiB', sizes)
        assert sum(len(block['frames']) for block in blocks) == count
        assert all(frame['vl']['question'] == decision['question']
                   for block in blocks for frame in block['frames'])
        print(json.dumps({'fixture_actions': count, 'resolved_chunk_json_sizes': sizes}))


def test_long_route_export_uses_chunks_and_streaming_memory(environment):
    from b2d_show.video import export_video,export_task_archive
    route=record(environment);conn=connect_route(route.path);conn.close()
    import sqlite3
    conn=sqlite3.connect(route.path/'frames.sqlite3')
    conn.execute('DELETE FROM frames')
    count=12000
    for i in range(count):
        payload={'seq':i,'action_index':i+1,'carla_frame':i,'sim_time':i/(count-1),
                 'pose':{'xyz':[i*.01,0,0],'yaw':0},'fixture':'x'*4096}
        conn.execute('INSERT INTO frames VALUES(?,?,?,?)',(i,i,payload['sim_time'],json.dumps(payload)))
    conn.commit();conn.close()
    meta=json.loads((route.path/'route.json').read_text());meta.update(total_actions=count,frames_written=count);atomic_json(route.path/'route.json',meta)
    tracemalloc.start()
    try:
        video=export_video(route.path,{'include_world_map':True})
        assert video['status']=='ready',video
        assert video['frames']==11 and video['duration_seconds']==1.1
        _,video_peak=tracemalloc.get_traced_memory();tracemalloc.reset_peak()
        result=export_task_archive(route.run_dir)
        assert result['status']=='ready',result
        _,archive_peak=tracemalloc.get_traced_memory()
    finally:tracemalloc.stop()
    assert video_peak<40*1024**2 and archive_peak<40*1024**2,(video_peak,archive_peak)
    print(json.dumps({'fixture_actions':count,'video_python_peak_bytes':video_peak,'archive_python_peak_bytes':archive_peak,'mp4_frames':video['frames']}))
    with zipfile.ZipFile(route.run_dir/'exports/task-replay.zip') as archive:
        text=archive.read('routes/'+route.route_id+'/data.js').decode()
        data=json.loads(text.split('=',1)[1].strip().rstrip(';'))
        assert not data['frames'] and len(data['chunks'])==48
        assert data['chunks'][0]['first']==0 and data['chunks'][-1]['last']==count-1
        rows=[]
        for chunk in data['chunks']:
            text=archive.read(chunk['path']).decode();body=json.loads(text.split('=',1)[1].strip().rstrip(';'))
            assert len(body['frames'])<=250
            assert any(a['sensor_id']=='front' for a in body['assets'])
            rows.extend(f['seq'] for f in body['frames'])
        assert rows==list(range(count))


def test_compressed_summary_and_concurrent_connection_budget(environment):
    import gzip
    import socket
    import urllib.request
    from b2d_show.server import ShowServer
    route=record(environment);server=ShowServer(environment)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    base='http://127.0.0.1:'+str(server.server_address[1]);sockets=[]
    try:
        request=urllib.request.Request(base+'/api/runs/run_a/routes',headers={'Accept-Encoding':'gzip'})
        with urllib.request.urlopen(request) as response:
            body=response.read()
            if response.headers.get('Content-Encoding')=='gzip':body=gzip.decompress(body)
            assert json.loads(body)['routes'][0]['total_actions']==3
        with urllib.request.urlopen(base+'/api/runs/run_a/routes/'+route.route_id+'/frames?summary=1') as response:
            data=json.load(response)
        assert len(data['frames'])==3 and set(data['frames'][0])<=set(['seq','carla_frame','sim_time','action_index','pose','control','recorded_at'])
        # 饱和时必须快速返回结构化503，不能创建无限线程。
        for _ in range(16):sockets.append(socket.create_connection(server.server_address,timeout=2))
        import time
        deadline=time.monotonic()+3
        while server.clients._value and time.monotonic()<deadline:time.sleep(.01)
        extra=socket.create_connection(server.server_address,timeout=2)
        extra.sendall(b'GET /api/health HTTP/1.1\r\nHost: localhost\r\n\r\n')
        assert b'503 Service Unavailable' in extra.recv(4096);extra.close()
    finally:
        for stream in sockets:stream.close()
        server.shutdown();server.server_close();server.exports.shutdown();thread.join()


def test_resource_tail_reads_match_original_history_and_timestamp(environment):
    import importlib.util
    from b2d_show.common import HOME
    spec=importlib.util.spec_from_file_location('memory_usage_test',HOME/'GPU-CPU-usage-record/monitor.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    root=__import__('pathlib').Path(environment['storage_root'])/'run_a'
    folder=root/'workers/w/GPU-CPU-usage-record';folder.mkdir(parents=True)
    samples=[{'recorded_at':str(i).zfill(6),'processes':['x'*800]} for i in range(1000)]
    (folder/'samples.jsonl').write_text('\n'.join(json.dumps(s) for s in samples)+'\n')
    atomic_json(folder/'latest.json',samples[-1])
    assert module.read_usage(root,1)['workers'][0]['samples']==samples[-1:]
    assert module.read_usage(root,180,at='000500')['workers'][0]['samples']==samples[321:501]
    assert module.read_usage(root,180,at='000000')['workers'][0]['samples']==samples[:1]


def test_export_memory_pressure_preserves_sources_and_previous_output(environment,monkeypatch):
    from b2d_show import video
    route=record(environment);folder=route.path/'video';folder.mkdir();(folder/'replay.mp4').write_bytes(b'previous output')
    monkeypatch.setattr(video,'resident_mb',lambda *args:1024)
    result=video.export_video(route.path,limits={'process_rss_mb':256})
    assert result['status']=='error' and 'MemoryError' in result['error']
    assert (folder/'replay.mp4').read_bytes()==b'previous output'
    assert not (folder/'replay.partial.mp4').exists() and (route.path/'frames.sqlite3').exists()
    result=video.export_task_archive(route.run_dir,limits={'process_rss_mb':256})
    assert result['status']=='error' and not (route.run_dir/'exports/task-replay.partial.zip').exists()
