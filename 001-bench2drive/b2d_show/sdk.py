"""公开SDK入口：路线记录接口与可选模型/VL输出发布，不加载任何模型。"""
import json
import os
import threading
import uuid
from pathlib import Path
from .common import jsonable
from .storage import EvaluationRecorder, RouteRecorder
from .simulator import SimulatorBEV

__all__=['EvaluationRecorder','SimulatorBEV','publish_prediction','publish_vl','publish_status','register_cache_directory','attach_public_outputs']


def attach_public_outputs(route_dir,records,provenance):
    '''为已结束路线附加原生公开输出，单独写public_outputs.sqlite3，不修改原始数据库。

    records逐项为{seq: int, vl: dict}；seq必须由调用方在核对来源时钟后明确映射。
    provenance需要source、sha256、alignment，单份最多16KiB。
    同一附件可重复调用；内容冲突、已有在线输出或任一坏记录会回滚整次事务。
    输入可为迭代器；每次最多100万项/128MiB，核心不认识任何模型或日志格式。
    '''
    import re
    import sqlite3
    from .common import ALLOWED_ROOT,within,task_workers
    from .storage import route_metadata,connect_route
    route=within(ALLOWED_ROOT,route_dir,True)
    if route.parent.name!='routes':raise ValueError('目标必须是任务routes下的一条路线')
    meta=route_metadata(route)
    if meta.get('status')!='ended' or meta.get('interrupted') or meta.get('invalidated') or meta.get('writer_error'):
        raise ValueError('只能为已正常封存的路线附加公开输出')
    if any(w['process_alive'] for w in task_workers(route.parent.parent)):
        raise ValueError('任务仍有活动worker，结束后再导入历史附件')
    source=_message_snapshot(provenance,'附件来源')
    if not isinstance(source,dict) or not all(isinstance(source.get(k),str) and source[k] for k in ['source','sha256','alignment']):
        raise ValueError('来源需要source、sha256与明确的alignment说明')
    if not re.fullmatch('[a-f0-9]{64}',source['sha256']):raise ValueError('sha256必须是64位小写十六进制')
    proof=json.dumps(source,ensure_ascii=False,sort_keys=True,allow_nan=False)
    if len(proof.encode())>16384:raise ValueError('附件来源超过16KiB')
    within(route,route/'frames.sqlite3',True)
    database=within(route,route/'public_outputs.sqlite3')
    if (route/'public_outputs.sqlite3').is_symlink():raise ValueError('附件数据库不能是符号链接')
    conn=sqlite3.connect(database.as_uri()+'?mode=rwc',uri=True,timeout=10)
    frames=connect_route(route)
    inserted=existing=total_bytes=0
    try:
        conn.execute('BEGIN IMMEDIATE')
        # 保持单一只读快照，避免NFS上每个seq查询反复获取/释放文件锁。
        frames.execute('BEGIN')
        conn.execute('CREATE TABLE IF NOT EXISTS attached_vl_outputs(seq INTEGER PRIMARY KEY,event_id TEXT UNIQUE NOT NULL,payload TEXT NOT NULL,provenance TEXT NOT NULL)')
        for index,item in enumerate(records):
            if index>=1000000:raise ValueError('一次附件导入超过100万项')
            if not isinstance(item,dict) or set(item)!={'seq','vl'} or type(item['seq']) is not int or item['seq']<0:
                raise ValueError('每项必须为seq非负整数与vl对象')
            raw=frames.execute('SELECT payload FROM frames WHERE seq=?',(item['seq'],)).fetchone()
            if raw is None:raise ValueError('附件seq不存在于真实控制记录')
            frame=json.loads(raw[0])
            if frame.get('vl') or frame.get('vl_reference'):
                raise ValueError('该动作已有在线公开输出，不允许覆盖')
            if not isinstance(item['vl'],dict):raise ValueError('vl必须为公开输出对象')
            value=vl_snapshot(item['vl']);event=value.get('event_id')
            if not isinstance(event,str) or not 0<len(event)<=256 or not value.get('source'):
                raise ValueError('历史附件需要非空source及最多256字符的event_id')
            payload=json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False)
            total_bytes+=len(payload.encode())+len(proof.encode())
            if total_bytes>128*1024**2:raise ValueError('一次附件导入超过128MiB')
            prior=conn.execute('SELECT event_id,payload,provenance FROM attached_vl_outputs WHERE seq=?',(item['seq'],)).fetchone()
            if prior:
                if tuple(prior)!=(event,payload,proof):raise ValueError('同一动作的历史附件内容冲突，拒绝覆盖')
                existing+=1
            else:
                conn.execute('INSERT INTO attached_vl_outputs VALUES(?,?,?,?)',(item['seq'],event,payload,proof));inserted+=1
        conn.commit()
    except BaseException:
        conn.rollback();raise
    finally:frames.close();conn.close()
    return {'route_id':route.name,'inserted':inserted,'already_present':existing,'input_bytes':total_bytes}


