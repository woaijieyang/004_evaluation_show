'''框架adapter只读取公开输出；节点耗时和输入角色必须与来源相符。'''
from types import SimpleNamespace
import b2dvl_adapter as adapter
import pytest

@pytest.mark.parametrize('bev,all_camera,expected',[
    (False,False,['ANNO_CAM_FRONT']),
    (True,False,['ANNO_BEV']),
    (False,True,['CAM_FRONT_CONCAT','CAM_BACK_CONCAT'])])
def test_node_latency_and_selected_model_inputs(monkeypatch,bev,all_camera,expected):
    messages=[];status=[]
    monkeypatch.setattr(adapter,'publish_vl',lambda **kw:messages.append(kw))
    monkeypatch.setattr(adapter,'publish_status',lambda *a,**kw:status.append((a,kw)))
    worker=SimpleNamespace(use_bev=bev,all_camera=all_camera,
        chain={'ORDER':[24,50],'USE_GT':[24],'EDGE':{24:[50]}})
    content={'frame_number':7,'Cameras':{k:'unused-reference' for k in
        ['CAM_FRONT','CAM_BACK','ANNO_CAM_FRONT','ANNO_BEV','CAM_FRONT_CONCAT','CAM_BACK_CONCAT']},
        'QA':{'Category':[
            {'qid':24,'actual_Q':'reference','VLM_answer':'reference answer','Q_timestamp':1.,'A_timestamp':1.001},
            {'qid':50,'actual_Q':'action','VLM_answer':'actual answer','Q_timestamp':2.,'A_timestamp':2.5}]}}
    before=repr(content)
    assert adapter.capture_chain(worker,(content,'unused-file')) is None
    assert repr(content)==before
    assert len(messages)==2 and messages[0]['gt_reference'] is True
    assert messages[0]['latency_ms']==pytest.approx(1.)
    assert messages[1]['reasoning_nodes'][0]['latency_ms']==pytest.approx(1.)
    assert messages[1]['reasoning_nodes'][1]['latency_ms']==pytest.approx(500.)
    assert [x['sensor_id'] for x in messages[1]['input_refs']]==expected
    assert messages[0]['reasoning_nodes'] is None,'不重复复制整条chain'
    assert all(x['clock_domain']=='benchmark_frame' for x in messages)
