'''每个官方worker独占RPC/stream/TM端口；不得接入另一场已有模拟器。'''
import socket
from types import SimpleNamespace

import pytest
from b2d_show import integration


@pytest.mark.parametrize('old_gpu_option',['-graphicsadapter=1','-graphicsadapter 1'])
def test_explicit_renderer_gpu_replaces_original_option_without_changing_model_env(tmp_path,monkeypatch,old_gpu_option):
    import os,shlex,subprocess
    captured=[]
    class FakePopen:
        def __init__(self,args,*a,**kw):
            self.pid=os.getpid();self.args=args;self.options=kw;captured.append(self)
    monkeypatch.setattr(subprocess,'Popen',FakePopen)
    monkeypatch.setattr(integration,'RUN',{'run_dir':str(tmp_path),'profile':{'engine_extra_args':['-quality-level=Low','-graphicsadapter=2']}})
    monkeypatch.setattr(integration,'STATE',{'engine_groups':set(),'warnings':set(),'active':False})
    monkeypatch.setenv('E2E_SHOW_SIMULATOR_GPU','6')
    integration.install_process_guard()
    engine=subprocess.Popen('/sim/CarlaUE4.sh -carla-rpc-port=42010 '+old_gpu_option,shell=True)
    tokens=shlex.split(engine.args)
    assert [x for x in tokens if x.startswith('-graphicsadapter')]==['-graphicsadapter=6']
    model=subprocess.Popen(['python','official_evaluator.py'],env={'CUDA_VISIBLE_DEVICES':'1'})
    assert model.args==['python','official_evaluator.py']
    assert model.options['env']['CUDA_VISIBLE_DEVICES']=='1'


def test_port_lease_rejects_another_observer_even_before_carla_binds(tmp_path, monkeypatch):
    reserve = getattr(integration, 'reserve_simulator_ports', None)
    assert callable(reserve), '缺少跨worker端口租约'
    monkeypatch.setattr(integration, 'HOME', tmp_path)
    monkeypatch.setattr(integration, 'CORE_HOME', tmp_path)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    handles = reserve([port])
    try:
        with pytest.raises(RuntimeError, match='端口'):
            reserve([port])
    finally:
        for handle in handles:
            handle.close()
    again = reserve([port])
    for handle in again:
        handle.close()


def test_busy_rpc_is_rejected_before_calling_official_setup(tmp_path, monkeypatch):
    assert callable(getattr(integration, 'reserve_simulator_ports', None)), '缺少端口检查'
    monkeypatch.setattr(integration, 'HOME', tmp_path)
    monkeypatch.setattr(integration, 'CORE_HOME', tmp_path)
    calls = []
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); sock.listen()
        port = sock.getsockname()[1]
        args = SimpleNamespace(host='localhost', port=port, traffic_manager_port=port+20)
        wrapped = integration.setup_wrapper(lambda *a, **kw: calls.append(True))
        with pytest.raises(RuntimeError, match='端口'):
            wrapped(object(), args)
    assert calls == []
