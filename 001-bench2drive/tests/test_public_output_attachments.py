'''历史公开输出只能附加到已核验的控制序号；原始数据必须保持不变。'''
import hashlib,json,sqlite3
from pathlib import Path
import pytest
from test_pipeline import environment,record
from b2d_show import common
from b2d_show.sdk import attach_public_outputs
from b2d_show.storage import connect_route,resolve_frame_language
from b2d_show.video import archive_source_fingerprint

PROOF={'source':'native_public_fixture.jsonl','sha256':'a'*64,
       'alignment':'caller explicitly verified seq mapping; not inferred by viewer'}

def packet(seq=1,event='native_1'):
    return {'seq':seq,'vl':{'event_id':event,'source':'native public log',
        'source_frame':7,'clock_domain':'agent_step','language_generated':False,
        'answer':None,'gate':{'activated':False,'score':.2,'threshold':.66},
        'latency_ms':.25,'latency_scope':'gate_mlp_only'}}

def raw_rows(route):
    with sqlite3.connect(route/'frames.sqlite3') as c:
        return c.execute('SELECT * FROM frames ORDER BY seq').fetchall(),c.execute('SELECT * FROM assets ORDER BY id').fetchall()

def test_attachment_preserves_raw_frames_images_and_source_clock(environment,monkeypatch):
    route=record(environment);monkeypatch.setattr(common,'ALLOWED_ROOT',Path(environment['workspace_root']))
    before=raw_rows(route.path);fingerprint=archive_source_fingerprint(route.run_dir)
    database_hash=hashlib.sha256((route.path/'frames.sqlite3').read_bytes()).hexdigest()
    status=attach_public_outputs(route.path,iter([packet()]),PROOF)
    assert status['inserted']==1 and raw_rows(route.path)==before
    assert hashlib.sha256((route.path/'frames.sqlite3').read_bytes()).hexdigest()==database_hash
    assert archive_source_fingerprint(route.run_dir)!=fingerprint
    c=connect_route(route.path)
    try:
        frame=json.loads(c.execute('SELECT payload FROM frames WHERE seq=1').fetchone()[0])
        value=resolve_frame_language(c,frame)
        assert value['vl_attached'] is True and value['vl']['source_frame']==7
        assert value['vl']['clock_domain']=='agent_step' and value['carla_frame']==101
        assert value['vl_attachment_provenance']==PROOF
        warmup=json.loads(c.execute('SELECT payload FROM frames WHERE seq=0').fetchone()[0])
        assert not resolve_frame_language(c,warmup).get('vl_attached')
    finally:c.close()
    again=attach_public_outputs(route.path,[packet()],PROOF)
    assert again['inserted']==0 and again['already_present']==1

def test_invalid_later_record_rolls_back_entire_import(environment,monkeypatch):
    route=record(environment);monkeypatch.setattr(common,'ALLOWED_ROOT',Path(environment['workspace_root']))
    before=raw_rows(route.path)
    with pytest.raises(ValueError):attach_public_outputs(route.path,[packet(),packet(999,'bad')],PROOF)
    assert raw_rows(route.path)==before
    with sqlite3.connect(route.path/'public_outputs.sqlite3') as c:
        assert c.execute("SELECT count(*) FROM sqlite_master WHERE name='attached_vl_outputs'").fetchone()[0]==0

def test_conflicting_attachment_and_live_route_are_rejected(environment,monkeypatch):
    route=record(environment);monkeypatch.setattr(common,'ALLOWED_ROOT',Path(environment['workspace_root']))
    attach_public_outputs(route.path,[packet()],PROOF)
    changed=packet();changed['vl']['gate']['score']=.9
    with pytest.raises(ValueError):attach_public_outputs(route.path,[changed],PROOF)
    meta=json.loads((route.path/'route.json').read_text());meta['status']='running'
    (route.path/'route.json').write_text(json.dumps(meta))
    with pytest.raises(ValueError):attach_public_outputs(route.path,[packet()],PROOF)

@pytest.mark.parametrize('bad',[{'seq':True,'vl':{}},{'seq':1,'vl':[]},
    {'seq':1,'vl':{'source':'native'}},{'seq':-1,'vl':{}}])
def test_bad_attachment_input_is_rejected(environment,monkeypatch,bad):
    route=record(environment);monkeypatch.setattr(common,'ALLOWED_ROOT',Path(environment['workspace_root']))
    with pytest.raises(ValueError):attach_public_outputs(route.path,[bad],PROOF)
