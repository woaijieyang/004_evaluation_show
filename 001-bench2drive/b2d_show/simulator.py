"""模拟器观测模块：相机分类、独立俯视RGB、GT投影与展示副本。"""
import io
import json
import math
import re
from functools import lru_cache
from pathlib import Path
from collections import deque
import threading
from .common import within,normalize_simulator_bev


class SimulatorBEV:
    '''在ego上方注册专用CARLA RGB相机，不调用tick或修改world设置。

    回调输入为carla.Image，raw_data是(H,W,4)的BGRA字节。
    仅保留最近4张RGB快照；sample(max_frame)只交出不晚于当前动作的源帧。
    相机与ego刚性连接，spec为ego局部外参，供本车GT box的同一投影逻辑使用。
    '''
    sensor_id='simulator_top_down'

    def __init__(self,world,ego,config=None):
        config=normalize_simulator_bev({} if config is None else config)
        self._lock=threading.Lock()
        self._frames=deque(maxlen=4)
        self._last_written=-1
        self._closed=False
        self.sensor=None
        self.spec={'id':self.sensor_id,'type':'sensor.camera.rgb','role':'simulator_visualization',
                   'source':'CARLA dedicated observer','x':0.,'y':0.,'z':float(config['height_m']),
                   'pitch':-90.,'yaw':0.,'roll':0.,'width':int(config['width']),
                   'height':int(config['height']),'fov':float(config['fov'])}
        if not config['enabled']:return
        # 先校验预算与开关，再导入CARLA或申请相机渲染资源。
        import carla
        blueprint=world.get_blueprint_library().find('sensor.camera.rgb')
        for key,value in {'image_size_x':self.spec['width'],'image_size_y':self.spec['height'],
                          'fov':self.spec['fov'],'sensor_tick':1./float(config['image_hz'])}.items():
            blueprint.set_attribute(key,str(value))
        # 只去除运动/景深模糊，不关闭曝光或tone mapping。
        for key,value in {'motion_blur_intensity':'0','motion_blur_max_distortion':'0',
                          'blur_amount':'0','blur_radius':'0'}.items():
            if blueprint.has_attribute(key):blueprint.set_attribute(key,value)
        transform=carla.Transform(carla.Location(x=0.,y=0.,z=self.spec['z']),carla.Rotation(pitch=-90.))
        try:
            self.sensor=world.spawn_actor(blueprint,transform,attach_to=ego)
            self.sensor.listen(self._receive)
        except BaseException:
            self.close()
            raise

    def _receive(self,image):
        '''CARLA回调只复制像素；不查询/控制车辆，也不等待Agent或磁盘。

        BGRA(H,W,4)→RGB(H,W,3)，uint8；frame/timestamp保留模拟器真实值。
        '''
        import numpy as np
        rgb=np.frombuffer(image.raw_data,dtype=np.uint8).reshape(image.height,image.width,4)[:,:,:3][:,:,::-1].copy()
        sample={'frame':int(image.frame),'sim_time':float(image.timestamp),'rgb':rgb}
        with self._lock:
            if not self._closed:self._frames.append(sample)

    def sample(self,max_frame):
        '''返回尚未写入、且源frame≤动作frame的最新图像；没有则返回None。

        不等待未来回调；异步相机可落后于Agent，前端按其真实源帧显示复用。
        '''
        with self._lock:
            candidates=[s for s in self._frames if self._last_written<s['frame']<=max_frame]
            if not candidates:return None
            sample=max(candidates,key=lambda s:s['frame'])
            self._last_written=sample['frame']
            return sample

    def close(self):
        '''只销毁本实例创建的相机，重复调用安全；不操作Agent相机或其他actor。'''
        with self._lock:
            if self._closed:return
            self._closed=True
            self._frames.clear()
        sensor=self.sensor
        if sensor is not None and sensor.is_alive:
            try:sensor.stop()
            finally:
                if sensor.is_alive:sensor.destroy()

def is_bev(sensor_id,spec=None):
    '''识别项目约定的俯视相机 ID；不把网络的 BEV feature 当作相机。'''
    spec=spec or {}
    try:pitch=float(spec.get('pitch',0))
    except (ValueError,TypeError):pitch=0
    return spec.get('role')=='simulator_visualization' or pitch<=-60 or bool(re.search(r'(^bev$|bird.?eye|top.?down)',sensor_id,re.I))