def register_cache_directory(relative_path,kind='images'):
    '''把本次任务中明确可清理的额外产物纳入统一策略；不接受数据集/权重/GT混合目录。

    在原生脚本保存结束后调用。目录必须只含对应媒体类型，已管理的routes/exports
    无需再注册；任务保留数、TTL、容量、固定任务规则统一生效。
    '''
    from .common import checked_cache_directory,metadata_lock,atomic_json,now
    root=os.environ.get('E2E_SHOW_RUN_DIR')
    if not root:raise RuntimeError('请在b2d-show.sh或b2dvl-show.sh run的上下文中注册缓存')
    root=Path(root).resolve();path=checked_cache_directory(root,relative_path,kind)
    relative=path.relative_to(root).as_posix()
    with metadata_lock(root):
        registry=root/'registered_cache.json'
        data=json.loads(registry.read_text()) if registry.exists() else {'schema_version':1,'directories':[]}
        entries=data['directories']
        for entry in entries:
            previous=Path(entry['path'])
            if relative==entry['path']:
                if entry['kind']!=kind:raise ValueError('同一目录不能注册成不同类型')
                return entry
            if previous in Path(relative).parents or Path(relative) in previous.parents:
                raise ValueError('注册目录不能互相包含，避免重复统计/清理')
        if len(entries)>=2048:raise ValueError('每任务最多2048个额外缓存目录')
        entry={'path':relative,'kind':kind,'registered_at':now()}
        entries.append(entry);atomic_json(registry,data)
        return entry


def publish_status(stage,status='running',detail='',question_id=None,source_frame=None,clock_domain='unknown'):
    '''发布最新运行阶段，帮助区分模型等待与网络断开；仅保留一个8KiB状态文件。

    不传Tensor/输入图像，不改变控制；没有测评包装上下文时返回False。
    source_frame仍按clock_domain解释，不把benchmark帧号当作CARLA帧号。
    '''
    from .common import atomic_json,clean_id,now,within
    from .integration import STATE
    if not isinstance(stage,str) or not 0<len(stage)<=64:raise ValueError('stage必须为1至64字符')
    if status not in ['running','ready','waiting','finished','error']:raise ValueError('未知运行状态')
    if not isinstance(detail,str) or len(detail)>2048:raise ValueError('detail最多2048字符')
    vl_snapshot({'question_id':question_id,'source_frame':source_frame,'clock_domain':clock_domain})
    root=os.environ.get('E2E_SHOW_RUN_DIR');worker=os.environ.get('E2E_SHOW_WORKER_ID')
    if not root or not worker:return False
    root=Path(root).resolve();directory=within(root,root/'workers'/clean_id(worker))
    recorder=STATE.get('recorder')
    value={'stage':stage,'status':status,'detail':detail,'question_id':question_id,
           'source_frame':source_frame,'clock_domain':clock_domain,'published_at':now(),
           'route_id':recorder.route_id if recorder else None,'producer_pid':os.getpid()}
    if len(json.dumps(value,ensure_ascii=False).encode())>8192:raise ValueError('阶段消息超过8KiB')
    atomic_json(directory/'progress.json',value)
    return True


def _message_snapshot(value,name):
    '''公开消息统一做有限JSON校验、2MiB限制和独立快照，不持有Tensor或可变引用。'''
    try:encoded=json.dumps(value,ensure_ascii=False,allow_nan=False)
    except (ValueError,TypeError) as exc:
        raise ValueError(name+'必须为有限JSON；Tensor需先选择样本并转为列表') from exc
    if len(encoded.encode())>2*1024**2:raise ValueError(name+'超过2MiB；请只发布公开结果')
    return json.loads(encoded)


