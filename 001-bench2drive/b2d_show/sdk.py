"""通用版本化采集接口：其他benchmark不必仿造Bench2Drive的私有类。"""
import os
from pathlib import Path
import json
from .common import atomic_json
from .storage import RouteRecorder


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
    snapshot = json.dumps(prediction, ensure_ascii=False, allow_nan=False)
    if len(snapshot.encode()) > 2*1024**2:
        raise ValueError('单步预测超过2MiB；请提取最终结果，不发布全量feature')
    value = json.loads(snapshot)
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

class EvaluationRecorder:
    """在b2d-show.sh run环境内按episode/路线开始、记录、结束。"""
    def __init__(self):
        self.run_dir=Path(os.environ['E2E_SHOW_RUN_DIR']).resolve()
        self.run=json.loads((self.run_dir/'run.json').read_text());self.route=None
    def start_route(self, metadata, map_data=None):
        if self.route is not None:raise RuntimeError('先结束上一条路线')
        self.route=RouteRecorder(self.run_dir,metadata,self.run['config']['capture'])
        if map_data is not None:atomic_json(self.route.path/'map.json',map_data)
        return self.route.route_id
    def record(self, frame, images=None):
        """frame包含真实frame/time/pose/control等；images为sensor_id→(frame,uint8 RGB HWC)。"""
        if self.route is None:raise RuntimeError('先调用start_route')
        if not isinstance(frame.get('carla_frame'),int) or not isinstance(frame.get('sim_time'),(int,float)):
            raise ValueError('需要真实整数carla_frame与数值sim_time')
        if frame.get('prediction') is not None:
            frame=dict(frame,prediction=prediction_snapshot(frame['prediction']))
        # VL字段放frame.vl：instruction、question、answer、reasoning_nodes、action等。
        return self.route.submit(frame,images)
    def end_route(self,result):
        if self.route:self.route.close(result);self.route=None
    def close(self):
        if self.route:self.route.close();self.route=None

def publish_vl(**fields):
    """可选：在实际VLM调用返回处发布可见的任务输入/输出；不读取凭据或隐藏上下文。"""
    from .integration import STATE
    STATE['vl']={k:v for k,v in fields.items() if k in ['instruction','question','answer','reasoning_nodes','action','latency_ms','request_id','source_frame']}
