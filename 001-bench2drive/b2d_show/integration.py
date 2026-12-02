"""官方Bench2Drive运行时观测适配；不改源码、网络输出或车辆控制对象。"""
import atexit
import functools
import importlib.abc
import importlib.machinery
import inspect
import json
import math
import os
from pathlib import Path
import shlex
import sys
import time

from .common import HOME, CORE_HOME, atomic_json, jsonable, now
from .storage import RouteRecorder
from .simulator import is_bev

STATE = {'recorder': None, 'packet': None, 'prediction': None, 'tick': None, 'last_image_time': -1e10,
         'route_count': 0, 'active': False, 'engine_groups': set(), 'warnings': set()}
RUN = None

def warn(message):
    if message in STATE['warnings']:
        return
    STATE['warnings'].add(message)
    print('[E2E-AD-show] ' + message, file=sys.stderr, flush=True)
    try:
        with (Path(RUN['run_dir']) / ('capture_warnings_' + str(os.getpid()) + '.jsonl')).open('a') as f:
            f.write(json.dumps({'at': now(), 'warning': message}, ensure_ascii=False) + '\n')
    except Exception:
        pass

def observe(fn, *args, **kwargs):
    """观测失败可见但不改变agent的原控制结果。"""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        warn(fn.__name__ + ': ' + type(exc).__name__ + ': ' + str(exc))

def vec(v):
    return [float(v.x), float(v.y), float(v.z)]

def array(value):
    if value is None:
        return None
    if hasattr(value, 'detach'):
        value = value.detach().float().cpu().numpy()
    import numpy as np
    value = np.asarray(value)
    if value.size > 1200:
        return None
    return value.copy().tolist()

from .sdk import ADAPTER_HOOKS, latest_prediction, load_adapter

def patch(cls, method, factory):
    original = getattr(cls, method, None)
    if original is None or getattr(original, '_e2e_show', False):
        return
    wrapped = factory(original)
    wrapped._e2e_show = True
    setattr(cls, method, wrapped)

def world_context():
    from srunner.scenariomanager.carla_data_provider import CarlaDataProvider
    return CarlaDataProvider.get_world()

def attach_route(manager, scenario, agent):
    recorder = STATE['recorder']
    if recorder is None:
        return
    world = world_context(); road_map = world.get_map()
    route = []
    for transform, command in getattr(scenario, 'route', getattr(agent, '_global_plan_world_coord', [])):
        loc = transform.location if hasattr(transform, 'location') else transform
        route.append({'xyz': vec(loc), 'command': str(getattr(command, 'name', command))})
    roads = []
    # 道路读取不生成actor；独立可视化相机在下方单独管理，不接管tick。
    for a, b in road_map.get_topology():
        points = [vec(a.transform.location)]
        current = a
        for _ in range(400):
            candidates = current.next(float(RUN['config']['capture']['map_waypoint_spacing_m']))
            if not candidates:
                break
            nxt = candidates[0]
            if nxt.road_id != a.road_id or nxt.section_id != a.section_id or nxt.lane_id != a.lane_id:
                break
            points.append(vec(nxt.transform.location)); current = nxt
            if current.transform.location.distance(b.transform.location) < 6:
                break
        points.append(vec(b.transform.location)); roads.append({'points': points, 'width': a.lane_width})
    atomic_json(recorder.path / 'map.json', {'coordinate_system': 'CARLA world xy (m), z up', 'town': road_map.name, 'roads': roads, 'reference_route': route})
    STATE['ego'] = manager.ego_vehicles[0]
    STATE['manager'] = manager
    specs = agent.sensors()
    STATE['sensor_specs'] = {s['id']: s for s in specs}
    effective = STATE.get('bev_camera_specs', {})
    visual_specs=[effective.get(s['id'],s) for s in specs]
    existing=next((s for s in specs if s['type']=='sensor.camera.rgb' and is_bev(s['id'],s)),None)
    observer_config=RUN['config']['capture'].get('simulator_bev',{'enabled':True})
    source={'source':'not_recorded','reason':'observer disabled'}
    if existing:
        source={'source':'existing_simulator_camera','sensor_id':existing['id']}
    elif observer_config.get('enabled',True):
        from .simulator import SimulatorBEV
        try:
            observer=SimulatorBEV(world,STATE['ego'],observer_config)
            STATE['simulator_bev_observer']=observer
            visual_specs.append(observer.spec)
            source={'source':'dedicated_simulator_observer','sensor_id':observer.sensor_id}
        except Exception as exc:
            # 观测相机失败必须可见，但不能阻断原Agent或其它记录。
            source={'source':'unavailable','error':type(exc).__name__+': '+str(exc)}
            warn('simulator_bev: '+source['error'])
    recorder.update(status='running', town=road_map.name, sensors=specs,
                    visualization_sensors=visual_specs, simulator_bev=source, route_points=len(route),
                    client_version=RUN['profile']['carla_version'])