def prediction_snapshot(prediction):
    '''校验并复制模型公开输出，不执行网络、不选择控制、不持有计算图。

    必填 source/coordinates，paths 为 name 与 points=(T,2或3) 的列表。
    使用者可另加 detections/anchors 等 JSON 字段；张量应先 detach 并转为列表。
    '''
    if not isinstance(prediction, dict):
        raise ValueError('prediction必须为dict')
    for field in ['source', 'coordinates']:
        if not isinstance(prediction.get(field), str):
            raise ValueError('prediction.'+field+'必须为字符串')
    # JSON往返得到独立快照；调用者随后原地修改预测不会污染已记录结果。
    value = _message_snapshot(prediction,'prediction')
    paths=value.get('paths')
    if paths is not None:
        if not isinstance(paths,list):
            raise ValueError('prediction.paths必须为list')
        for index,path in enumerate(paths):
            if not isinstance(path,dict) or not isinstance(path.get('points'),list):
                raise ValueError('paths[%s].points必须为(T,2)或(T,3)列表' % index)
            for point in path['points']:
                if not isinstance(point,list) or len(point) not in [2,3] or any(type(x) not in [int,float] for x in point):
                    raise ValueError('paths[%s].points必须为(T,2)或(T,3)；有batch轴时先选择当前样本' % index)
    value.setdefault('world_transform_verified',False)
    return value


def publish_prediction(prediction):
    '''在真实前向返回处发布经校验的独立快照；原模型输出和控制器保持不变。'''
    from .integration import STATE
    STATE['prediction'] = prediction_snapshot(prediction)


def vl_snapshot(fields):
    '''校验可见语言/决策结果，返回独立JSON快照；不接收hidden state或模型对象。

    source_frame必须配合clock_domain解释；benchmark帧与CARLA帧不可直接等同。
    gate只记录公开概率与实际开关；关闭语言分支时answer可以为None。
    input_refs引用已记录的sensor/asset，不经该接口读取任意磁盘文件。
    '''
    if not isinstance(fields,dict) or any(not isinstance(key,str) for key in fields):
        raise ValueError('vl必须为字段名是字符串的dict')
    allowed={'instruction','question','answer','reasoning_nodes','action','latency_ms',
             'request_id','source_frame','source','question_id','event_id',
             'clock_domain','frame_alignment','language_generated','gate',
             'input_refs','pipeline','gt_reference','status','latency_scope'}
    unknown=set(fields)-allowed
    if unknown:raise ValueError('未知VL字段：'+','.join(sorted(unknown)))
    value=_message_snapshot(fields,'VL消息')
    for key in ['language_generated','gt_reference']:
        if value.get(key) is not None and type(value[key]) is not bool:
            raise ValueError(key+'必须为bool或None')
    for key in ['source_frame','latency_ms']:
        item=value.get(key)
        if item is not None and (type(item) not in [int,float] or item<0):
            raise ValueError(key+'必须为非负数或None')
    if value.get('clock_domain') not in [None,'carla_frame','benchmark_frame','agent_step','simulation_seconds','unknown']:
        raise ValueError('clock_domain必须显式选择已定义的时钟域')
    if value.get('question_id') is not None and type(value['question_id']) not in [int,str]:
        raise ValueError('question_id必须为int、str或None')
    for key in ['source','event_id','request_id','frame_alignment','status','latency_scope']:
        if value.get(key) is not None and not isinstance(value[key],str):
            raise ValueError(key+'必须为字符串')
    for key in ['event_id','request_id']:
        if value.get(key) is not None and not 0<len(value[key])<=256:
            raise ValueError(key+'必须为1至256字符，或用None自动生成event_id')
    gate=value.get('gate')
    if gate is not None:
        if not isinstance(gate,dict):raise ValueError('gate必须为dict')
        if gate.get('activated') is not None and type(gate['activated']) is not bool:
            raise ValueError('gate.activated必须为bool或None')
        for key in ['score','threshold']:
            item=gate.get(key)
            if item is not None and (type(item) not in [int,float] or not 0<=item<=1):
                raise ValueError('gate.'+key+'必须在[0,1]内')
    refs=value.get('input_refs')
    if refs is not None and (not isinstance(refs,list) or len(refs)>64 or any(not isinstance(x,dict) for x in refs)):
        raise ValueError('input_refs必须为最多64个dict的列表')
    pipeline=value.get('pipeline')
    if pipeline is not None:
        if not isinstance(pipeline,dict):raise ValueError('pipeline必须为dict')
        for key in ['nodes','edges']:
            if key in pipeline and (not isinstance(pipeline[key],list) or len(pipeline[key])>256):
                raise ValueError('pipeline.'+key+'必须为最多256项的列表')
        # 嵌套条目也要检查，避免JSON合法但节点为null时使前端问答链中断。
        for node in pipeline.get('nodes',[]):
            if not isinstance(node,dict) or type(node.get('id')) not in [int,str]:
                raise ValueError('pipeline.nodes每项必须为含int/str id的dict')
        for edge in pipeline.get('edges',[]):
            if not isinstance(edge,dict) or any(type(edge.get(key)) not in [int,str] for key in ['from','to']):
                raise ValueError('pipeline.edges每项必须为含int/str from/to的dict')
    reasoning=value.get('reasoning_nodes')
    if isinstance(reasoning,list) and any(not isinstance(node,dict) for node in reasoning):
        raise ValueError('reasoning_nodes列表中的每项必须为dict')
    return value


