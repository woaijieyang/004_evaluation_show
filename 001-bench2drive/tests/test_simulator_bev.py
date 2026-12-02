'''独立模拟器相机的生命周期与帧对齐；不把fixture当作真实CARLA测评。'''
import sys
from types import SimpleNamespace
import numpy as np
import pytest


def test_owned_observer_closes_before_framework_sweeps_sensors(monkeypatch,tmp_path):
    from b2d_show import integration
    events=[]
    observer=SimpleNamespace(alive=True)
    def close():
        events.append('observer.close');observer.alive=False
    observer.close=close
    monkeypatch.setattr(integration,'STATE',{'simulator_bev_observer':observer,'warnings':set()})
    monkeypatch.setattr(integration,'RUN',{'run_dir':str(tmp_path)})
    class Framework:
        def _cleanup(self):
            events.append('framework.cleanup')
            if observer.alive:events.append('framework.destroyed_observer')
            return 'original result'
    integration.patch_evaluator(Framework)
    assert Framework()._cleanup()=='original result'
    assert events==['observer.close','framework.cleanup']
    assert integration.STATE.get('simulator_bev_observer') is None
    Framework()._cleanup()
    assert events.count('observer.close')==1,'多处cleanup不能重复释放本工具相机'


def test_observer_cleanup_error_does_not_hide_framework_cleanup_error(monkeypatch,tmp_path):
    from b2d_show import integration
    events=[]
    def close():
        events.append('observer.close');raise RuntimeError('observer failure')
    monkeypatch.setattr(integration,'STATE',{'simulator_bev_observer':SimpleNamespace(close=close),'warnings':set()})
    monkeypatch.setattr(integration,'RUN',{'run_dir':str(tmp_path)})
    class Framework:
        def _cleanup(self):
            events.append('framework.cleanup');raise RuntimeError('framework failure')
    integration.patch_evaluator(Framework)
    with pytest.raises(RuntimeError,match='framework failure'):Framework()._cleanup()
    assert events==['observer.close','framework.cleanup']
    assert any('observer failure' in message for message in integration.STATE['warnings'])


@pytest.mark.parametrize('key,value',[('width',50000),('height',True),('image_hz',0),('height_m',float('nan')),('fov',180)])
def test_observer_invalid_configuration_fails_before_accessing_world(monkeypatch,key,value):
    from b2d_show.simulator import SimulatorBEV
    monkeypatch.setitem(sys.modules,'carla',SimpleNamespace())
    def unexpected():pytest.fail('非法相机配置不应访问模拟器或申请渲染资源')
    world=SimpleNamespace(get_blueprint_library=unexpected)
    config={'width':1024,'height':1024,'height_m':50,'fov':70,'image_hz':4,key:value}
    with pytest.raises(ValueError):SimulatorBEV(world,object(),config)


def test_disabled_observer_does_not_access_world_or_carla():
    from b2d_show.simulator import SimulatorBEV
    observer=SimulatorBEV(None,None,{'enabled':False})
    assert observer.sensor is None and observer.sample(10) is None
    observer.close();observer.close()


def test_partial_observer_configuration_uses_shared_safe_defaults(monkeypatch):
    from b2d_show.simulator import SimulatorBEV
    attributes={}
    sensor=SimpleNamespace(is_alive=True,listen=lambda callback:None,stop=lambda:None)
    sensor.destroy=lambda:setattr(sensor,'is_alive',False)
    bp=SimpleNamespace(set_attribute=lambda k,v:attributes.update({k:v}),has_attribute=lambda _:False)
    world=SimpleNamespace(get_blueprint_library=lambda:SimpleNamespace(find=lambda _:bp),spawn_actor=lambda *a,**k:sensor)
    monkeypatch.setitem(sys.modules,'carla',SimpleNamespace(Location=lambda **k:k,Rotation=lambda **k:k,Transform=lambda *a:a))
    observer=SimulatorBEV(world,object(),{'image_hz':2})
    assert observer.spec['width']==1024 and attributes['sensor_tick']=='0.5'
    observer.close()