def snapshot_control(agent, control, latency_ms):
    recorder = STATE['recorder']
    packet = STATE['packet']
    if recorder is None or packet is None:
        return
    world = world_context(); snap = world.get_snapshot(); ego = STATE.get('ego')
    if ego is None:
        return
    transform = ego.get_transform(); velocity = ego.get_velocity()
    actors = []; traffic_lights = []
    for actor in world.get_actors():
        if actor.type_id.startswith('traffic.traffic_light'):
            location = actor.get_transform().location
            if location.distance(transform.location) <= RUN['config']['capture']['actor_radius_m']:
                traffic_lights.append({'id': actor.id, 'xyz': vec(location), 'state': str(actor.get_state()), 'source': 'CARLA GT'})
            continue
        if actor.id == ego.id or not (actor.type_id.startswith('vehicle.') or actor.type_id.startswith('walker.')):
            continue
        at = actor.get_transform()
        if at.location.distance(transform.location) > RUN['config']['capture']['actor_radius_m']:
            continue
        actors.append({'id': actor.id, 'type': actor.type_id, 'xyz': vec(at.location), 'yaw': at.rotation.yaw,
                       'extent': vec(actor.bounding_box.extent)})
        if len(actors) > RUN['config']['capture']['max_actors']:
            actors.pop()
    sensor_frames = {key: int(value[0]) for key, value in packet.items() if isinstance(value, (tuple, list)) and len(value) == 2}
    criteria=[]
    manager=STATE.get('manager')
    if manager and manager.scenario:
        for node in manager.scenario.get_criteria():
            criteria.append({'name':getattr(node,'name',type(node).__name__),'status':str(getattr(node,'test_status','unknown')),
                             'actual_value':jsonable(getattr(node,'actual_value',None)),
                             'events':[{'type':str(e.get_type()),'message':e.get_message()} for e in getattr(node,'events',[])]})
    payload = dict(carla_frame=snap.frame, sim_time=snap.timestamp.elapsed_seconds, agent_time=STATE.get('agent_timestamp'),
                   pose={'xyz': vec(transform.location), 'yaw': transform.rotation.yaw, 'pitch': transform.rotation.pitch, 'roll': transform.rotation.roll},
                    ego_box={'source': 'CARLA ego GT', 'actor_id': ego.id, 'type': ego.type_id,
                             'vertices': [vec(v) for v in ego.bounding_box.get_local_vertices()]},
                    velocity=vec(velocity), speed_mps=math.sqrt(velocity.x**2 + velocity.y**2 + velocity.z**2),
                   control={k: jsonable(getattr(control, k)) for k in ['throttle', 'steer', 'brake', 'hand_brake', 'reverse', 'gear', 'manual_gear_shift']},
                   inference_ms=latency_ms, sensor_frames=sensor_frames, sensor_alignment=all(f == snap.frame for f in sensor_frames.values()),
                    prediction=STATE['prediction'], navigation=STATE['tick'], vl=STATE.get('vl'), vl_reference=STATE.get('last_vl_ref'), actors=actors, criteria=criteria,
                    traffic_lights=traffic_lights,
                    ego_traffic_light={'at_light': ego.is_at_traffic_light(), 'state': str(ego.get_traffic_light_state()), 'source': 'CARLA GT'},
                   applied_phase='agent_return_before_world_apply_control', prediction_missing=STATE['prediction'] is None)
    images = {}
    if snap.timestamp.elapsed_seconds - STATE['last_image_time'] >= 1.0 / RUN['config']['capture']['image_hz']:
        import numpy as np
        sensor_specs = STATE.get('sensor_specs', {})
        # 六路行车相机之后常常还有 BEV；优先保留它，避免相机数量上限截掉俯视图。
        for sensor_id, spec in sorted(sensor_specs.items(), key=lambda item: not is_bev(item[0],item[1])):
            if spec['type'] != 'sensor.camera.rgb' or sensor_id not in packet:
                continue
            frame, pixels = packet[sensor_id]
            if not isinstance(pixels, np.ndarray) or pixels.ndim != 3 or pixels.shape[-1] not in [3, 4]:
                continue
            # 官方CallBack的RGB camera输出为BGRA；只复制缩小后的原始像素快照。
            capture = RUN['config']['capture']
            limit = capture.get('bev_max_width', 1024) if is_bev(sensor_id,spec) else capture['max_camera_width']
            stride = max(1, int(math.ceil(pixels.shape[1] / limit)))
            rgb = pixels[::stride, ::stride, :3][:, :, ::-1].copy()
            images[sensor_id] = (int(frame), rgb)
            if len(images) >= RUN['config']['capture']['max_cameras']:
                break
        STATE['last_image_time'] = snap.timestamp.elapsed_seconds
    observer=STATE.get('simulator_bev_observer')
    if observer is not None:
        sample=observer.sample(snap.frame)
        if sample is not None:
            # 独立图像旁路：绝不写进STATE.packet或Agent.sensor_interface。
            images[observer.sensor_id]=(sample['frame'],sample['rgb'])
            payload['simulator_bev']={'sensor_id':observer.sensor_id,'sensor_frame':sample['frame'],
                                      'sim_time':sample['sim_time'],'source':'CARLA dedicated observer'}
    accepted=recorder.submit(payload, images)
    if accepted and STATE.get('vl') is payload.get('vl'):STATE.pop('vl',None)
    STATE['packet'] = None

