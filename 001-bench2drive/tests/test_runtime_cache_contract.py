'''运行阶段和额外媒体缓存的边界；使用独立临时任务，不操作正式测评。'''
import json
from pathlib import Path
import pytest
from b2d_show import integration
from b2d_show.common import atomic_json, checked_cache_directory
from b2d_show.sdk import publish_status, register_cache_directory
from b2d_show.storage import registered_caches, runtime_progress


def test_progress_is_bounded_latest_state_and_contains_no_arbitrary_fields(tmp_path, monkeypatch):
    monkeypatch.setenv('E2E_SHOW_RUN_DIR', str(tmp_path))
    monkeypatch.setenv('E2E_SHOW_WORKER_ID', 'worker_a')
    monkeypatch.setattr(integration, 'STATE', {'recorder': None})
    atomic_json(tmp_path/'workers/worker_a/worker.json', {'pid': 0, 'start_ticks': '', 'status': 'running'})
    assert publish_status('vlm_question', question_id=47, source_frame=15, clock_domain='benchmark_frame')
    assert publish_status('recording', status='ready', detail='继续仿真')
    file=tmp_path/'workers/worker_a/progress.json'
    assert file.stat().st_size<=8192
    value=json.loads(file.read_text());value['unrelated']='must not expose';atomic_json(file,value)
    rows=runtime_progress(tmp_path)
    assert rows[0]['progress']['stage']=='recording'
    assert 'unrelated' not in rows[0]['progress']
    assert rows[0]['process_alive'] is False
    with pytest.raises(ValueError):publish_status('vlm_question', detail='超'*2049)
    with pytest.raises(ValueError):publish_status('vlm_question', question_id=True)
    assert json.loads(file.read_text())['stage']=='recording'


def test_malformed_progress_timestamp_does_not_break_polling(tmp_path):
    directory=tmp_path/'workers/worker_a'
    atomic_json(directory/'worker.json', {'pid': 0, 'start_ticks': ''})
    for value in [123, 'not-a-time', '2026-12-02T12:00:00']:
        atomic_json(directory/'progress.json', {'stage':'waiting','published_at':value})
        assert runtime_progress(tmp_path)[0]['seconds_since_update'] is None
    (directory/'progress.json').write_text('x'*8193)
    assert runtime_progress(tmp_path)[0]['progress']=={}


def test_registered_media_is_typed_idempotent_and_rechecked(tmp_path, monkeypatch):
    monkeypatch.setenv('E2E_SHOW_RUN_DIR',str(tmp_path))
    media=tmp_path/'benchmark_native/cameras/front';media.mkdir(parents=True)
    (media/'00001.jpg').write_bytes(b'protocol boundary fixture')
    first=register_cache_directory('benchmark_native/cameras','images')
    assert register_cache_directory('benchmark_native/cameras','images')==first
    assert registered_caches(tmp_path)==[media.parent]
    with pytest.raises(ValueError):register_cache_directory('benchmark_native/cameras/front','images')
    with pytest.raises(ValueError):register_cache_directory('benchmark_native','images')
    (media/'ground_truth.json').write_text('{}')
    with pytest.raises(ValueError):registered_caches(tmp_path)
    assert (media/'00001.jpg').exists(), '不合法清单不得导致删除'


@pytest.mark.parametrize('relative', ['../outside','routes','exports','workers','engine_cache'])
def test_reserved_or_external_cache_is_rejected(tmp_path, relative):
    with pytest.raises((ValueError,FileNotFoundError)):
        checked_cache_directory(tmp_path,relative,'images')


def test_symlink_at_any_cache_path_level_is_rejected(tmp_path):
    real=tmp_path/'actual';real.mkdir();(real/'images').mkdir()
    (tmp_path/'alias').symlink_to(real,target_is_directory=True)
    with pytest.raises(ValueError):checked_cache_directory(tmp_path,'alias/images','images')
    (real/'images/link.jpg').symlink_to(tmp_path/'unrelated.jpg')
    with pytest.raises(ValueError):checked_cache_directory(tmp_path,'actual/images','images')


