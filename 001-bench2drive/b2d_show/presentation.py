'''BEV 展示：相机几何、GT 本车标注和图像增强；不改原始观测或模型输出。'''
import io
import json
import math
import re
from functools import lru_cache
from pathlib import Path

from .common import within


def is_bev(sensor_id):
    '''识别项目约定的俯视相机 ID；不把网络的 BEV feature 当作相机。'''
    return bool(re.search(r'(^bev$|bird.?eye|top.?down)', sensor_id, re.I))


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
    if not spec or not is_bev(sensor_id):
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


@lru_cache(maxsize=24)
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