def wrap_agent_call(original):
    @functools.wraps(original)
    def wrapped(self, *args, **kwargs):
        STATE.update(active=True, prediction=None, tick=None, packet=None)
        STATE['agent_timestamp']=None
        t0 = time.perf_counter()
        try:
            control = original(self, *args, **kwargs)
        except BaseException:
            STATE['active'] = False
            raise
        latency = (time.perf_counter() - t0) * 1000
        STATE['active'] = False
        observe(snapshot_control, self, control, latency)
        return control
    return wrapped

def wrap_sensor(original):
    @functools.wraps(original)
    def wrapped(self, *args, **kwargs):
        packet = original(self, *args, **kwargs)
        if STATE['active']:
            STATE['packet'] = packet
            from srunner.scenariomanager.timer import GameTime
            STATE['agent_timestamp'] = GameTime.get_time()
        return packet
    return wrapped


def wrap_camera_spec(original):
    '''仅调整配置中指定的俯视观测相机，不修改模型前视相机的参数或输入。

    官方 AgentWrapper 仍负责创建和监听传感器；这里返回新的 attributes 字典，
    保留原 sensor_spec。1024×1024 增加采样密度；保留曝光与tone mapping，
    只去除模糊并将焦距对准本车。关闭全部后处理会使阴影严重欠曝。
    '''
    @functools.wraps(original)
    def wrapped(self, sensor_spec, *args, **kwargs):
        result = original(self, sensor_spec, *args, **kwargs)
        config = (RUN or {}).get('config', {}).get('capture', {}).get('bev_camera', {})
        designated = config.get('sensor_id', 'bev')
        if not config.get('enabled', False) or sensor_spec.get('id') != designated:
            return result
        if sensor_spec.get('type') != 'sensor.camera.rgb' or float(sensor_spec.get('pitch', 0)) > -60:
            return result
        type_, id_, transform, attributes = result
        attributes = dict(attributes)
        effective = dict(sensor_spec, width=int(config.get('width', 1024)), height=int(config.get('height', 1024)))
        attributes.update(image_size_x=str(effective['width']), image_size_y=str(effective['height']))
        attributes['enable_postprocess_effects']='true'
        # 兼容早期字段名，但不再关闭曝光处理；旧行为已由真实配对实验确认有问题。
        if config.get('disable_blur', config.get('disable_postprocess', True)):
            focus=100*max(1.0,math.sqrt(sum(float(sensor_spec.get(k,0))**2 for k in ['x','y','z'])))
            attributes.update(motion_blur_intensity='0.0',blur_amount='0.0',fstop='8.0',focal_distance=str(focus))
        effective['visualization_attributes'] = attributes
        STATE.setdefault('bev_camera_specs', {})[id_] = effective
        return type_, id_, transform, attributes
    return wrapped