def sensor_spec(metadata,sensor_id):
    '''按采集元数据查外参；有效可视化规格优先于Agent原声明。'''
    specs=(metadata.get('visualization_sensors') or [])+(metadata.get('sensors') or [])
    return next((s for s in specs if s.get('id')==sensor_id),{})


def camera_description(sensor_id,spec=None):
    '''在线、离线、视频共用相机角色/方向，不依赖模型名或固定相机数量。'''
    spec=spec or {}
    names=['FRONT','FRONT RIGHT','RIGHT','REAR RIGHT','REAR','REAR LEFT','LEFT','FRONT LEFT']
    chinese={'FRONT':'前视','FRONT RIGHT':'右前','RIGHT':'右视','REAR RIGHT':'右后','REAR':'后视','REAR LEFT':'左后','LEFT':'左视','FRONT LEFT':'左前'}
    if is_bev(sensor_id,spec):
        return {'role':'simulator_bev','direction':'top_down','label':'TOP DOWN / 模拟器俯视 · '+sensor_id}
    configured=re.sub(r'^CAM_?','',sensor_id.upper()).replace('BACK','REAR').replace('_',' ')
    try:yaw=float(spec['yaw'])
    except (KeyError,TypeError,ValueError):yaw=None
    # 有效外参表示真实安装朝向；ID仍原样显示，但不能覆盖相机实际朝向。
    # 缺失外参时才按常见ID识别，无法识别则明确标为unknown。
    direction=names[round((yaw%360)/45)%8] if yaw is not None and math.isfinite(yaw) else configured if configured in chinese else None
    label=(direction+' / '+chinese[direction]+' · '+sensor_id) if direction in chinese else sensor_id+' · 方向未标注'
    return {'role':'agent_camera','direction':direction.lower().replace(' ','_') if direction else 'unknown','label':label}


def rotation(spec):
    '''返回 CARLA 局部坐标到父坐标的旋转矩阵，shape=(3,3)。'''
    p, y, r = [math.radians(float(spec.get(k, 0))) for k in ('pitch', 'yaw', 'roll')]
    cp, sp, cy, sy, cr, sr = math.cos(p), math.sin(p), math.cos(y), math.sin(y), math.cos(r), math.sin(r)
    return ((cp*cy, cy*sp*sr-sy*cr, -cy*sp*cr-sy*sr),
            (cp*sy, sy*sp*sr+cy*cr, -sy*sp*cr+cy*sr),
            (sp, -cp*sr, cp*cr))


def project(point, spec):
    '''将 ego 局部点 (x前,y右,z上) 投影为归一化像素 (u/W,v/H)。

    q=R^T(p-t) 是相机局部坐标，深度为 q_x。
    f=W/(2*tan(FOV/2))；u=f*q_y/q_x+W/2，v=-f*q_z/q_x+H/2。
    返回 None 表示点在相机后方；归一化结果适用于不同缓存分辨率。
    '''
    delta = [float(point[i])-float(spec.get(k, 0)) for i, k in enumerate(('x', 'y', 'z'))]
    matrix = rotation(spec)
    q = [sum(matrix[i][j]*delta[i] for i in range(3)) for j in range(3)]
    if q[0] <= .01:
        return None
    w, h = float(spec['width']), float(spec['height'])
    f = w/(2*math.tan(math.radians(float(spec['fov']))/2))
    return [.5+f*q[1]/q[0]/w, .5-f*q[2]/q[0]/h]