def test_multiple_observers_preserve_call_count_and_return_identity(monkeypatch):
    import types
    module=types.ModuleType('protocol_fixture_hooks');events=[];result=object()
    class Worker:
        def infer(self, number):
            events.append(('original',number));return result
    module.Worker=Worker
    def before(_,args,kwargs):events.append(('before',args[0]))
    def extract(_,output):
        assert output is result
        events.append(('after',None))
    hooks=[{'module':module.__name__,'class':'Worker','method':'infer','before':before,'extract':extract},
           {'module':module.__name__,'class':'Worker','method':'infer','extract':extract}]
    monkeypatch.setattr(integration,'RUN',{'profile':{}})
    monkeypatch.setattr(integration,'STATE',{'active':True})
    monkeypatch.setattr(integration,'ADAPTER_HOOKS',hooks)
    integration.patch_module(module);integration.patch_module(module)
    assert Worker().infer(7) is result
    assert events==[('before',7),('original',7),('after',None),('after',None)]


def test_task_size_metadata_cache_is_bounded(tmp_path,monkeypatch):
    from b2d_show import storage
    monkeypatch.setattr(storage,'SIZE_CACHE',{})
    for index in range(270):
        directory=tmp_path/str(index);directory.mkdir()
        (directory/'small.txt').write_bytes(b'123')
        assert storage.storage_bytes(directory)==3
    assert len(storage.SIZE_CACHE)==256
    assert str(tmp_path/'0') not in storage.SIZE_CACHE


def test_capacity_refresh_keeps_last_value_and_bounds_cross_task_scans(tmp_path, monkeypatch):
    import threading
    import time
    from b2d_show import storage
    first, second = tmp_path/'first', tmp_path/'second'
    first.mkdir(); second.mkdir(); (first/'small.txt').write_bytes(b'12345')
    cache = {str(first): (time.monotonic()-16, 3)}
    monkeypatch.setattr(storage, 'SIZE_CACHE', cache)
    monkeypatch.setattr(storage, 'SIZE_REFRESH_SLOT', threading.BoundedSemaphore(1))
    entered, release = threading.Event(), threading.Event()
    original = Path.rglob
    scans = []
    def slow_media(path, pattern):
        scans.append(path)
        if path == first:
            entered.set(); release.wait(2)
        return original(path, pattern)
    monkeypatch.setattr(Path, 'rglob', slow_media)
    try:
        assert storage.capacity_snapshot(first) == 3
        assert entered.wait(1)
        for _ in range(20):
            assert storage.capacity_snapshot(first) == 3
            assert storage.capacity_snapshot(second) is None
        assert scans == [first], '服务繁忙时不能为其他任务累积扫描线程'
    finally:
        release.set()
    deadline = time.monotonic()+2
    while cache[str(first)][1] != 5 and time.monotonic() < deadline:
        time.sleep(.01)
    assert storage.capacity_snapshot(first) == 5
    assert storage.storage_bytes(second) == 0, '实际空目录应为0，不能与未知混淆'


def test_capacity_scan_failure_releases_slot_for_retry(tmp_path, monkeypatch, caplog):
    import threading
    import time
    from b2d_show import storage
    monkeypatch.setattr(storage, 'SIZE_CACHE', {})
    monkeypatch.setattr(storage, 'SIZE_REFRESH_SLOT', threading.BoundedSemaphore(1))
    original = Path.rglob
    attempts = []
    def transient_media_error(path, pattern):
        attempts.append(path)
        if len(attempts) == 1:raise OSError('isolated transient media fixture')
        return original(path, pattern)
    monkeypatch.setattr(Path, 'rglob', transient_media_error)
    assert storage.capacity_snapshot(tmp_path) is None
    deadline = time.monotonic()+2
    while str(tmp_path) not in storage.SIZE_CACHE and time.monotonic() < deadline:
        storage.capacity_snapshot(tmp_path); time.sleep(.01)
    assert storage.capacity_snapshot(tmp_path) == 0
    assert len(attempts) == 2
    assert '任务容量扫描失败' in caplog.text
