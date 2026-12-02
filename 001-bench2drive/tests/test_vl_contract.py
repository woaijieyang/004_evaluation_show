'''公开语言/gate协议必须保留来源和时钟，并在写盘前拒绝坏数据。'''
import pytest
import json
from test_pipeline import environment
from b2d_show.sdk import publish_vl
from b2d_show import integration


def test_native_gate_output_is_recordable_without_changing_caller_data(monkeypatch):
    state = {}
    monkeypatch.setattr(integration, 'STATE', state)
    gate = {'component': 'language_generation', 'activated': False,
            'score': .2, 'threshold': .66}
    publish_vl(source='public model output', question_id=None, answer=None,
               language_generated=False, gate=gate, source_frame=42,
               clock_domain='carla_frame', latency_ms=3.5)
    gate['score'] = .9
    assert state['vl']['gate']['score'] == .2
    assert state['vl']['language_generated'] is False
    assert state['vl']['answer'] is None


@pytest.mark.parametrize('bad', [
    {'gate': {'activated': 'false'}},
    {'gate': {'score': 1.1}},
    {'gate': {'threshold': float('nan')}},
    {'latency_ms': -1},
    {'language_generated': 1},
    {'source_frame': True},
    {'event_id': ''},
    {'request_id': 'x'*257},
    {'input_refs': ['untyped path']},
])
def test_bad_vl_fields_do_not_replace_previous_frame(monkeypatch, bad):
    state = {'vl': {'answer': 'previous'}}
    monkeypatch.setattr(integration, 'STATE', state)
    with pytest.raises(ValueError):
        publish_vl(**bad)
    assert state['vl'] == {'answer': 'previous'}


def test_none_event_id_gets_a_real_reference(monkeypatch):
    import uuid
    state={}
    monkeypatch.setattr(integration,'STATE',state)
    publish_vl(source='public output',event_id=None,answer='actual answer')
    event=state['vl']['event_id']
    assert uuid.UUID(hex=event).hex==event
    assert state['last_vl_ref']['event_id']==event


def test_slow_planner_decision_is_referenced_without_duplicating_every_control(environment):
    from b2d_show.common import create_run
    from b2d_show.storage import RouteRecorder,connect_route,resolve_frame_language
    run,_=create_run(environment,'test_sdk','decision references','fixture',[],count=1,kind='test')
    recorder=RouteRecorder(run,{'route_index':0},environment['capture'])
    decision={'event_id':'public_decision_1','answer':'turn left','source_frame':7,'clock_domain':'benchmark_frame'}
    recorder.submit({'carla_frame':100,'sim_time':1.,'vl':decision,
                     'vl_reference':{'event_id':'public_decision_1'}})
    recorder.submit({'carla_frame':101,'sim_time':1.05,
                     'vl_reference':{'event_id':'public_decision_1'}})
    recorder.close({'official_result':{'status':'PROTOCOL_FIXTURE'}})
    conn=connect_route(recorder.path)
    try:
        raw=json.loads(conn.execute('SELECT payload FROM frames WHERE seq=1').fetchone()[0])
        assert 'answer' not in json.dumps(raw)
        resolved=resolve_frame_language(conn,raw)
        assert resolved['vl']['answer']=='turn left'
        assert resolved['vl_is_reused'] is True
        assert resolved['vl_recorded_carla_frame']==100
        assert resolved['vl']['source_frame']==7,'benchmark帧号必须原样保留'
        assert conn.execute('SELECT count(*) FROM decisions').fetchone()[0]==1
    finally:conn.close()
