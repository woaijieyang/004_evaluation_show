'''BEV 的 GT 投影、历史记录兼容和高清采集回归；合成数据仅用于协议验证。'''
import copy
import importlib.util
import io
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from test_pipeline import environment, record
from b2d_show import integration


def presentation():
    assert importlib.util.find_spec('b2d_show.presentation'), '缺少共享 BEV 标注模块'
    from b2d_show import presentation
    return presentation


def spec(**kwargs):
    return dict(type='sensor.camera.rgb', id='bev', x=0, y=0, z=50,
                pitch=-90, yaw=0, roll=0, width=512, height=512, fov=50, **kwargs)


def test_legacy_ego_origin_is_projected_to_image_center():
    p = presentation()
    overlay = p.ego_overlay({'sensors': [spec()]}, {}, 'bev')
    assert overlay['kind'] == 'position'
    assert overlay['center'] == pytest.approx([.5, .5])
    assert overlay['source'] == 'CARLA ego GT'
    assert p.ego_overlay({'sensors': []}, {}, 'bev') is None


def test_camera_extrinsic_moves_marker_and_bbox_uses_actual_dimensions():
    p = presentation()
    sensor = spec(); sensor['x'] = 10
    frame = {'ego_box': {'vertices': [[x, y, 1] for x, y in
                                    [(-2, -1), (-2, 1), (2, 1), (2, -1)]]}}
    overlay = p.ego_overlay({'sensors': [sensor]}, frame, 'bev')
    assert overlay['kind'] == 'bbox'
    assert len(overlay['polygon']) == 4
    assert overlay['center'][1] > .5
    sensor['yaw'] = 90
    rotated = p.ego_overlay({'sensors': [sensor]}, frame, 'bev')
    assert rotated['center'] != overlay['center']


def test_red_box_is_visible_and_original_image_unchanged(tmp_path):
    p = presentation(); path = tmp_path/'raw.jpg'
    Image.new('RGB', (512, 512), '#808080').save(path)
    original = path.read_bytes()
    image = p.bev_image(path, p.ego_overlay({'sensors': [spec()]}, {}, 'bev'))
    pixels = np.asarray(image)
    red = (pixels[..., 0] > 180) & (pixels[..., 1] < 80) & (pixels[..., 2] < 100)
    assert red.sum() > 150
    assert image.size == (1024, 1024)
    assert path.read_bytes() == original


def test_hd_override_is_limited_to_designated_visualization_camera(monkeypatch):
    factory = getattr(integration, 'wrap_camera_spec', None)
    assert callable(factory), '未接入官方相机预处理入口'
    monkeypatch.setattr(integration, 'RUN', {'config': {'capture': {
        'bev_camera': {'enabled': True, 'sensor_id': 'bev', 'width': 1024,
                       'height': 1024, 'disable_postprocess': True}}}})
    class Wrapper:
        def original(self, sensor):
            return sensor['type'], sensor['id'], object(), {'image_size_x': str(sensor['width'])}
    wrapper = Wrapper(); fn = factory(Wrapper.original)
    sensor = spec(); untouched = copy.deepcopy(sensor)
    output = fn(wrapper, sensor)
    assert sensor == untouched
    assert output[3]['image_size_x'] == '1024'
    assert output[3]['enable_postprocess_effects'] == 'true'
    assert output[3]['motion_blur_intensity'] == '0.0'
    assert float(output[3]['focal_distance']) == pytest.approx(5000)
    sensor['id'] = 'CAM_FRONT'
    assert fn(wrapper, sensor)[3] == {'image_size_x': '512'}


def test_bev_record_keeps_1024_pixels_while_main_limit_stays_640(environment):
    from b2d_show.storage import RouteRecorder, connect_route
    cfg = environment['capture']; cfg['bev_max_width'] = 1024; cfg['bev_jpeg_quality'] = 95
    r = RouteRecorder(Path(environment['storage_root'])/'run_a', {'route_index': 9}, cfg)
    image = np.zeros((1024, 1024, 3), dtype=np.uint8)
    r.submit({'carla_frame': 9, 'sim_time': 0}, {'bev': (9, image)})
    r.close(); conn = connect_route(r.path)
    asset = dict(conn.execute('SELECT * FROM assets').fetchone()); conn.close()
    assert (asset['width'], asset['height']) == (1024, 1024)


def test_http_held_bev_and_offline_use_same_presentation(environment):
    import threading
    import urllib.request
    import zipfile
    from b2d_show.common import atomic_json
    from b2d_show.storage import RouteRecorder
    from b2d_show.server import ShowServer
    from b2d_show.video import export_task_archive
    p = presentation(); cfg = environment
    rec = RouteRecorder(Path(cfg['storage_root'])/'run_a', {'route_index': 8}, cfg['capture'])
    rec.update(sensors=[spec()])
    pixels = np.full((512, 512, 3), 100, np.uint8)
    rec.submit({'carla_frame': 10, 'sim_time': 0}, {'bev': (10, pixels)})
    rec.submit({'carla_frame': 11, 'sim_time': .05})
    rec.close()
    server = ShowServer(cfg); thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        base = 'http://127.0.0.1:'+str(server.server_address[1])+'/api/runs/run_a/routes/'+rec.route_id
        with urllib.request.urlopen(base+'/assets/1?view=bev-v1') as response:
            rendered = response.read()
            assert response.headers['Content-Type'] == 'image/png'
        assert Image.open(io.BytesIO(rendered)).size == (1024, 1024)
        result = export_task_archive(rec.run_dir); assert result['status'] == 'ready'
        with zipfile.ZipFile(rec.run_dir/'exports/task-replay.zip') as archive:
            data = archive.read('routes/'+rec.route_id+'/images/000000000_0.bev.png')
            assert data == rendered
            assert b'bev.png' in archive.read('routes/'+rec.route_id+'/data.js')
    finally:
        server.shutdown(); server.server_close(); server.exports.shutdown(); thread.join()
