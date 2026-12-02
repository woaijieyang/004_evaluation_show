'''资源采集必须使用真实 /proc 数据；GPU 仅记录本任务进程详情。'''
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from b2d_show.common import HOME


def module():
    path = HOME/'GPU-CPU-usage-record/monitor.py'
    assert path.is_file(), '缺少独立GPU-CPU-usage-record模块'
    spec = importlib.util.spec_from_file_location('usage_monitor_test', path)
    loaded = importlib.util.module_from_spec(spec); spec.loader.exec_module(loaded)
    return loaded


def test_gpu_totals_and_owned_process_memory_are_distinct():
    m = module()
    xml = '''<nvidia_smi_log><gpu><minor_number>2</minor_number><uuid>GPU-test</uuid>
    <product_name>fixture</product_name><utilization><gpu_util>65 %</gpu_util></utilization>
    <fb_memory_usage><total>49000 MiB</total><used>20000 MiB</used><free>28500 MiB</free><reserved>500 MiB</reserved></fb_memory_usage>
    <processes><process_info><pid>123</pid><type>G</type><used_memory>1000 MiB</used_memory></process_info>
    <process_info><pid>999</pid><type>C</type><used_memory>9000 MiB</used_memory></process_info></processes>
    </gpu></nvidia_smi_log>'''
    result = m.parse_gpu(xml, {123})[0]
    assert result['device_memory_used_mb'] == 20000
    assert result['device_memory_free_mb'] == 28500
    assert result['owned_memory_mb'] == 1000
    assert [p['pid'] for p in result['owned_processes']] == [123]
    assert result['device_util_percent'] == 65


def test_capacity_admission_rejects_low_unknown_and_already_occupied_cards(monkeypatch):
    from types import SimpleNamespace
    m = module()
    monkeypatch.setattr(m.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0, stderr='',
        stdout='0, 12000, 49000, 0\n1, 42000, 49000, 10\n2, N/A, 49000, 0\n3, 30000, 49000, 0\n'))
    cards = m.gpu_capacity(28672, exclude_ids={3})
    assert [card['index'] for card in cards] == [1]
    assert cards[0]['free_mib'] == 42000


def test_owned_gpu_memory_is_unknown_when_one_owned_process_reports_na():
    m=module()
    xml='''<nvidia_smi_log><gpu><minor_number>2</minor_number><processes>
    <process_info><pid>123</pid><used_memory>N/A</used_memory></process_info>
    <process_info><pid>456</pid><used_memory>400 MiB</used_memory></process_info>
    </processes></gpu></nvidia_smi_log>'''
    result=m.parse_gpu(xml,{123,456})[0]
    assert result['owned_processes'][0]['memory_mb'] is None
    assert result['owned_memory_mb'] is None
    assert m.parse_gpu(xml,set())[0]['owned_memory_mb']==0


def test_real_process_cpu_and_memory_can_be_sampled():
    m = module(); sampler = m.Sampler(os.getpid())
    sampler.sample(include_gpu=False)
    start = time.monotonic()
    while time.monotonic()-start < .12:
        sum(range(10000))
    sample = sampler.sample(include_gpu=False)
    assert sample['root_pid'] == os.getpid()
    assert sample['process_cpu_percent'] > 0
    assert sample['process_rss_mb'] > 0
    assert 0 <= sample['host_cpu_percent'] <= 100
    assert os.getpid() in [p['pid'] for p in sample['processes']]


def test_monitor_exits_with_child_and_keeps_history(tmp_path):
    m = module(); child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(1.2)'])
    out = tmp_path/'usage'
    monitor = subprocess.Popen([sys.executable, str(HOME/'GPU-CPU-usage-record/monitor.py'),
                                '--pid', str(child.pid), '--output', str(out), '--interval', '.2', '--no-gpu'])
    try:
        child.wait(timeout=5); monitor.wait(timeout=10)
        assert monitor.returncode == 0
        lines = [json.loads(line) for line in (out/'samples.jsonl').read_text().splitlines()]
        assert len(lines) >= 2
        assert lines[-1]['root_pid'] == child.pid
        assert (out/'latest.json').is_file()
    finally:
        for process in [child, monitor]:
            if process.poll() is None:
                process.terminate(); process.wait()