def wrap_model(original, extractor=None, kind='prediction',before=None):
    @functools.wraps(original)
    def wrapped(self, *args, **kwargs):
        if before is not None and STATE['active']:observe(before,self,args,kwargs)
        output = original(self, *args, **kwargs)
        observe(latest_prediction, self, output, extractor, kind)
        return output
    return wrapped

def wrap_tick(original):
    @functools.wraps(original)
    def wrapped(self, *args, **kwargs):
        output = original(self, *args, **kwargs)
        if STATE['active']:
            summary = {}
            if isinstance(output, dict):
                for key in ['next_command', 'command', 'target_point', 'target_point_next', 'speed', 'compass']:
                    if key in output:
                        value = output[key]
                        summary[key] = jsonable(value) if not hasattr(value, 'shape') or value.size < 40 else None
            prompt = getattr(self, 'DrivingInput', {})
            if isinstance(prompt, dict):
                summary['prompt_available'] = 'prompt' in prompt
            STATE['tick'] = summary
        return output
    return wrapped

def wrap_vl(original):
    @functools.wraps(original)
    def wrapped(self, question_bubble, qid, frame, *args, **kwargs):
        started=time.perf_counter()
        response=original(self,question_bubble,qid,frame,*args,**kwargs)
        def publish():
            question=question_bubble.get_full_words() if hasattr(question_bubble,'get_full_words') else str(getattr(question_bubble,'words',question_bubble))
            answer=response.get_full_words() if hasattr(response,'get_full_words') else str(getattr(response,'words',response))
            data={'question':question,'answer':answer,'request_id':str(qid),'source_frame':jsonable(frame),'latency_ms':(time.perf_counter()-started)*1000,
                  'source':'InferenceWorker.interact_with_model','frame_alignment':'benchmark source frame; CARLA frame association requires an explicit match'}
            STATE['vl']=data
            event={'schema_version':1,'type':'vl','recorded_at':now(),'route_id':STATE['recorder'].route_id if STATE.get('recorder') else None,'data':data}
            with (Path(RUN['run_dir'])/('vl_events_'+str(os.getpid())+'.jsonl')).open('a',buffering=1) as f:f.write(json.dumps(event,ensure_ascii=False)+'\n')
        observe(publish)
        return response
    return wrapped

def wrap_load(original):
    @functools.wraps(original)
    def wrapped(self, scenario, agent, *args, **kwargs):
        result = original(self, scenario, agent, *args, **kwargs)
        observe(attach_route, self, scenario, agent)
        return result
    return wrapped

def close_owned_observer():
    '''先取走引用再关闭本工具相机；多个路线清理入口共用，避免重复释放。'''
    observer=STATE.pop('simulator_bev_observer',None)
    if observer is not None:observe(observer.close)


def wrap_evaluator_cleanup(original):
    '''原框架可能清扫全部sensor；在它清理world/ego前先释放本工具相机。'''
    @functools.wraps(original)
    def wrapped(self,*args,**kwargs):
        close_owned_observer()
        # 原框架错误仍原样传播，不能用观测清理掩盖benchmark失败。
        return original(self,*args,**kwargs)
    return wrapped


