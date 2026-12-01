"""公开SDK入口：路线记录接口与可选模型/VL输出发布，不加载任何模型。"""
import json
from pathlib import Path
from .common import jsonable
from .storage import EvaluationRecorder, RouteRecorder
from .simulator import SimulatorBEV

__all__=['EvaluationRecorder','SimulatorBEV','publish_prediction','publish_vl']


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


def publish_vl(**fields):
    """可选：在实际VLM调用返回处发布可见的任务输入/输出；不读取凭据或隐藏上下文。"""
    from .integration import STATE
    allowed={'instruction','question','answer','reasoning_nodes','action','latency_ms','request_id','source_frame'}
    unknown=set(fields)-allowed
    if unknown:raise ValueError('未知VL字段：'+','.join(sorted(unknown)))
    STATE['vl']=_message_snapshot(fields,'VL消息')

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
    ADAPTER_HOOKS.extend(hooks)