def publish_vl(**fields):
    '''在实际前向返回处发布可见结果；校验失败时保留原状态并向调用者报错。'''
    from .integration import STATE, RUN, warn
    value=vl_snapshot(fields)
    if value.get('event_id') is None:value['event_id']=uuid.uuid4().hex
    STATE['vl']=value
    STATE['last_vl_ref']={'event_id':value['event_id']}
    recorder=STATE.get('recorder')
    if RUN is None or recorder is None:
        return
    from .common import now
    packet_frames={int(p[0]) for p in (STATE.get('packet') or {}).values()
                   if isinstance(p,(tuple,list)) and len(p)==2}
    event={'schema_version':1,'type':'vl','recorded_at':now(),
           'route_id':recorder.route_id,'data':value,
           'observed_control_frame':next(iter(packet_frames)) if len(packet_frames)==1 else None}
    encoded=json.dumps(event,ensure_ascii=False,allow_nan=False)+'\n'
    path=Path(RUN['run_dir'])/('vl_events_'+str(os.getpid())+'.jsonl')
    with _VL_EVENT_LOCK:
        maximum=RUN.get('config',{}).get('capture',{}).get('max_vl_event_mb',128)*1024**2
        if (path.stat().st_size if path.exists() else 0)+len(encoded.encode())>maximum:
            warn('VL独立事件文件达到配置容量上限；当前帧公开输出仍随动作保存')
            return
        with path.open('a',encoding='utf-8') as stream:stream.write(encoded)


_VL_EVENT_LOCK=threading.Lock()

ADAPTER_HOOKS = []

def latest_prediction(module, output, extractor=None, kind='prediction'):
    '''由使用者的 adapter 提取公开输出；核心不认识或加载任何模型。'''
    from .integration import STATE
    if not STATE['active'] or extractor is None:
        return
    prediction = extractor(module, output)
    if prediction is not None:
        if kind == 'navigation':
            STATE['tick'] = jsonable(prediction)
        else:
            publish_prediction(prediction)

def load_adapter(path):
    '''只有用户显式传入 --adapter 才加载此文件；不扫描模型目录或下载权重。'''
    import importlib.util
    path = Path(path).resolve()
    spec = importlib.util.spec_from_file_location('e2e_user_adapter', str(path))
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    hooks = getattr(module, 'HOOKS', [])
    for hook in hooks:
        if not all(isinstance(hook.get(k), str) for k in ['module', 'class', 'method']):
            raise ValueError('adapter HOOKS需要module/class/method字符串')
        if not callable(hook.get('extract')):
            raise ValueError('adapter HOOKS.extract必须为函数')
        if hook.get('before') is not None and not callable(hook['before']):
            raise ValueError('adapter HOOKS.before必须为函数')
    ADAPTER_HOOKS.extend(hooks)