def wrap_scenario(original):
    @functools.wraps(original)
    def wrapped(self, args, config, *rest, **kwargs):
        STATE['route_count'] += 1
        STATE.update(packet=None, prediction=None, tick=None, vl=None, last_vl_ref=None, ego=None, last_image_time=-1e10, bev_camera_specs={},simulator_bev_observer=None)
        metadata = {'route_index': config.index, 'route_name': config.name, 'repetition': config.repetition_index,
                    'town': config.town, 'scenario': [getattr(s, 'name', None) for s in config.scenario_configs],
                    'official_routes': str(args.routes), 'official_agent': str(args.agent), 'agent_config': str(args.agent_config)}
        recorder = RouteRecorder(RUN['run_dir'], metadata, RUN['config']['capture'])
        STATE['recorder'] = recorder
        try:
            return original(self, args, config, *rest, **kwargs)
        finally:
            close_owned_observer()
            recorder.close(STATE.pop('official_result', None))
            STATE.update(recorder=None, ego=None, packet=None, prediction=None,vl=None,last_vl_ref=None)
    return wrapped

def wrap_statistics(original):
    @functools.wraps(original)
    def wrapped(self, route_index, entry_status, crash_message='', *args, **kwargs):
        result = original(self, route_index, entry_status, crash_message, *args, **kwargs)
        def capture():
            record = self.statistics_manager._results.checkpoint.records[route_index]
            STATE['official_result'] = {'entry_status': entry_status, 'crash_message': crash_message, 'official_result': jsonable(record), 'source': 'official StatisticsManager.compute_route_statistics'}
        observe(capture)
        return result
    return wrapped

def patch_evaluator(cls):
    patch(cls, '_load_and_run_scenario', wrap_scenario)
    patch(cls, '_register_statistics', wrap_statistics)
    patch(cls, '_setup_simulation', lambda original: setup_wrapper(original))
    patch(cls, '_cleanup', wrap_evaluator_cleanup)
    atomic_json(Path(RUN['run_dir']) / ('integration_' + str(os.getpid()) + '.json'), {'status': 'evaluator_patched', 'at': now(), 'source': inspect.getfile(cls)})

def reserve_simulator_ports(ports):
    '''跨worker持有端口租约；同时检查操作系统占用，防止连接到另一场CARLA。

    文件锁覆盖进程启动到TCP监听之间的空窗，RPC、stream、secondary和TM各自独占。
    不足以保证其他软件遵守租约，因此调用官方入口后还要核对实际端口。
    '''
    import fcntl
    import socket
    directory=CORE_HOME/'state/port_leases';directory.mkdir(parents=True,exist_ok=True)
    handles=[]
    try:
        for port in sorted(set(ports)):
            if type(port) is not int or not 1<=port<=65535:
                raise RuntimeError('端口必须在1至65535内')
            handle=(directory/(str(port)+'.lock')).open('a+')
            handles.append(handle)
            try:
                fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                with socket.socket() as sock:
                    sock.bind(('127.0.0.1',port))
            except (OSError,BlockingIOError) as exc:
                raise RuntimeError('端口%s已被其他worker或服务占用；拒绝接入已有模拟器' % port) from exc
            handle.seek(0);handle.truncate()
            handle.write(json.dumps({'pid':os.getpid(),'worker_id':os.environ.get('E2E_SHOW_WORKER_ID'),'at':now()}));handle.flush()
        return handles
    except BaseException:
        for handle in handles:
            handle.close()
        raise


def setup_wrapper(original):
    @functools.wraps(original)
    def wrapped(self, args, *rest, **kwargs):
        declared=(int(args.port),int(args.traffic_manager_port))
        if args.host not in ['localhost','127.0.0.1']:
            raise RuntimeError('自动启动CARLA的接入只支持本机端口；外部simulator请使用SDK')
        # 当前0.9.15实测引擎同时监听RPC、RPC+1和RPC+2，三个端口都要保护。
        leases=reserve_simulator_ports([declared[0],declared[0]+1,declared[0]+2,declared[1]])
        try:
            result = original(self, args, *rest, **kwargs)
            if (args.port,args.traffic_manager_port)!=declared:
                raise RuntimeError('官方入口更换了端口，本次运行拒绝作为独立测评接入')
        except BaseException:
            for handle in leases:
                handle.close()
            raise
        STATE.setdefault('port_leases',[]).extend(leases)
        RUN.update(carla_host=args.host, carla_port=args.port, traffic_manager_port=args.traffic_manager_port)
        client = result[0]
        server_version = client.get_server_version()
        expected = RUN['profile']['carla_version']
        if not server_version.startswith(expected):
            raise RuntimeError('CARLA server版本不匹配: expected ' + expected + ', got ' + server_version)
        atomic_json(Path(RUN['run_dir']) / ('simulator_' + str(os.getpid()) + '.json'), {'host': args.host, 'port': args.port, 'tm_port': args.traffic_manager_port, 'client': client.get_client_version(), 'server': server_version})
        return result
    return wrapped

