'''独立模拟器俯视RGB观测：只供可视化，不进入Agent的传感器接口。'''
from collections import deque
import threading


class SimulatorBEV:
    '''在ego上方注册专用CARLA RGB相机，不调用tick或修改world设置。

    回调输入为carla.Image，raw_data是(H,W,4)的BGRA字节。
    仅保留最近4张RGB快照；sample(max_frame)只交出不晚于当前动作的源帧。
    相机与ego刚性连接，spec为ego局部外参，供本车GT box的同一投影逻辑使用。
    '''
    sensor_id='simulator_top_down'

    def __init__(self,world,ego,config):
        import carla
        self._lock=threading.Lock()
        self._frames=deque(maxlen=4)
        self._last_written=-1
        self._closed=False
        self.sensor=None
        self.spec={'id':self.sensor_id,'type':'sensor.camera.rgb','role':'simulator_visualization',
                   'source':'CARLA dedicated observer','x':0.,'y':0.,'z':float(config['height_m']),
                   'pitch':-90.,'yaw':0.,'roll':0.,'width':int(config['width']),
                   'height':int(config['height']),'fov':float(config['fov'])}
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