def test_observer_never_ticks_or_writes_agent_packet(monkeypatch):
    from b2d_show.simulator import SimulatorBEV
    class Sensor:
        is_alive=True
        stops=0
        destroys=0
        def listen(self,callback):self.callback=callback
        def stop(self):self.stops+=1
        def destroy(self):self.destroys+=1;self.is_alive=False
    sensor=Sensor()
    class Blueprint:
        def set_attribute(self,*args):pass
        def has_attribute(self,*args):return False
    class World:
        def get_blueprint_library(self):return SimpleNamespace(find=lambda _:Blueprint())
        def spawn_actor(self,bp,transform,attach_to):
            assert attach_to.id==73
            return sensor
        def tick(self):raise AssertionError('observer不得推进仿真')
        def apply_settings(self,*args):raise AssertionError('observer不得修改同步模式')
    def xyz(**kw):return SimpleNamespace(**kw)
    monkeypatch.setitem(sys.modules,'carla',SimpleNamespace(Location=xyz,Rotation=xyz,Transform=lambda *args:args))
    observer=SimulatorBEV(World(),SimpleNamespace(id=73),{'width':128,'height':128,'height_m':50,'fov':70,'image_hz':4})
    for frame in [9,11]:
        image=SimpleNamespace(frame=frame,timestamp=frame/20,width=2,height=2,raw_data=bytes([1,2,3,255])*4)
        sensor.callback(image)
    first=observer.sample(10)
    assert first['frame']==9
    assert first['rgb'].shape==(2,2,3)
    assert first['rgb'][0,0].tolist()==[3,2,1]
    assert observer.sample(10) is None
    assert observer.sample(11)['frame']==11
    assert observer.spec['role']=='simulator_visualization'
    observer.close();observer.close()
    assert sensor.stops==1 and sensor.destroys==1


def test_listen_failure_destroys_only_new_sensor(monkeypatch):
    import pytest
    from b2d_show.simulator import SimulatorBEV
    destroyed=[]
    class Sensor:
        is_alive=True
        def listen(self,cb):raise RuntimeError('listener rejected')
        def stop(self):pass
        def destroy(self):destroyed.append(self)
    sensor=Sensor()
    bp=SimpleNamespace(set_attribute=lambda *a:None,has_attribute=lambda *a:False)
    world=SimpleNamespace(get_blueprint_library=lambda:SimpleNamespace(find=lambda _:bp),spawn_actor=lambda *a,**kw:sensor)
    monkeypatch.setitem(sys.modules,'carla',SimpleNamespace(Location=lambda **k:k,Rotation=lambda **k:k,Transform=lambda *a:a))
    with pytest.raises(RuntimeError,match='listener rejected'):
        SimulatorBEV(world,SimpleNamespace(id=4),{'width':128,'height':128,'height_m':50,'fov':70,'image_hz':4})
    assert destroyed==[sensor]


def test_agent_control_identity_and_input_packet_are_preserved(monkeypatch):
    from b2d_show import integration
    vector=SimpleNamespace(x=0.,y=0.,z=0.)
    transform=SimpleNamespace(location=vector,rotation=SimpleNamespace(yaw=0.,pitch=0.,roll=0.))
    ego=SimpleNamespace(id=73,type_id='vehicle.test',get_transform=lambda:transform,get_velocity=lambda:vector,
        bounding_box=SimpleNamespace(get_local_vertices=lambda:[vector]*8),is_at_traffic_light=lambda:False,
        get_traffic_light_state=lambda:'Green')
    world=SimpleNamespace(get_snapshot=lambda:SimpleNamespace(frame=10,timestamp=SimpleNamespace(elapsed_seconds=.5)),get_actors=lambda:[])
    packet={'CAM_FRONT':(10,np.zeros((2,2,4),dtype=np.uint8))}
    written=[]
    observer=SimpleNamespace(sensor_id='simulator_top_down',sample=lambda frame:{'frame':9,'sim_time':.45,'rgb':np.zeros((2,2,3),dtype=np.uint8)})
    state={'recorder':SimpleNamespace(submit=lambda payload,images:written.append((payload,images))),
           'ego':ego,'sensor_specs':{'CAM_FRONT':{'type':'sensor.camera.rgb'}},'simulator_bev_observer':observer,
           'last_image_time':-1e10,'warnings':set()}
    monkeypatch.setattr(integration,'STATE',state)
    monkeypatch.setattr(integration,'RUN',{'config':{'capture':{'actor_radius_m':50,'max_actors':10,'image_hz':4,'max_camera_width':640,'max_cameras':8}}})
    monkeypatch.setattr(integration,'world_context',lambda:world)
    control=SimpleNamespace(throttle=.2,steer=0.,brake=0.,hand_brake=False,reverse=False,gear=1,manual_gear_shift=False)
    def original(agent):
        integration.STATE['packet']=packet
        return control
    assert integration.wrap_agent_call(original)(object()) is control
    assert list(packet)==['CAM_FRONT']
    payload,images=written[0]
    assert set(images)=={'CAM_FRONT','simulator_top_down'}
    assert set(payload['sensor_frames'])=={'CAM_FRONT'}
    assert payload['simulator_bev']['sensor_frame']==9
    assert payload['control']['throttle']==.2
