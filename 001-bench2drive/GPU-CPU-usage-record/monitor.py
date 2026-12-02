'''独立资源记录器：读取本任务进程树和 GPU 统计，不导入模型或控制模拟器。'''
import argparse
import csv
from collections import deque
import datetime
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time
import xml.etree.ElementTree as ET


def number(text):
    '''解析 nvidia-smi 的数值和单位；N/A 保留为 None，不伪造零使用量。'''
    match = re.search(r'[-+]?\d+(?:\.\d+)?', text or '')
    return float(match[0]) if match else None


def gpu_capacity(min_free_mib, exclude_ids=()):
    '''派发前的只读容量查询；查询失败时不返回任何可用卡，不猜测空闲显存。'''
    command = subprocess.run(['nvidia-smi', '--query-gpu=index,memory.free,memory.total,utilization.gpu',
                              '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=15)
    if command.returncode:
        raise RuntimeError(command.stderr.strip())
    devices = []
    for row in csv.reader(command.stdout.splitlines()):
        if len(row) != 4:
            continue
        index = int(row[0]); free, total, util = [number(value) for value in row[1:]]
        if free is not None and free >= min_free_mib and index not in exclude_ids:
            devices.append({'index': index, 'free_mib': free, 'total_mib': total, 'util_percent': util})
    return sorted(devices, key=lambda item: (-item['free_mib'], item['util_percent'] or 0))


def parse_gpu(xml, owned_pids):
    '''设备整体负载与本任务显存分开；不记录其他用户的进程名或命令。'''
    result = []
    for index, gpu in enumerate(ET.fromstring(xml).findall('gpu')):
        processes = []
        for process in gpu.findall('processes/process_info'):
            pid = int(process.findtext('pid', '-1'))
            if pid in owned_pids:
                processes.append({'pid': pid, 'type': process.findtext('type'),
                                  'memory_mb': number(process.findtext('used_memory'))})
        result.append({'index': int(gpu.findtext('minor_number', str(index))),
                       'name': gpu.findtext('product_name'), 'uuid': gpu.findtext('uuid'),
                       'device_util_percent': number(gpu.findtext('utilization/gpu_util')),
                       'device_memory_used_mb': number(gpu.findtext('fb_memory_usage/used')),
                       'device_memory_total_mb': number(gpu.findtext('fb_memory_usage/total')),
                       'device_memory_free_mb': number(gpu.findtext('fb_memory_usage/free')),
                       'device_memory_reserved_mb': number(gpu.findtext('fb_memory_usage/reserved')),
                       # 任一自有进程的显存未知，合计也必须未知；空进程集合才是真实的0。
                       'owned_memory_mb': (sum(p['memory_mb'] for p in processes)
                                           if all(p['memory_mb'] is not None for p in processes) else None),
                       'owned_processes': processes})
    return result


def processes():
    '''/proc stat 中的 utime/stime 单位是时钟 tick，RSS 单位是 page。'''
    result = {}
    for file in Path('/proc').glob('[0-9]*/stat'):
        try:
            raw = file.read_text(); fields = raw.rpartition(')')[2].split()
            pid = int(file.parent.name)
            result[pid] = {'pid': pid, 'ppid': int(fields[1]), 'name': raw.partition('(')[2].rpartition(')')[0],
                           'ticks': int(fields[11])+int(fields[12]), 'start_ticks': fields[19],
                           'rss_mb': int(fields[21])*os.sysconf('SC_PAGE_SIZE')/1024**2}
        except (OSError, ValueError, IndexError):
            continue
    return result


class Sampler:
    '''CPU 以单核 100% 为单位，多核进程可超过 100%；PID 重用由 start_ticks 区分。'''
    def __init__(self, root_pid):
        self.root_pid = root_pid
        self.previous = {}; self.previous_time = time.monotonic(); self.host_previous = None
        self.identity = processes().get(root_pid, {}).get('start_ticks')

    def sample(self, include_gpu=True):
        current = processes(); root = current.get(self.root_pid)
        owned = {self.root_pid} if root and root['start_ticks'] == self.identity else set()
        while True:
            children = {pid for pid, row in current.items() if row['ppid'] in owned}
            expanded = owned | children
            if expanded == owned:
                break
            owned = expanded
        at = time.monotonic(); duration = max(.001, at-self.previous_time)
        rows = []
        for pid in sorted(owned):
            row = dict(current[pid]); last = self.previous.get(pid)
            delta = row['ticks']-last['ticks'] if last and row['start_ticks'] == last['start_ticks'] else 0
            row['cpu_percent'] = max(0, delta)/os.sysconf('SC_CLK_TCK')/duration*100
            rows.append(row)
        self.previous = {r['pid']: r for r in rows}; self.previous_time = at
        fields = [int(v) for v in Path('/proc/stat').read_text().splitlines()[0].split()[1:9]]
        total, idle = sum(fields), fields[3]+fields[4]
        host = None
        if self.host_previous:
            dt, di = total-self.host_previous[0], idle-self.host_previous[1]
            host = 100*(dt-di)/dt if dt > 0 else None
        self.host_previous = (total, idle)
        mem = {line.split(':')[0]: number(line.split(':', 1)[1]) for line in Path('/proc/meminfo').read_text().splitlines()}
        result = {'schema_version': 1, 'recorded_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  'root_pid': self.root_pid, 'root_alive': bool(owned), 'sample_interval_s': duration,
                  'process_cpu_percent': sum(r['cpu_percent'] for r in rows),
                  'process_rss_mb': sum(r['rss_mb'] for r in rows), 'processes': rows,
                  'host_cpu_percent': host, 'host_memory_total_mb': mem['MemTotal']/1024,
                  'host_memory_used_mb': (mem['MemTotal']-mem.get('MemAvailable', mem['MemFree']))/1024,
                  'gpus': [], 'gpu_error': None}
        if include_gpu:
            try:
                command = subprocess.run(['nvidia-smi', '-q', '-x'], capture_output=True, text=True, timeout=5)
                if command.returncode:
                    raise RuntimeError(command.stderr.strip()[:250])
                result['gpus'] = parse_gpu(command.stdout, owned)
            except Exception as exc:
                result['gpu_error'] = type(exc).__name__+': '+str(exc)
        return result


class GPUReader:
    '''GPU查询放在独立线程；驱动查询慢时，CPU采样与测评进程仍正常推进。'''
    def __init__(self, sampler):
        self.sampler = sampler; self.stop = threading.Event(); self.command = None
        self.value = {'gpus': [], 'gpu_error': 'GPU首次采样中', 'gpu_sampled_at': None}
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.is_set():
            try:
                self.command = subprocess.Popen(['nvidia-smi', '-q', '-x'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                output, error = self.command.communicate(timeout=30)
                if self.command.returncode:
                    raise RuntimeError(error.decode(errors='replace')[:250])
                self.value = {'gpus': parse_gpu(output, set(self.sampler.previous)), 'gpu_error': None,
                              'gpu_sampled_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
            except Exception as exc:
                if self.command and self.command.poll() is None:
                    self.command.kill(); self.command.communicate()
                self.value = dict(self.value, gpu_error=type(exc).__name__+': '+str(exc))
            self.stop.wait(5)

    def close(self):
        self.stop.set()
        if self.command and self.command.poll() is None:
            self.command.terminate()
        self.thread.join(5)
        if self.command and self.command.poll() is None:
            self.command.kill(); self.command.wait()


def read_usage(run_dir, limit=180, at=None, worker=None):
    '''跨 GPU worker 归属于同一任务；返回有界历史用于页面绘图和进程查看。'''
    result = []
    for file in sorted(Path(run_dir).glob('workers/*/GPU-CPU-usage-record/samples.jsonl')):
        rows = []
        budget=min(180,limit or 180) if worker is None or file.parent.parent.name==worker else 1
        latest=file.with_name('latest.json')
        if at is None and budget==1 and latest.is_file():
            try:rows=[json.loads(latest.read_text())]
            except ValueError:rows=[]
        else:
            history=[]
            for line in reverse_lines(file):
                try:
                    sample = json.loads(line)
                    if at is None or sample['recorded_at'] <= at:
                        history.append(sample)
                        if len(history)>=budget:break
                except ValueError:
                    continue
            rows=list(reversed(history))
        result.append({'worker_id': file.parent.parent.name, 'samples': rows,
                       'latest': rows[-1] if rows else None})
    return {'workers': result, 'scope': 'device totals include all users; process tree belongs to this worker',
            'cpu_unit': 'single core = 100%', 'rss_unit': 'MiB; sum of RSS may count shared pages repeatedly'}


def reverse_lines(path):
    '''从文件尾按64 KiB块读取完整行，不把整段资源历史放进内存。'''
    with Path(path).open('rb') as stream:
        position=stream.seek(0,2);pending=b''
        while position:
            amount=min(position,65536);position-=amount;stream.seek(position)
            block=stream.read(amount)+pending;parts=block.split(b'\n');pending=parts[0]
            for line in reversed(parts[1:]):
                if line:yield line
        if pending:yield pending


def main():
    parser = argparse.ArgumentParser(description='记录指定进程树的 CPU/RAM 与设备 GPU 信息')
    parser.add_argument('--pid', type=int, required=True); parser.add_argument('--output', required=True)
    parser.add_argument('--interval', type=float, default=2); parser.add_argument('--no-gpu', action='store_true')
    args = parser.parse_args()
    if not .1 <= args.interval <= 60:
        parser.error('interval范围为0.1至60秒')
    output = Path(args.output).resolve(); output.mkdir(parents=True, exist_ok=True)
    stopped = []
    for sig in [signal.SIGTERM, signal.SIGINT]:
        signal.signal(sig, lambda *_: stopped.append(True))
    sampler = Sampler(args.pid)
    gpu = None if args.no_gpu else GPUReader(sampler)
    try:
        with (output/'samples.jsonl').open('a', buffering=1) as stream:
            while not stopped:
                sample = sampler.sample(include_gpu=False)
                if gpu:
                    sample.update(gpu.value)
                text = json.dumps(sample, ensure_ascii=False, allow_nan=False)
                stream.write(text+'\n')
                temporary = output/'latest.json.tmp'; temporary.write_text(text+'\n')
                os.replace(str(temporary), str(output/'latest.json'))
                if not sample['root_alive']:
                    break
                for _ in range(max(1, round(args.interval/.1))):
                    if stopped:
                        break
                    time.sleep(.1)
    finally:
        if gpu:
            gpu.close()


if __name__ == '__main__':
    main()
