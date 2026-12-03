"""记录模块：输入校验、路线生命周期、异步写入及任务/路线的只读查询。"""
import io
import json
import os
from pathlib import Path
import queue
import sqlite3
import threading
import time
import uuid
from functools import lru_cache

from .common import HOME, atomic_json, clean_id, jsonable, now, within, task_workers, process_alive

SCHEMA = '''
CREATE TABLE IF NOT EXISTS frames(seq INTEGER PRIMARY KEY, carla_frame INTEGER, sim_time REAL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS by_carla_frame ON frames(carla_frame);
CREATE TABLE IF NOT EXISTS assets(id INTEGER PRIMARY KEY, seq INTEGER, sensor_id TEXT, sensor_frame INTEGER, path TEXT UNIQUE, width INTEGER, height INTEGER, bytes INTEGER);
CREATE TABLE IF NOT EXISTS decisions(event_id TEXT PRIMARY KEY, carla_frame INTEGER, payload TEXT NOT NULL);
'''

def recording_snapshot(payload, images=None, capture=None, copy_images=True):
    '''在进入队列前建立独立帧与RGB快照；错误输入不会污染后台写入线程。

    frame为JSON对象，carla_frame=int、sim_time=有限秒数。
    images为sensor_id→(源frame, uint8 RGB(H,W,3))；图像不能晚于当前动作。
    '''
    import math
    import numbers
    import numpy as np
    if not isinstance(payload,dict):raise ValueError('frame必须为dict')
    frame=jsonable(payload)
    if type(frame.get('carla_frame')) is not int or frame['carla_frame']<0:
        raise ValueError('carla_frame必须为非负整数，不能用bool代替')
    def finite(value):
        return type(value) in [int,float] and math.isfinite(value)
    def vector(value,name,nonnegative=False):
        '''检查米制三维向量；半尺寸不能为负，错误在产生动作序号前报告。'''
        if not isinstance(value,list) or len(value)!=3 or not all(finite(v) for v in value):
            raise ValueError(name+'必须为有限数值列表，shape=(3,)')
        if nonnegative and any(v<0 for v in value):raise ValueError(name+'不能为负数')
    if not finite(frame.get('sim_time')):raise ValueError('sim_time必须为有限数值')
    pose=frame.get('pose')
    if pose is not None:
        if not isinstance(pose,dict) or not isinstance(pose.get('xyz'),list) or len(pose['xyz'])!=3 or not all(finite(v) for v in pose['xyz']):
            raise ValueError('pose.xyz必须为有限数值列表，shape=(3,)')
        if not finite(pose.get('yaw')):raise ValueError('pose.yaw必须为有限角度')
    control=frame.get('control')
    if control is not None:
        if not isinstance(control,dict):raise ValueError('control必须为dict')
        for key in ['throttle','brake','steer']:
            if key in control and not finite(control[key]):raise ValueError('control.'+key+'必须为有限数值')
    for field in ['actors','traffic_lights']:
        rows=frame.get(field)
        if rows is None:continue
        if not isinstance(rows,list):raise ValueError(field+'必须为list[dict]')
        for index,row in enumerate(rows):
            name=field+'['+str(index)+']'
            if not isinstance(row,dict):raise ValueError(name+'必须为dict')
            vector(row.get('xyz'),name+'.xyz')
            if field=='actors':
                if 'yaw' in row and not finite(row['yaw']):raise ValueError(name+'.yaw必须为有限角度')
                if 'type' in row and not isinstance(row['type'],str):raise ValueError(name+'.type必须为字符串')
                if row.get('extent') is not None:vector(row['extent'],name+'.extent',nonnegative=True)
            elif not isinstance(row.get('state'),str):raise ValueError(name+'.state必须为字符串')
    if frame.get('velocity') is not None:vector(frame['velocity'],'velocity')
    if frame.get('speed_mps') is not None and (not finite(frame['speed_mps']) or frame['speed_mps']<0):
        raise ValueError('speed_mps必须为有限非负车速')
    box=frame.get('ego_box')
    if box is not None:
        if not isinstance(box,dict) or not isinstance(box.get('vertices'),list) or len(box['vertices'])!=8:
            raise ValueError('ego_box.vertices必须为有限数值列表，shape=(8,3)')
        for vertex in box['vertices']:vector(vertex,'ego_box.vertices中的顶点')
    signal=frame.get('ego_traffic_light')
    if signal is not None and (
        not isinstance(signal,dict) or type(signal.get('at_light')) is not bool
        or not isinstance(signal.get('state'),str)
    ):
        raise ValueError('ego_traffic_light需要bool at_light和字符串state')
    sensor_frames=frame.get('sensor_frames')
    if sensor_frames is not None and (
        not isinstance(sensor_frames,dict)
        or any(type(v) is not int or v<0 for v in sensor_frames.values())
    ):
        raise ValueError('sensor_frames必须为sensor ID到非负整数源帧号的dict')
    criteria=frame.get('criteria')
    if criteria is not None:
        if not isinstance(criteria,list):raise ValueError('criteria必须为list[dict]')
        for criterion in criteria:
            if not isinstance(criterion,dict):raise ValueError('criteria每项必须为dict')
            for key in ['name','status']:
                if key in criterion and not isinstance(criterion[key],str):raise ValueError('criterion.'+key+'必须为字符串')
            events=criterion.get('events',[])
            if not isinstance(events,list) or any(
                not isinstance(e,dict) or not all(isinstance(e.get(k),str) for k in ['type','message'])
                for e in events
            ):
                raise ValueError('criterion.events必须为含字符串type/message的dict列表')
    try:
        # 大型特征应由模型侧保存为独立产物，不能塞进每个动作的JSON。
        size=0
        for part in json.JSONEncoder(ensure_ascii=False,allow_nan=False).iterencode(frame):
            size+=len(part.encode('utf-8'))
            if size>2*1024**2:raise ValueError('单帧JSON超过2 MiB')
    except (ValueError,TypeError) as exc:raise ValueError('frame包含无效JSON数值或结构') from exc
    if images is not None and not isinstance(images,dict):raise ValueError('images必须为dict')
    snapshot={}
    if len(images or {})>(capture or {}).get('max_cameras',8)+1:
        raise ValueError('相机数量超过max_cameras加1个独立BEV观察相机')
    for sensor_id,sample in (images or {}).items():
        if not isinstance(sensor_id,str) or not sensor_id:raise ValueError('sensor_id必须为非空字符串')
        if not isinstance(sample,(tuple,list)) or len(sample)!=2:raise ValueError('图像样本必须为(sensor_frame, RGB)')
        source,rgb=sample
        if isinstance(source,bool) or not isinstance(source,numbers.Integral) or not 0<=source<=frame['carla_frame']:
            raise ValueError('sensor_frame必须为不晚于动作的非负整数')
        if not isinstance(rgb,np.ndarray) or rgb.dtype!=np.uint8 or rgb.ndim!=3 or rgb.shape[2]!=3 or not all(rgb.shape[:2]):
            raise ValueError('图像必须为uint8 RGB，shape=(H,W,3)')
        if not copy_images:continue
        # 调用者返回后可立即复用原始buffer；后台只持有此独立副本。
        if capture:
            from PIL import Image
            # 先缩放，再复制。8K原图不会作为队列常驻副本排队。
            limit=max(capture['max_camera_width'],capture.get('bev_max_width',1024))
            h,w=rgb.shape[:2];scale=min(1,limit/w,1080/h)
            if scale<1:
                image=Image.fromarray(rgb).resize((max(1,int(w*scale)),max(1,int(h*scale))))
                rgb=np.asarray(image)
        snapshot[sensor_id]=(int(source),rgb.copy(order='C'))
    return frame,snapshot


