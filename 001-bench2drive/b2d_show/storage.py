"""异步路线记录：同一条SQLite帧记录关联位姿、控制、模型输出和原始相机帧号。"""
import io
import json
import os
from pathlib import Path
import queue
import sqlite3
import threading
import time
import uuid

from .common import atomic_json, clean_id, jsonable, now, within

SCHEMA = '''
CREATE TABLE IF NOT EXISTS frames(seq INTEGER PRIMARY KEY, carla_frame INTEGER, sim_time REAL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS by_carla_frame ON frames(carla_frame);
CREATE TABLE IF NOT EXISTS assets(id INTEGER PRIMARY KEY, seq INTEGER, sensor_id TEXT, sensor_frame INTEGER, path TEXT UNIQUE, width INTEGER, height INTEGER, bytes INTEGER);
'''

class RouteRecorder:
    """有界队列；满队列明确记录drop数，绝不阻塞模型等待磁盘/图像编码。"""
    def __init__(self, run_dir, metadata, capture):
        self.run_dir = Path(run_dir).resolve()
        self.route_id = clean_id('route_' + str(metadata.get('route_index', 'unknown')) + '_rep' + str(metadata.get('repetition', 0)) + '_' + str(os.getpid()) + '_' + uuid.uuid4().hex[:6])
        self.path = self.run_dir / 'routes' / self.route_id
        self.path.mkdir(parents=True)
        (self.path / 'images').mkdir()
        self.capture = capture
        self.meta = dict(schema_version=1, route_id=self.route_id, started_at=now(), status='starting', frames_seen=0, frames_written=0,
                         dropped_frames=0, image_bytes=0, image_budget_exceeded=False, writer_error=None, **jsonable(metadata))
        self.meta.setdefault('worker_id',os.environ.get('E2E_SHOW_WORKER_ID'))
        self.queue = queue.Queue(maxsize=int(capture['queue_size']))
        self.closed = False
        self.count = 0
        self.dropped = 0
        self.image_bytes = 0
        self.writer_error = None
        self._write_meta()
        self.worker = threading.Thread(target=self._consume, name='b2d-show-writer', daemon=True)
        self.worker.start()

    def _write_meta(self):
        self.meta.update(frames_seen=self.count,total_actions=self.count, dropped_frames=self.dropped, image_bytes=self.image_bytes, writer_error=self.writer_error)
        atomic_json(self.path / 'route.json', self.meta)

    def update(self, **metadata):
        self.meta.update(jsonable(metadata))
        self._write_meta()

    def submit(self, payload, images=None):
        if self.closed:
            raise RuntimeError('路线已经封存')
        self.count += 1
        item = dict(jsonable(payload), seq=self.count - 1, action_index=self.count,recorded_at=now(), dropped_before=self.dropped)
        try:
            self.queue.put_nowait((item, images or {}))
            return True
        except queue.Full:
            self.dropped += 1
            return False

    def _consume(self):
        conn = None
        try:
            conn = sqlite3.connect(str(self.path / 'frames.sqlite3'))
            # 单写者 +短事务；避免NFS上的WAL共享内存语义差异。
            conn.executescript(SCHEMA)
            conn.execute('PRAGMA journal_mode=DELETE')
            with (self.path / 'telemetry.jsonl').open('a', buffering=1) as trace:
                while True:
                    item = self.queue.get()
                    try:
                        if item is None:
                            return
                        payload, images = item
                        payload['images'] = []
                        for sensor_id, sample in images.items():
                            sensor_frame, rgb = sample
                            if self.image_bytes >= self.capture['max_route_image_mb'] * 1024**2:
                                self.meta['image_budget_exceeded'] = True
                                break
                            from PIL import Image
                            image = Image.fromarray(rgb)
                            from .presentation import is_bev
                            bev = is_bev(sensor_id)
                            limit = self.capture.get('bev_max_width', 1024) if bev else self.capture['max_camera_width']
                            quality = self.capture.get('bev_jpeg_quality', 95) if bev else self.capture['jpeg_quality']
                            image.thumbnail((int(limit), 1080))
                            buffer = io.BytesIO()
                            image.save(buffer, 'JPEG', quality=int(quality), subsampling=0 if bev else 2)
                            content = buffer.getvalue()
                            name = str(payload['seq']).zfill(9) + '_' + str(len(payload['images'])) + '.jpg'
                            rel = 'images/' + name
                            tmp = self.path / ('images/' + name + '.tmp'); tmp.write_bytes(content); os.replace(str(tmp), str(self.path / rel))
                            cursor = conn.execute('INSERT INTO assets(seq,sensor_id,sensor_frame,path,width,height,bytes) VALUES (?,?,?,?,?,?,?)',
                                                  (payload['seq'], sensor_id, sensor_frame, rel, image.width, image.height, len(content)))
                            payload['images'].append(dict(asset_id=cursor.lastrowid, sensor_id=sensor_id, sensor_frame=sensor_frame, width=image.width, height=image.height))
                            self.image_bytes += len(content)
                        text = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
                        conn.execute('INSERT INTO frames VALUES (?,?,?,?)', (payload['seq'], payload.get('carla_frame'), payload.get('sim_time'), text))
                        conn.commit()
                        trace.write(text + '\n')
                        self.meta['frames_written'] += 1
                        self.meta['status'] = 'running'
                        if self.meta['frames_written'] % 10 == 0:
                            self._write_meta()
                    finally:
                        self.queue.task_done()
        except Exception as exc:
            self.writer_error = type(exc).__name__ + ': ' + str(exc)
        finally:
            if conn:
                conn.close()
            self._write_meta()

    def close(self, result=None):
        if self.closed:
            return
        self.closed = True
        # 生命周期结束后才等待落盘，不把编码等待插入推理步。
        deadline = time.monotonic() + 45
        while self.worker.is_alive():
            try:
                self.queue.put(None, timeout=.25)
                break
            except queue.Full:
                if time.monotonic() > deadline:
                    break
        self.worker.join(max(0, deadline - time.monotonic()))
        worker_id = self.meta.get('worker_id')
        marker = self.run_dir/'workers'/str(worker_id)/'interrupt.json'
        interruption = json.loads(marker.read_text()) if worker_id and marker.is_file() else None
        invalid_marker = self.run_dir/'workers'/str(worker_id)/'invalidated.json'
        invalid = json.loads(invalid_marker.read_text()) if worker_id and invalid_marker.is_file() else None
        if invalid:
            self.meta.update(invalidated=True, invalid_reason=invalid.get('reason'))
        if interruption:
            self.meta.update(interrupted=True, interruption=interruption)
        complete = result and result.get('official_result') and not interruption and not invalid
        self.meta.update(ended_at=now(), status='ended' if complete else 'interrupted')
        if self.worker.is_alive():
            self.writer_error = 'Writer drain exceeded 45 seconds; recording incomplete'
        atomic_json(self.path / 'result.json', result or {'status': 'interrupted', 'official_result': None})
        self._write_meta()

def connect_route(path):
    """只读SQLite，读者不创建空数据库，不访问非当前路线文件。"""
    path = Path(path) / 'frames.sqlite3'
    if not path.is_file():
        return None
    conn = sqlite3.connect('file:' + str(path) + '?mode=ro', uri=True, timeout=2)
    conn.row_factory = sqlite3.Row
    return conn