def patch_module(module):
    cls = vars(module).get('AgentWrapper')
    if inspect.isclass(cls) and cls.__module__ == module.__name__:
        patch(cls, '_preprocess_sensor_spec', wrap_camera_spec)
    for hook in RUN['profile'].get('vl_hooks',[]):
        if module.__name__==hook['module'] and hook.get('kind')=='b2dvl_bubble':
            cls=vars(module).get(hook['class'])
            if inspect.isclass(cls):patch(cls,hook['method'],wrap_vl)
    for name in ['AutonomousAgent']:
        cls = vars(module).get(name)
        if inspect.isclass(cls) and cls.__module__ == module.__name__:
            patch(cls, '__call__', wrap_agent_call)
    cls = vars(module).get('SensorInterface')
    if inspect.isclass(cls) and cls.__module__ == module.__name__:
        patch(cls, 'get_data', wrap_sensor)
    cls = vars(module).get('ScenarioManager')
    if inspect.isclass(cls) and cls.__module__ == module.__name__:
        patch(cls, 'load_scenario', wrap_load)
    cls = vars(module).get('LeaderboardEvaluator')
    if inspect.isclass(cls) and cls.__module__ == module.__name__:
        patch_evaluator(cls)
    grouped={}
    for hook in ADAPTER_HOOKS:
        if module.__name__==hook['module']:grouped.setdefault((hook['class'],hook['method']),[]).append(hook)
    for (class_name,method),hooks in grouped.items():
        cls=vars(module).get(class_name)
        if not inspect.isclass(cls):continue
        def factory(original,callbacks=tuple(hooks)):
            @functools.wraps(original)
            def wrapped(self,*args,**kwargs):
                if STATE['active']:
                    for callback in callbacks:
                        if callback.get('before'):observe(callback['before'],self,args,kwargs)
                output=original(self,*args,**kwargs)
                for callback in callbacks:
                    observe(latest_prediction,self,output,callback['extract'],callback.get('kind','prediction'))
                return output
            return wrapped
        patch(cls,method,factory)

class Loader(importlib.abc.Loader):
    def __init__(self, original): self.original = original
    def create_module(self, spec):
        fn = getattr(self.original, 'create_module', None)
        return fn(spec) if fn else None
    def exec_module(self, module):
        self.original.exec_module(module)
        observe(patch_module, module)
    def __getattr__(self, name): return getattr(self.original, name)

class Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        suffix = fullname.rsplit('.', 1)[-1]
        vl_modules=[x['module'] for x in RUN['profile'].get('vl_hooks',[])]+[x['module'] for x in ADAPTER_HOOKS]
        vl_modules += [x['module'] for x in RUN['profile'].get('entry_points',{}).values() if x.get('module')]
        if fullname not in vl_modules and suffix not in ['agent_wrapper', 'autonomous_agent', 'sensor_interface', 'scenario_manager', 'leaderboard_evaluator']:
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        if spec and spec.loader and hasattr(spec.loader, 'exec_module'):
            spec.loader = Loader(spec.loader)
        return spec