class RouteRecorder:
    """有界队列；满队列明确记录drop数，绝不阻塞模型等待磁盘/图像编码。"""
    def __init__(self, run_dir, metadata, capture):
        if not isinstance(metadata,dict):raise ValueError('路线metadata必须为dict')
        managed={'schema_version','route_id','started_at','status','frames_seen','frames_written',
                 'dropped_frames','image_bytes','image_budget_exceeded','writer_error'}
        conflict=managed.intersection(metadata)
        if conflict:raise ValueError('路线metadata不能覆盖记录器字段：'+','.join(sorted(conflict)))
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
        self._memory_lock=threading.Lock()
        self.pending_bytes=0
        self.peak_pending_bytes=0
        self.closed = False
        self.count = 0
        self.dropped = 0
        self.image_bytes = 0
        self.writer_error = None
        self._last_clock = None
        self._write_meta()
        self.worker = threading.Thread(target=self._consume, name='b2d-show-writer', daemon=True)
        self.worker.start()

    def _write_meta(self):
        self.meta.update(frames_seen=self.count,total_actions=self.count, dropped_frames=self.dropped, image_bytes=self.image_bytes, writer_error=self.writer_error,
                         pending_bytes=self.pending_bytes,peak_pending_bytes=self.peak_pending_bytes,max_queue_mb=self.capture.get('max_queue_mb',128))
        atomic_json(self.path / 'route.json', self.meta)

    def update(self, **metadata):
        self.meta.update(jsonable(metadata))
        self._write_meta()

    def submit(self, payload, images=None):
        if self.closed:
            raise RuntimeError('路线已经封存')
        if self.writer_error:raise RuntimeError('记录写入已失败：'+self.writer_error)
        # 已满时不复制调用者图像；避免磁盘慢时不断创建大临时副本。
        payload,_=recording_snapshot(payload,images,self.capture,copy_images=False)
        clock=(payload['carla_frame'],payload['sim_time'])
        if self._last_clock and any(new<old for new,old in zip(clock,self._last_clock)):
            raise ValueError('同一路线的carla_frame或sim_time不能回退；场景重置应新建路线')
        self._last_clock=clock
        self.count += 1
        if self.queue.full():
            self.dropped+=1;return False
        item = dict(payload, seq=self.count - 1, action_index=self.count,recorded_at=now(), dropped_before=self.dropped)
        # 先预留缩放后的字节，再创建副本；超预算输入不会先占一大块临时队列内存。
        size=len(json.dumps(item).encode())
        limit=max(self.capture['max_camera_width'],self.capture.get('bev_max_width',1024))
        for _,rgb in (images or {}).values():
            h,w=rgb.shape[:2];scale=min(1,limit/w,1080/h)
            size+=max(1,int(w*scale))*max(1,int(h*scale))*3
        with self._memory_lock:
            if size>self.capture.get('max_frame_mb',64)*1024**2 or self.pending_bytes+size>self.capture.get('max_queue_mb',128)*1024**2:
                self.dropped+=1;return False
            self.pending_bytes+=size
            self.peak_pending_bytes=max(self.peak_pending_bytes,self.pending_bytes)
        try:
            _,images=recording_snapshot(payload,images,self.capture)
            self.queue.put_nowait((item, images or {},size))
            return True
        except queue.Full:
            with self._memory_lock:self.pending_bytes-=size
            self.dropped += 1
            return False
        except BaseException:
            with self._memory_lock:self.pending_bytes-=size
            raise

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
                        payload, images, size = item
                        payload['images'] = []
                        for sensor_id, sample in images.items():
                            sensor_frame, rgb = sample
                            if self.image_bytes >= self.capture['max_route_image_mb'] * 1024**2:
                                self.meta['image_budget_exceeded'] = True
                                break
                            from PIL import Image
                            image = Image.fromarray(rgb)
                            from .simulator import is_bev, sensor_spec
                            bev = is_bev(sensor_id,sensor_spec(self.meta,sensor_id))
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
                        decision=payload.get('vl')
                        if isinstance(decision,dict) and isinstance(decision.get('event_id'),str):
                            conn.execute('INSERT OR IGNORE INTO decisions VALUES(?,?,?)',
                                         (decision['event_id'],payload['carla_frame'],json.dumps(decision,ensure_ascii=False)))
                        conn.execute('INSERT INTO frames VALUES (?,?,?,?)', (payload['seq'], payload.get('carla_frame'), payload.get('sim_time'), text))
                        conn.commit()
                        trace.write(text + '\n')
                        self.meta['frames_written'] += 1
                        self.meta['status'] = 'running'
                        if self.meta['frames_written'] % 10 == 0:
                            self._write_meta()
                    finally:
                        if item is not None:
                            with self._memory_lock:self.pending_bytes-=item[2]
                        # 释放上一帧数组，避免空闲writer继续持有它。
                        payload=None;images=None;item=None
                        rgb=None;image=None;buffer=None;content=None
                        self.queue.task_done()
        except Exception as exc:
            self.writer_error = type(exc).__name__ + ': ' + str(exc)
        finally:
            # 写入失败后释放队列内尚未消费的RGB副本。
            while True:
                try:
                    pending=self.queue.get_nowait()
                    if pending is not None:
                        with self._memory_lock:self.pending_bytes-=pending[2]
                    self.queue.task_done()
                except queue.Empty:break
            self.meta.update(peak_pending_bytes=self.peak_pending_bytes,pending_bytes=self.pending_bytes,
                             max_queue_mb=self.capture.get('max_queue_mb',128))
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

