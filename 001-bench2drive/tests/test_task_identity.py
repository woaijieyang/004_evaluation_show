'''任务命名、测试/测评分离和跨 GPU 搜索的协议回归。'''
import inspect
import json
import re
import threading
import urllib.request
from pathlib import Path

import pytest
from test_pipeline import environment
from b2d_show.common import create_run
from b2d_show.server import ShowServer


@pytest.mark.parametrize('timeout,gpu', [(-1,None),(float('nan'),None),(float('inf'),None),(float('-inf'),None),(0,-1)])
def test_invalid_run_options_fail_before_preflight_or_side_effects(environment,monkeypatch,timeout,gpu):
    from types import SimpleNamespace
    from b2d_show import cli
    monkeypatch.setattr(cli,'doctor',lambda *_:pytest.fail('非法参数不应启动preflight或服务'))
    args=SimpleNamespace(command=['--','python','official.py'],timeout_seconds=timeout,simulator_gpu=gpu,adapter=None,profile='test_sdk')
    with pytest.raises(ValueError):cli.execute(args,environment)
    assert not list(Path(environment['storage_root']).glob('*/workers/*'))


def test_missing_user_adapter_fails_before_preflight(environment,monkeypatch,tmp_path):
    from types import SimpleNamespace
    from b2d_show import cli
    monkeypatch.setattr(cli,'doctor',lambda *_:pytest.fail('不存在的adapter不应启动服务'))
    args=SimpleNamespace(command=['--','python','official.py'],timeout_seconds=0,simulator_gpu=None,adapter=str(tmp_path/'missing.py'),profile='test_sdk')
    with pytest.raises(FileNotFoundError):cli.execute(args,environment)


@pytest.mark.parametrize('metadata',[[],{'route_id':'caller_override'}])
def test_sdk_invalid_route_metadata_leaves_no_partial_route(environment,monkeypatch,metadata):
    from b2d_show.sdk import EvaluationRecorder
    run,_=create_run(environment,'test_sdk','SDK metadata contract','fixture',[],count=1,kind='test')
    monkeypatch.setenv('E2E_SHOW_RUN_DIR',str(run))
    recorder=EvaluationRecorder()
    with pytest.raises(ValueError):recorder.start_route(metadata)
    assert not list((run/'routes').glob('*'))


@pytest.mark.parametrize('vl',[{'gate':{'score':2.0}},{'language_generated':'false'},{'unknown_field':'value'},
                             {'pipeline':{'nodes':[None]}},{'pipeline':{'edges':[None]}},{'reasoning_nodes':[None]},False,{1:'invalid key'}])
def test_sdk_frame_vl_uses_the_same_contract_as_public_messages(environment,monkeypatch,vl):
    from b2d_show.sdk import EvaluationRecorder
    run,_=create_run(environment,'test_sdk','SDK VL contract','fixture',[],count=1,kind='test')
    monkeypatch.setenv('E2E_SHOW_RUN_DIR',str(run))
    recorder=EvaluationRecorder();recorder.start_route({'route_index':1})
    try:
        with pytest.raises(ValueError):recorder.record({'carla_frame':1,'sim_time':.05,'vl':vl})
        assert recorder.route.count==0,'错误公开消息不能占用动作序号或进入后台写入'
    finally:recorder.close()


def test_unexpected_post_failure_returns_json_instead_of_disconnecting(environment,monkeypatch):
    import urllib.error
    import b2d_show.server as api
    server=ShowServer(environment)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    base='http://127.0.0.1:'+str(server.server_address[1])
    def fail_policy(_value):raise RuntimeError('test storage failure')
    monkeypatch.setattr(api,'normalize_retention',fail_policy)
    request=urllib.request.Request(base+'/api/policy',data=b'{}',headers={'Content-Type':'application/json','Origin':base},method='POST')
    try:
        with pytest.raises(urllib.error.HTTPError) as error:urllib.request.urlopen(request,timeout=3)
        assert error.value.code==500
        assert json.loads(error.value.read())['error']=='RuntimeError: test storage failure'
    finally:
        server.shutdown();server.server_close();server.exports.shutdown();thread.join()


def test_incomplete_planned_task_cannot_be_exported_as_whole_task(environment):
    from test_pipeline import record
    from b2d_show.common import atomic_json
    from b2d_show.video import export_task_archive
    route = record(environment)
    path = route.run_dir/'run.json'
    data = json.loads(path.read_text()); data['expected_routes'] = 10; atomic_json(path, data)
    result = export_task_archive(route.run_dir)
    assert result['status'] == 'error', '只有1条结果时不能封存声称完整的10条任务'
    assert not (route.run_dir/'exports/task-replay.zip').exists()


@pytest.mark.parametrize('entry,message,expected',[
    ('Finished','',1),
    ('Finished','Agent crashed',0),
    ('Crashed','Simulation crashed',0),
    ('Rejected',"Agent's sensors were invalid",0),
])
def test_driving_failure_is_distinct_from_infrastructure_failure(environment,entry,message,expected):
    from b2d_show.storage import RouteRecorder,completed_routes
    from b2d_show.common import create_run
    run,_=create_run(environment,'test_sdk','terminal state','fixture',[],count=1,kind='test')
    recorder=RouteRecorder(run,{'route_index':0},environment['capture'])
    recorder.submit({'carla_frame':10,'sim_time':.5})
    recorder.close({'entry_status':entry,'crash_message':message,
                    'official_result':{'status':'Failed - Agent got blocked'}})
    assert len(completed_routes(run))==expected


