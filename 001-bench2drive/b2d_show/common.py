"""配置、路径边界和原子元数据写入；与模型框架无依赖。"""
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import uuid
from contextlib import contextmanager

# 展示产物协议标识，供记录读取与导出共用。
PRESENTATION_VERSION = 4
CORE_HOME = Path(__file__).resolve().parent.parent
# 各框架有独立配置、状态和页面；记录/导出代码共享，不复制两份实现。
HOME = Path(os.environ.get('E2E_SHOW_HOME', str(CORE_HOME))).resolve()
ALLOWED_ROOT = Path(os.environ.get('E2E_SHOW_ALLOWED_ROOT', str(HOME.parent))).resolve()

def presentation_asset(relative):
    '''只解析工具自己的展示资源；模块覆盖页优先，其余复用公共资源。'''
    path=Path(relative)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('展示资源必须为工具目录内的相对路径')
    candidate=HOME/path
    return candidate if candidate.is_file() else CORE_HOME/path


def checked_cache_directory(run,relative,kind):
    '''只接受当前任务内、图像/视频/ZIP文件构成的显式派生缓存目录。'''
    extensions={'images':{'.jpg','.jpeg','.png','.webp'},'video':{'.mp4','.mkv','.webm'},'archive':{'.zip'}}
    if kind not in extensions:raise ValueError('未知缓存类型')
    rel=Path(relative)
    if rel.is_absolute() or not rel.parts or '..' in rel.parts or rel.parts[0] in ['routes','exports','workers','engine_cache']:
        raise ValueError('只能注册额外产物目录，标准目录由工具统一管理')
    run=Path(run).resolve()
    # 每一级都检查，避免alias/images通过父目录符号链接绕过注册边界。
    cursor=run
    for part in rel.parts:
        cursor=cursor/part
        if cursor.is_symlink():raise ValueError('注册缓存路径不能经过符号链接')
    path=within(run,run/rel,True)
    if path==run or not path.is_dir() or (run/rel).is_symlink():raise ValueError('缓存必须是当前任务内的真实目录')
    count=0
    for file in path.rglob('*'):
        count+=1
        if count>500000:raise ValueError('单个注册缓存目录超过50万项')
        if file.is_symlink():raise ValueError('注册缓存不能包含符号链接')
        if file.is_file() and file.suffix.lower() not in extensions[kind]:
            raise ValueError('缓存目录混入其他数据，拒绝注册/清理：'+file.name)
    return path

def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def clean_id(value):
    value = str(value)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,150}', value):
        raise ValueError('非法run/route身份')
    return value

def within(root, value, exists=False):
    root = Path(root).resolve()
    path = Path(value).resolve()
    if root != path and root not in path.parents:
        raise ValueError('路径超出指定存储边界')
    if exists and not path.exists():
        raise FileNotFoundError(path)
    return path

def normalize_simulator_bev(value):
    '''配置文件与直接SDK调用共享相机边界；返回副本，不修改调用方字典。'''
    if not isinstance(value,dict):raise ValueError('simulator_bev必须为dict')
    observer={'enabled':True,'width':1024,'height':1024,'height_m':50,'fov':70,'image_hz':4,**value}
    if type(observer['enabled']) is not bool:raise ValueError('simulator_bev.enabled必须为bool')
    for key,low,high in [('width',128,1920),('height',128,1920),('height_m',10,200),('fov',10,150),('image_hz',.1,20)]:
        if type(observer[key]) not in [int,float] or not math.isfinite(observer[key]) or not low<=observer[key]<=high:
            raise ValueError('simulator_bev参数越界: '+key)
    if type(observer['width']) is not int or type(observer['height']) is not int:
        raise ValueError('simulator_bev宽高必须为整数')
    return observer