def frame_brief(frame):
    '''页面常驻窗口仅保存定位、轨迹和控制摘要；完整动作按需读取。'''
    return {k:frame[k] for k in ['seq','action_index','carla_frame','sim_time','pose','control','recorded_at'] if k in frame}

def trajectory_samples(conn,limit=5000):
    '''按seq桶保留真实轨迹点及终点，最多limit+1个；不创造插值观测。'''
    last=conn.execute('SELECT max(seq) FROM frames').fetchone()[0]
    if last is None:return []
    stride=max(1,(last+limit-1)//limit)
    rows=conn.execute("SELECT seq,json_extract(payload,'$.pose.xyz') xyz FROM frames WHERE seq IN (SELECT min(seq) FROM frames GROUP BY CAST(seq/? AS INT)) OR seq=? ORDER BY seq",(stride,last))
    return [dict(seq=r['seq'],xyz=json.loads(r['xyz'])) for r in rows if r['xyz']]

@lru_cache(maxsize=8)
def route_trajectory(path,modified_ns):
    '''按数据库修改时间复用最多8份轨迹摘要；不缓存完整动作。'''
    conn=connect_route(path)
    if conn is None:return []
    try:return trajectory_samples(conn)
    finally:conn.close()

class EvaluationRecorder:
    '''自定义测评的路线记录入口，在run包装进程内使用。

    每个实例串行管理一条活动路线；record返回是否已入队，end_route发布原框架终态。
    相机输入为uint8 RGB(H,W,3)，预测和语言为已计算出的公开JSON，不在此加载模型。
    '''
    def __init__(self):
        directory=os.environ.get('E2E_SHOW_RUN_DIR')
        if not directory:raise RuntimeError('请通过 b2d-show.sh run -- 原命令 启动SDK进程')
        self.run_dir=Path(directory).resolve()
        self.run=json.loads((self.run_dir/'run.json').read_text());self.route=None
    def start_route(self, metadata, map_data=None):
        '''开始一次尝试并返回route_id；metadata是逻辑路线名、索引、相机等dict。

        同条路线重试保持route_name；map_data可选，使用与pose一致的world米制坐标。
        '''
        if self.route is not None:raise RuntimeError('先结束上一条路线')
        self.route=RouteRecorder(self.run_dir,metadata,self.run['config']['capture'])
        if map_data is not None:atomic_json(self.route.path/'map.json',map_data)
        return self.route.route_id
    def record(self, frame, images=None):
        '''记录一次实际动作；frame含carla_frame/sim_time及可选pose/control/公开输出。

        images为sensor_id→(源帧号, uint8 RGB(H,W,3))。True只代表入队，False保留drop与序号间隙。
        '''
        if self.route is None:raise RuntimeError('先调用start_route')
        if not isinstance(frame,dict):raise ValueError('frame必须为dict')
        if frame.get('prediction') is not None:
            from .sdk import prediction_snapshot
            frame=dict(frame,prediction=prediction_snapshot(frame['prediction']))
        if frame.get('vl') is not None:
            from .sdk import vl_snapshot
            # 与自动接入的publish_vl使用同一校验，错误消息不进入后台写入线程。
            frame=dict(frame,vl=vl_snapshot(frame['vl']))
        from .sdk import _message_snapshot
        # SDK只接收公开JSON，不替调用者展开Tensor/NumPy特征；RGB走独立images通道。
        frame=_message_snapshot(frame,'frame')
        # VL字段放frame.vl：instruction、question、answer、reasoning_nodes、action等。
        return self.route.submit(frame,images)
    def end_route(self,result):
        '''等待有界落盘并保存原框架result dict；不根据进程退出猜测驾驶成功。'''
        if self.route:self.route.close(result);self.route=None
    def close(self):
        '''释放尚未结束的路线，按中断封存；重复调用无副作用。'''
        if self.route:self.route.close();self.route=None


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def resolve_frame_language(conn,payload):
    '''按event_id读取同一路线的上次干预；原始动作只存引用，不重复写大段QA。

    返回值明确区分当前新发布与历史决策复用。producer的source_frame/clock_domain
    保持原样；vl_recorded_carla_frame仅指本工具第一次记录该决策的控制帧。
    '''
    decision=payload.get('vl')
    if isinstance(decision,dict) and decision:
        payload.update(vl_is_reused=False,vl_recorded_carla_frame=payload['carla_frame'])
        return payload
    reference=payload.get('vl_reference') or {}
    if not reference.get('event_id'):
        main=next(row[2] for row in conn.execute('PRAGMA database_list') if row[1]=='main')
        route=Path(main).parent;database=route/'public_outputs.sqlite3'
        if not database.is_file():return payload
        if database.is_symlink():raise ValueError('附件数据库不能是符号链接')
        within(route,database,True)
        reader=sqlite3.connect(database.as_uri()+'?mode=ro',uri=True,timeout=.2)
        try:
            attached=reader.execute('SELECT payload,provenance FROM attached_vl_outputs WHERE seq=?',(payload.get('seq'),)).fetchone()
        except sqlite3.OperationalError as exc:
            if 'locked' in str(exc):payload['vl_attachment_pending']=True
            elif 'no such table: attached_vl_outputs' not in str(exc):raise
            attached=None
        finally:reader.close()
        if attached:
            payload.update(vl=json.loads(attached[0]),vl_attached=True,
                           vl_attachment_provenance=json.loads(attached[1]),vl_is_reused=False,
                           vl_recorded_carla_frame=payload['carla_frame'])
        return payload
    try:
        row=conn.execute('SELECT payload,carla_frame FROM decisions WHERE event_id=?',(reference['event_id'],)).fetchone()
    except sqlite3.OperationalError as exc:
        if 'no such table: decisions' not in str(exc):raise
        row=None
    if row:
        payload.update(vl=json.loads(row[0]),vl_is_reused=True,vl_recorded_carla_frame=row[1])
    else:payload['vl_reference_missing']=True
    return payload


def language_events(run):
    '''展示最近事件最多100条/2 MiB；完整原始JSONL继续保存在任务目录。'''
    rows=[]
    for path in Path(run).glob('vl_events_*.jsonl'):
        within(run,path,True)
        # 只读取每个writer文件末尾4MiB，轮询成本不随整次任务历史无限增长。
        with path.open('rb') as stream:
            start=max(0,path.stat().st_size-4*1024**2);stream.seek(start)
            if start:stream.readline()
            for line in stream:
                try:event=json.loads(line)
                except ValueError:continue
                size=len(line)
                if size>2*1024**2:continue
                rows.append((event,size));rows.sort(key=lambda x:x[0].get('recorded_at',''))
                while len(rows)>100 or sum(n for _,n in rows)>2*1024**2:rows.pop(0)
    return [event for event,_ in rows]


def runtime_progress(run):
    '''读取最多128个worker最新阶段；8KiB文件上限，不扫描历史日志。'''
    import datetime
    result=[]
    for file in sorted(Path(run).glob('workers/*/worker.json'))[-128:]:
        within(run,file,True)
        worker=read_json(file,{})
        alive=process_alive(worker.get('pid',0),worker.get('start_ticks',''))
        progress=file.parent/'progress.json'
        if progress.exists():within(run,progress,True)
        value=read_json(progress,{}) if progress.exists() and progress.stat().st_size<=8192 else {}
        fields=['stage','status','detail','question_id','source_frame','clock_domain','published_at','route_id','producer_pid']
        value={k:value[k] for k in fields if k in value} if isinstance(value,dict) else {}
        elapsed=None
        if isinstance(value.get('published_at'),str):
            try:elapsed=max(0,(datetime.datetime.now(datetime.timezone.utc)-datetime.datetime.fromisoformat(value['published_at'])).total_seconds())
            except (ValueError,TypeError):pass
        result.append({'worker_id':file.parent.name,'process_alive':alive,
                       'worker_status':worker.get('status'),'progress':value,'seconds_since_update':elapsed})
    return result


def registered_caches(run,kinds=None):
    '''清理前重新验证调用方显式注册的媒体目录；GT/QA/模型文件不纳入缓存。'''
    from .common import checked_cache_directory
    registry=Path(run)/'registered_cache.json'
    if not registry.exists():return []
    if registry.stat().st_size>1024**2:raise ValueError('缓存注册清单超过1MiB')
    data=read_json(registry,{})
    entries=data.get('directories',[])
    if len(entries)>2048:raise ValueError('额外缓存目录数量超过2048')
    result=[]
    for entry in entries:
        if kinds is not None and entry['kind'] not in kinds:continue
        if not (Path(run)/entry['path']).exists():continue
        result.append(checked_cache_directory(run,entry['path'],entry['kind']))
    return result


def route_metadata(path):
    '''worker级作废标记独立保存，避免记录线程写回时覆盖审计结论。'''
    path=Path(path); meta=read_json(path/'route.json', {})
    worker_id=meta.get('worker_id')
    if worker_id:
        worker_dir=path.parent.parent/'workers'/clean_id(worker_id)
        worker=read_json(worker_dir/'worker.json',{})
        # 硬退出不会执行recorder.close；由独立worker终态识别未正常封存的路线。
        if meta.get('status') in ['starting','running'] and worker.get('status') in ['finished','error','interrupted']:
            meta.update(status='interrupted',interrupted=True,
                        interruption={'reason':'worker ended without normal route closure','exit_code':worker.get('exit_code')})
        marker=worker_dir/'invalidated.json'
        invalid=read_json(marker)
        if invalid:
            meta.update(invalidated=True, interrupted=True, status='invalid', invalid_reason=invalid.get('reason'))
    for spec in meta.get('visualization_sensors',[]):
        if spec.get('visualization_attributes',{}).get('enable_postprocess_effects')=='false':
            meta['bev_quality_warning']='此尝试使用早期BEV曝光设置，画面可能偏暗，原始记录保留；新启动已改为保留曝光、仅去除模糊。'
    return meta


def completed_routes(run):
    '''按逻辑路线名与repetition去重；同一路线的重试不能顶替其他计划路线。'''
    result={}
    for file in Path(run).glob('routes/*/result.json'):
        meta=route_metadata(file.parent); record=read_json(file, {})
        if meta.get('status')!='ended' or meta.get('interrupted') or meta.get('invalidated') or not record.get('official_result'):
            continue
        # 官方会为Agent/模拟器崩溃也写统计；这不等于完成了一次有效闭环测评。
        if not meta.get('frames_written') or meta.get('writer_error') or record.get('crash_message'):
            continue
        if record.get('entry_status') in ['Rejected','Crashed','Invalid','Skipped']:
            continue
        key=(meta.get('route_name') or str(meta.get('route_index',meta.get('route_id'))),meta.get('repetition',0))
        if key not in result or str(meta.get('ended_at',''))>str(result[key].get('ended_at','')):
            result[key]=meta
    return result

def run_info(path, include_storage=True, background_storage=False):
    '''读取任务与终态摘要；目录查询可跳过媒体容量遍历，未统计值明确返回None。'''
    run = read_json(path / 'run.json')
    if not run:
        return None
    state = read_json(path / 'process.json', {})
    workers=task_workers(path)
    alive = any(w['process_alive'] for w in workers) if workers else process_alive(state.get('pid', 0), state.get('start_ticks', ''))
    run['process_alive'] = alive
    if run['status'] in ['starting', 'running'] and not alive:
        run['observed_state'] = '进程已离线 / 记录未正常封存'
    else:
        run['observed_state'] = run['status']
    routes = [route_metadata(p.parent) for p in path.glob('routes/*/route.json')]
    routes = [x for x in routes if x]
    finished_routes = len(completed_routes(path))
    expected = run.get('expected_routes')
    task_complete = bool(expected and finished_routes >= expected)
    if expected and not alive and finished_routes < expected:
        run['observed_state'] = '等待剩余路线 / %s条已有官方结果，共计划%s条' % (finished_routes, expected)
    elif task_complete and not alive:
        run['observed_state']='finished'
    run.update(route_count=len(routes), frames_written=sum(x.get('frames_written', 0) for x in routes),
               finished_routes=finished_routes, task_complete=task_complete,
               task_id=run.get('task_id',run['run_id']),worker_count=len(workers),active_workers=sum(w['process_alive'] for w in workers),
               cache_expired_at=run.get('cache_expired_at'),
               storage_bytes=(capacity_snapshot(path) if background_storage else storage_bytes(path)) if include_storage else None)
    # 返回页面需要的元信息，不把完整命令/潜在环境字段混入列表。
    return {k: run.get(k) for k in ['run_id','task_id','display_name','dataset','expected_routes','finished_routes','task_complete','kind','worker_count','active_workers', 'label', 'model', 'created_at', 'ended_at', 'status', 'observed_state', 'process_alive', 'pinned', 'profile_name', 'profile', 'route_count', 'frames_written', 'storage_bytes', 'exit_code','cache_expired_at']}

SIZE_CACHE={}
SIZE_CACHE_LOCK=threading.Lock()
SIZE_REFRESH_SLOT=threading.BoundedSemaphore(1)

def capacity_snapshot(path):
    '''页面容量异步刷新；首次未知返回None，旧值最多每15秒刷新一次。

    同一服务最多一个目录扫描线程，繁忙时由下一次页面轮询重试，
    不为每个任务排队，也不缓存图像内容。清理和归档仍使用同步统计。
    '''
    with SIZE_CACHE_LOCK:
        cached=SIZE_CACHE.get(str(path))
        if cached and time.monotonic()-cached[0]<15:return cached[1]
    if SIZE_REFRESH_SLOT.acquire(blocking=False):
        def refresh():
            try:storage_bytes(path)
            except OSError:
                import logging
                logging.getLogger(__name__).warning('任务容量扫描失败，保留上次统计，下次轮询重试：%s',path,exc_info=True)
            finally:SIZE_REFRESH_SLOT.release()
        worker=threading.Thread(target=refresh,name='e2e-capacity-refresh',daemon=True)
        try:worker.start()
        except RuntimeError:
            SIZE_REFRESH_SLOT.release()
            raise
    return cached[1] if cached else None

def storage_bytes(path):
    key=str(path)
    with SIZE_CACHE_LOCK:
        cached=SIZE_CACHE.get(key)
        if cached and time.monotonic()-cached[0]<15:return cached[1]
    size=sum(f.stat().st_size for f in path.rglob('*') if f.is_file() and not f.is_symlink())
    # 只缓存轻量统计，最多256个任务；不随历史任务数量永久增长。
    with SIZE_CACHE_LOCK:
        SIZE_CACHE[key]=(time.monotonic(),size)
        while len(SIZE_CACHE)>256:
            oldest=min(SIZE_CACHE,key=lambda item:SIZE_CACHE[item][0])
            SIZE_CACHE.pop(oldest,None)
    return size

def route_summary(path):
    meta = route_metadata(path)
    database=Path(path)/'frames.sqlite3'
    if database.is_file():meta.update(frame_extent(str(path),database.stat().st_mtime_ns))
    meta['result'] = read_json(path / 'result.json')
    meta['total_actions']=max(meta.get('total_actions',0),meta.get('frames_seen',0),(meta.get('last') or 0)+1 if meta.get('n') else 0)
    meta['export'] = export_status(path)
    return meta

@lru_cache(maxsize=128)
def frame_extent(path,modified_ns):
    conn=connect_route(path)
    try:return dict(conn.execute('SELECT count(*) n,min(seq) first,max(seq) last,min(sim_time) t0,max(sim_time) t1 FROM frames').fetchone())
    finally:conn.close()


def export_status(route):
    from .common import PRESENTATION_VERSION
    status = read_json(Path(route)/'video/export.json', {'status':'not_requested'})
    if status.get('status')=='ready' and status.get('presentation_version') != PRESENTATION_VERSION:
        return dict(status, status='stale', reason='展示与相机标注已更新，请重新生成MP4')
    return status


def resource_usage(run_dir, limit=180, at=None, worker=None):
    '''监控代码集中在独立目录；记录模块按任务身份读取资源历史。'''
    import importlib.util
    from .common import CORE_HOME
    path = CORE_HOME/'GPU-CPU-usage-record/monitor.py'
    spec = importlib.util.spec_from_file_location('e2e_usage', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module.read_usage(run_dir, limit=limit, at=at, worker=worker)