def test_interrupted_official_score_is_not_a_complete_route(environment, monkeypatch):
    from b2d_show.storage import RouteRecorder
    from b2d_show.common import atomic_json
    from b2d_show.server import run_info
    monkeypatch.setenv('E2E_SHOW_WORKER_ID', 'interrupted_worker')
    run = Path(environment['storage_root'])/'run_a'
    data = json.loads((run/'run.json').read_text()); data['expected_routes'] = 1; atomic_json(run/'run.json', data)
    rec = RouteRecorder(run, {'route_index': 1}, environment['capture'])
    rec.submit({'carla_frame': 10, 'sim_time': .1})
    atomic_json(run/'workers/interrupted_worker/interrupt.json', {'reason': 'test controlled interruption'})
    rec.close({'official_result': {'status': 'Failed', 'scores': {'score_route': 2}}})
    meta = json.loads((rec.path/'route.json').read_text())
    assert meta['status'] == 'interrupted'
    assert json.loads((rec.path/'result.json').read_text())['official_result']['scores']['score_route'] == 2
    assert run_info(run)['finished_routes'] == 0


def test_repeated_logical_route_does_not_replace_another_planned_route(environment):
    from test_pipeline import record
    from b2d_show.common import atomic_json
    from b2d_show.server import run_info
    first = record(environment); repeated = record(environment)
    data = json.loads((first.run_dir/'run.json').read_text()); data['expected_routes'] = 2
    atomic_json(first.run_dir/'run.json', data)
    assert run_info(first.run_dir)['finished_routes'] == 1
    assert run_info(first.run_dir)['task_complete'] is False
    repeated.update(route_name='Another logical route')
    assert run_info(first.run_dir)['finished_routes'] == 2
    assert run_info(first.run_dir)['task_complete'] is True


def test_worker_invalidation_survives_raw_route_metadata_writeback(environment):
    from test_pipeline import record
    from b2d_show.common import atomic_json
    from b2d_show.server import route_summary, run_info
    rec = record(environment); rec.update(worker_id='invalid_worker')
    atomic_json(rec.run_dir/'workers/invalid_worker/invalidated.json', {'reason':'protocol fixture collision'})
    meta = route_summary(rec.path)
    assert meta['invalidated'] and meta['status'] == 'invalid'
    assert meta['n'] == 3 and meta['result']['official_result']['status'] == 'TEST_FIXTURE'
    assert run_info(rec.run_dir)['finished_routes'] == 0


def test_crashed_worker_does_not_leave_route_falsely_running(environment):
    from test_pipeline import record
    from b2d_show.common import atomic_json
    from b2d_show.server import route_summary, run_info
    complete = record(environment); complete.update(worker_id='crashed_worker')
    interrupted = record(environment); interrupted.update(worker_id='crashed_worker', status='running')
    atomic_json(complete.run_dir/'workers/crashed_worker/worker.json',
                {'worker_id':'crashed_worker','status':'error','exit_code':137})
    assert route_summary(interrupted.path)['status'] == 'interrupted'
    assert route_summary(complete.path)['status'] == 'ended'
    assert run_info(complete.run_dir)['finished_routes'] == 1


def test_task_name_contains_time_model_dataset_count(environment):
    assert 'dataset' in inspect.signature(create_run).parameters, '缺少数据名称和任务数量字段'
    path, data = create_run(environment, 'bench2drive_0915', '验收', 'TCP', [],
                            dataset='Bench2Drive_val', count=10, kind='evaluation')
    assert re.fullmatch(r'\d{8}_\d{6}-TCP-Bench2Drive_val-10(?:-[a-f0-9]+)?', path.name)
    assert data['expected_routes'] == 10 and data['kind'] == 'evaluation'
    assert data['dataset'] == 'Bench2Drive_val' and data['display_name'] == path.name
    with pytest.raises(ValueError):
        create_run(environment, 'bench2drive_0915', '混入其他数据', 'TCP', [], task_id=path.name,
                   dataset='Bench2Drive_other', count=10, kind='evaluation')


def test_search_finds_grouped_task_not_gpu_worker(environment):
    assert 'dataset' in inspect.signature(create_run).parameters, '未建立统一任务身份'
    first, _ = create_run(environment, 'bench2drive_0915', '测评组', 'VAD', [],
                          dataset='Bench2Drive_val', count=10, kind='evaluation')
    again, _ = create_run(environment, 'bench2drive_0915', '同组另一GPU', 'VAD', [],
                          task_id=first.name, dataset='Bench2Drive_val', count=10, kind='evaluation')
    assert first == again
    create_run(environment, 'bench2drive_0915', '诊断', 'TCP', [],
               dataset='Bench2Drive_val', count=1, kind='test')
    server = ShowServer(environment); thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        url = 'http://127.0.0.1:'+str(server.server_address[1])
        with urllib.request.urlopen(url+'/api/runs?q=VAD%20Bench2Drive_val%2010&kind=evaluation') as response:
            rows = json.load(response)['runs']
        assert len(rows) == 1 and rows[0]['run_id'] == first.name
        with urllib.request.urlopen(url+'/api/runs?kind=test') as response:
            rows = json.load(response)['runs']
        assert len(rows) == 1 and rows[0]['kind'] == 'test'
    finally:
        server.shutdown(); server.server_close(); server.exports.shutdown(); thread.join()