def convex_hull(points):
    '''二维凸包；把八个 GT box 顶点的投影合为外轮廓，避免顶点连线自交。'''
    points = sorted(set(tuple(p) for p in points))
    def cross(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    lower, upper = [], []
    for sequence, result in ((points, lower), (reversed(points), upper)):
        for point in sequence:
            while len(result) >= 2 and cross(result[-2], result[-1], point) <= 0:
                result.pop()
            result.append(point)
    return lower[:-1]+upper[:-1]


def ego_overlay(metadata, frame, sensor_id):
    '''有真实顶点时画投影包围框；历史记录仅画本车原点定位框，不猜车型尺寸。'''
    sensors = metadata.get('visualization_sensors') or metadata.get('sensors', [])
    spec = next((s for s in sensors if s.get('id') == sensor_id and s.get('type') == 'sensor.camera.rgb'), None)
    if not spec or not is_bev(sensor_id,spec):
        return None
    center = project([0, 0, 0], spec)
    if center is None or not all(0 <= v <= 1 for v in center):
        return None
    vertices = (frame.get('ego_box') or {}).get('vertices', [])
    polygon = [project(v, spec) for v in vertices]
    polygon = convex_hull([p for p in polygon if p is not None])
    return {'source': 'CARLA ego GT', 'center': center, 'polygon': polygon,
            'kind': 'bbox' if len(polygon) >= 3 else 'position'}


def bev_image(path, overlay=None):
    '''保持原图不变，生成 1024px 展示副本；适度锐化不能恢复历史渲染丢失的细节。'''
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    with Image.open(path) as raw:
        image = raw.convert('RGB')
    size = (1024, max(1, round(image.height*1024/image.width)))
    image = image.resize(size, Image.Resampling.LANCZOS if hasattr(Image, 'Resampling') else Image.LANCZOS)
    image = image.filter(ImageFilter.UnsharpMask(radius=1.1, percent=110, threshold=4))
    if not overlay:
        return image
    w, h = image.size; cx, cy = overlay['center'][0]*w, overlay['center'][1]*h
    draw = ImageDraw.Draw(image)
    if overlay['kind'] == 'bbox':
        points = [(u*w, v*h) for u, v in overlay['polygon']]
    else:
        # 旧记录只知道原点；固定屏幕定位范围不声称是车辆真实长宽。
        half = 32
        points = [(cx-half, cy-half), (cx+half, cy-half), (cx+half, cy+half), (cx-half, cy+half)]
    draw.line(points+[points[0]], fill='white', width=9, joint='curve')
    draw.line(points+[points[0]], fill='#f01836', width=5, joint='curve')
    fontfile = Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
    font = ImageFont.truetype(str(fontfile), 22) if fontfile.exists() else ImageFont.load_default()
    label = 'EGO GT' if overlay['kind'] == 'bbox' else 'EGO GT / POSITION'
    box = draw.textbbox((0, 0), label, font=font)
    tw = box[2]-box[0]+20; th = 34
    x = max(2, min(w-tw-2, min(p[0] for p in points)))
    y = max(2, min(h-th-2, min(p[1] for p in points)-th-5))
    draw.rounded_rectangle((x, y, x+tw, y+th), radius=5, fill='#c90b28', outline='white', width=2)
    draw.text((x+10, y+3), label, fill='white', font=font)
    return image


def asset_overlay(route, asset, conn=None):
    '''读取图像采集时的 frame，而不是当前滑动条 frame，避免复用旧图时框漂移。'''
    from .storage import connect_route
    owned = conn is None
    conn = conn or connect_route(route)
    try:
        row = conn.execute('SELECT payload FROM frames WHERE seq=?', (asset['seq'],)).fetchone() if conn else None
        metadata = json.loads((Path(route)/'route.json').read_text())
        return ego_overlay(metadata, json.loads(row[0]) if row else {}, asset['sensor_id'])
    finally:
        if owned and conn:
            conn.close()


@lru_cache(maxsize=8)
def _cached_png(path, modified_ns, overlay_json):
    '''小型有界内存缓存；反复拖动回放不重复锐化编码，不产生磁盘中间文件。'''
    buffer = io.BytesIO()
    bev_image(path, json.loads(overlay_json)).save(buffer, 'PNG', compress_level=3)
    return buffer.getvalue()


def bev_png(route, asset, conn=None):
    '''实时、离线 ZIP 和视频共用相同投影与增强逻辑。'''
    path = within(route, Path(route)/asset['path'], True)
    overlay = asset_overlay(route, asset, conn)
    return _cached_png(str(path), path.stat().st_mtime_ns, json.dumps(overlay, sort_keys=True))