def load_config(path=None):
    default = HOME/'config/default.json'
    path = Path(path or (default if default.exists() else HOME/'config/example.json')).resolve()
    config = json.loads(path.read_text())
    if config.get('schema_version') != 1:
        raise ValueError('不支持的config schema_version')
    storage = Path(os.path.expandvars(config['storage_root']))
    if not storage.is_absolute():
        storage = HOME/storage
    allowed = Path(os.path.expandvars(config.get('workspace_root', str(ALLOWED_ROOT))))
    if not allowed.is_absolute():
        allowed = HOME/allowed
    config['workspace_root'] = str(allowed.resolve())
    config['storage_root'] = str(within(allowed, storage))
    for profile in config['profiles'].values():
        for key in ['carla_root', 'benchmark_root']:
            profile[key] = os.path.expandvars(profile.get(key, ''))
    if config['service']['host'] not in ['127.0.0.1', 'localhost']:
        raise ValueError('服务只允许loopback监听；远端查看使用SSH转发')
    capture = config['capture']
    # 按字节和条数双重限流；字节包含正在编码的帧。
    for key,default,low,high in [('max_queue_mb',128,8,512),('max_frame_mb',64,1,128),('max_vl_event_mb',128,1,1024)]:
        capture.setdefault(key,default)
        if type(capture[key]) is not int or not low<=capture[key]<=high:
            raise ValueError('capture参数越界: '+key)
    if capture['max_frame_mb']>capture['max_queue_mb']:
        raise ValueError('单帧预算不能超过采集队列预算')
    capture['simulator_bev']=normalize_simulator_bev(capture.get('simulator_bev',{}))
    for key, low, high in [('image_hz', .1, 20), ('max_camera_width', 64, 1920), ('jpeg_quality', 30, 95), ('max_cameras', 1, 8), ('queue_size', 1, 128), ('max_route_image_mb', 1, 100000)]:
        if not low <= capture[key] <= high:
            raise ValueError('capture参数越界: ' + key)
    for key, default, low, high in [('bev_max_width', 1024, 64, 1920), ('bev_jpeg_quality', 95, 30, 95)]:
        capture.setdefault(key, default)
        if type(capture[key]) is not int or not low <= capture[key] <= high:
            raise ValueError('capture参数越界: ' + key)
    camera = capture.get('bev_camera', {})
    if camera:
        if any(type(camera.get(key,default)) is not bool for key,default in [('enabled',False),('disable_blur',True),('disable_postprocess',True)]):
            raise ValueError('bev_camera开关必须为bool')
        if not isinstance(camera.get('sensor_id', 'bev'), str):
            raise ValueError('bev_camera.sensor_id必须为字符串')
        for key in ['width', 'height']:
            if type(camera.get(key, 1024)) is not int or not 128 <= camera.get(key, 1024) <= 1920:
                raise ValueError('bev_camera分辨率必须在128至1920内')
    config['_source'] = str(path)
    config['retention']=normalize_retention(config.get('retention',{}))
    limits=config.setdefault('export_limits',{})
    for key,default,low,high in [('process_rss_mb',512,256,4096),('archive_entries',100000,1000,200000)]:
        limits.setdefault(key,default)
        if type(limits[key]) is not int or not low<=limits[key]<=high:raise ValueError('export_limits参数越界: '+key)
    return config

def normalize_retention(policy):
    if not isinstance(policy,dict):raise ValueError('retention必须为JSON对象')
    # 缓存以完整测评任务计数；旧ttl_days读取仅用于兼容旧自定义配置。
    keep=policy.get('keep_latest_tasks',10)
    ttl=policy.get('ttl_hours',policy.get('ttl_days',.5)*24)
    if type(keep) is not int or not 0<=keep<=100000:
        raise ValueError('keep_latest_tasks必须是0至100000的整数')
    if ttl is not None and (type(ttl) not in [int,float] or not math.isfinite(ttl) or not 0<=ttl<=876000):
        raise ValueError('ttl_hours必须是非负小时数；null表示不按时间过期')
    types=policy.get('data_types',['images','video','archive'])
    if not isinstance(types,list) or any(t not in ['images','video','archive'] for t in types) or len(set(types))!=len(types):
        raise ValueError('data_types必须是images、video、archive的无重复列表；空列表表示不自动删除')
    budget=policy.get('max_cache_gb',50)
    if budget is not None and (type(budget) not in [int,float] or not math.isfinite(budget) or not 1<=budget<=100000):
        raise ValueError('max_cache_gb必须在1至100000 GiB内；null表示不按容量清理')
    return {'keep_latest_tasks':keep,'ttl_hours':ttl,'data_types':types,'max_cache_gb':budget}