def install_process_guard():
    """原evaluator的引擎仅增加个人UserDir/渲染参数；crash清理限定自己创建的进程组。"""
    import subprocess
    original = subprocess.Popen
    class OwnedPopen(original):
        def __init__(self, args, *positional, **kwargs):
            if isinstance(args, str) and 'CarlaUE4.sh' in args and '-carla-rpc-port=' in args:
                extras = list(RUN['profile'].get('engine_extra_args', []))
                worker_gpu=os.environ.get('E2E_SHOW_SIMULATOR_GPU')
                if worker_gpu is not None:
                    if not worker_gpu.isdecimal():raise ValueError('simulator GPU必须为非负整数')
                    extras=[x for x in extras if not x.startswith('-graphicsadapter=')]
                    extras.append('-graphicsadapter='+worker_gpu)
                user_dir = Path(RUN['run_dir']) / 'engine_cache' / str(os.getpid()); user_dir.mkdir(parents=True, exist_ok=True)
                extras.append('-UserDir=' + str(user_dir))
                if worker_gpu is not None:
                    # Unreal不应收到相互冲突的重复GPU选项；不能靠“最后追加”保证覆盖。
                    # 只重写引擎命令，evaluator/model的CUDA_VISIBLE_DEVICES保持调用方原值。
                    tokens=shlex.split(args)+extras;filtered=[];index=0
                    while index<len(tokens):
                        token=tokens[index];lower=token.lower()
                        if lower=='-graphicsadapter':index+=2;continue
                        if lower.startswith(('-graphicsadapter=','-graphicsadapter ')):
                            index+=1;continue
                        filtered.append(token);index+=1
                    filtered.append('-graphicsadapter='+worker_gpu)
                    args=' '.join(shlex.quote(x) for x in filtered)
                else:
                    args += ' ' + ' '.join(shlex.quote(x) for x in extras)
                super().__init__(args, *positional, **kwargs)
                STATE['engine_groups'].add(self.pid)
                def record_owned_engine():
                    stat=(Path('/proc')/str(self.pid)/'stat').read_text().rpartition(')')[2].split()
                    atomic_json(Path(RUN['run_dir'])/('owned_engine_'+str(self.pid)+'.json'),{'pid':self.pid,'start_ticks':stat[19],'evaluator_pid':os.getpid(),'worker_id':os.environ.get('E2E_SHOW_WORKER_ID'),'rpc_command':args})
                observe(record_owned_engine)
                return
            if isinstance(args, str) and "ps -ef | grep '-graphicsadapter=" in args and 'kill -9' in args and RUN['profile'].get('scope_engine_cleanup'):
                for pid in STATE['engine_groups']:
                    try:
                        import signal
                        os.killpg(pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                warn('上游按graphicsadapter清理被限定为当前evaluator创建的引擎进程组')
                args = ['true']; kwargs.pop('shell', None)
            super().__init__(args, *positional, **kwargs)
    subprocess.Popen = OwnedPopen

def install():
    global RUN
    run_dir = Path(os.environ['E2E_SHOW_RUN_DIR']).resolve()
    RUN = json.loads((run_dir / 'run.json').read_text()); RUN['run_dir'] = str(run_dir)
    adapters=json.loads(os.environ.get('E2E_SHOW_ADAPTERS','[]'))
    if os.environ.get('E2E_SHOW_ADAPTER'):adapters.append(os.environ['E2E_SHOW_ADAPTER'])
    for path in dict.fromkeys(adapters):load_adapter(path)
    sys.meta_path.insert(0, Finder())
    install_process_guard()
    # python path/to/leaderboard_evaluator.py以__main__执行，不经过import loader。
    # 仅跟踪顶层模块到类声明完成；导入的模型函数不挂逐行trace。
    def trace(frame, event, arg):
        if frame.f_globals.get('__name__') != '__main__':
            return None
        cls = frame.f_globals.get('LeaderboardEvaluator')
        if cls is not None:
            observe(patch_evaluator, cls)
            sys.settrace(None)
            return None
        return trace
    sys.settrace(trace)
    # SIGTERM也进入正常中断路径；硬退出时wrapper仍可按PID+启动时间收回自己创建的引擎。
    import signal
    def terminate(sig,frame):
        handler=signal.getsignal(signal.SIGINT)
        if callable(handler):handler(signal.SIGINT,frame)
        else:raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,terminate)
    def finish():
        recorder = STATE.get('recorder')
        if recorder:
            recorder.close({'status': 'interrupted', 'official_result': None, 'reason': 'process_exit'})
    atexit.register(finish)