@contextmanager
def metadata_lock(directory):
    """同一任务的worker/保留状态更新使用一把锁，避免多GPU写回覆盖彼此。"""
    import fcntl
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    with (directory/'.metadata.lock').open('a') as lock:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX)
        try:yield
        finally:fcntl.flock(lock.fileno(),fcntl.LOCK_UN)

def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.' + str(os.getpid()) + '.' + uuid.uuid4().hex[:8] + '.tmp')
    tmp.write_text(json.dumps(jsonable(data), ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    os.replace(str(tmp), str(path))

def jsonable(value):
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if hasattr(value, 'to_json'):
        return jsonable(value.to_json())
    if hasattr(value, '__dict__'):
        return jsonable(vars(value))
    if hasattr(value, 'tolist'):
        return jsonable(value.tolist())
    return str(value)

def digest(path):
    path = Path(path)
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def git_head(path):
    try:
        p = subprocess.run(['git', '-C', str(path), 'rev-parse', 'HEAD'], capture_output=True, text=True, timeout=5)
        return p.stdout.strip() if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None

def create_run(config, profile_name, label, model, command, task_id=None, dataset=None, count=None, kind=None):
    profile = config['profiles'][profile_name]
    if profile['carla_version'] not in profile['supported_carla_versions']:
        raise ValueError('此benchmark适配未声明支持所选CARLA版本；不要仅更改版本标签')
    if count is not None and (type(count) is not int or not 1 <= count <= 1000000):
        raise ValueError('count必须是计划路线数量，范围1至1000000')
    if kind is not None and kind not in ['test', 'evaluation']:
        raise ValueError('kind必须是test或evaluation')
    def component(value):
        text = re.sub(r'[^A-Za-z0-9_.-]+', '_', str(value)).strip('_.-')[:40]
        if not text:
            raise ValueError('模型和数据名称必须含可用于目录名的字母或数字')
        return text
    stamp = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime('%Y%m%d_%H%M%S')
    default_id = '-'.join([stamp, component(model), component(dataset or 'unspecified'), str(count or 0)])
    run_id = clean_id(task_id) if task_id else default_id
    root = Path(config['storage_root']); root.mkdir(parents=True, exist_ok=True)
    run_dir = within(root,root/run_id)
    with metadata_lock(root):
        if not task_id and (root/run_id).exists():
            run_id += '-'+uuid.uuid4().hex[:8]
            run_dir = within(root, root/run_id)
        run_dir.mkdir(exist_ok=True)
        if (run_dir/'run.json').exists():
            run=json.loads((run_dir/'run.json').read_text())
            if run.get('model')!=model or run.get('profile_name')!=profile_name or run.get('profile')!=profile:
                raise ValueError('同一task-id不能混入不同模型或benchmark profile')
            for key, value in [('dataset', dataset), ('expected_routes', count), ('kind', kind)]:
                if value is not None and run.get(key) != value:
                    raise ValueError('同一task-id不能混入不同任务字段：'+key)
            return run_dir,run
        run = dict(schema_version=1, run_id=run_id, task_id=run_id, label=label, model=model, created_at=now(), status='starting', pinned=False,
                   display_name=run_id, dataset=dataset or 'unspecified', expected_routes=count,
                   kind=kind or 'evaluation',
                   profile_name=profile_name, profile=profile, command=command, cwd=os.getcwd(), config=config,
                   benchmark_commit=git_head(profile['benchmark_root']) if profile.get('benchmark_root') else None,
                   coordinate_system='CARLA left-handed world: x,y horizontal meters; z up; yaw degrees; local vehicle x forward/y right')
        atomic_json(run_dir / 'run.json', run)
    return run_dir, run

def task_workers(path):
    workers=[]
    for entry in Path(path).glob('workers/*/worker.json'):
        data=json.loads(entry.read_text());data['process_alive']=process_alive(data.get('pid',0),data.get('start_ticks',''))
        workers.append(data)
    return workers

def process_alive(pid, start_ticks):
    try:
        stat = (Path('/proc') / str(pid) / 'stat').read_text().rpartition(')')[2].split()
        return stat[19] == str(start_ticks) and stat[0] != 'Z'
    except (OSError, IndexError):
        return False
