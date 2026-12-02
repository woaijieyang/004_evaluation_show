'''独立会话的UE父shell先退出时，仍应收回已验证属于本任务的子进程。'''
import json,os,signal,subprocess,sys,time
from pathlib import Path
from b2d_show.cli import cleanup_owned_engines
from b2d_show.common import process_alive

def test_orphaned_owned_engine_group_releases_child_without_touching_other_group(tmp_path):
    script=tmp_path/'CarlaUE4.sh'
    script.write_text("""import sys,time,subprocess
from pathlib import Path
root=Path(sys.argv[1])
if '--child' in sys.argv:
 time.sleep(60)
else:
 child=subprocess.Popen([sys.executable,__file__,str(root),'--child','-carla-rpc-port=40555','-UserDir='+str(root)],
                        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 (root/'child.pid').write_text(str(child.pid))
 while not (root/'release').exists():time.sleep(.01)
""")
    parent=subprocess.Popen([sys.executable,str(script),str(tmp_path),'-carla-rpc-port=40555','-UserDir='+str(tmp_path)],
                            start_new_session=True)
    other=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],start_new_session=True)
    try:
        ticks=Path('/proc',str(parent.pid),'stat').read_text().rpartition(')')[2].split()[19]
        deadline=time.monotonic()+5
        while not (tmp_path/'child.pid').exists():
            assert time.monotonic()<deadline
            time.sleep(.01)
        child=int((tmp_path/'child.pid').read_text())
        child_ticks=Path('/proc',str(child),'stat').read_text().rpartition(')')[2].split()[19]
        (tmp_path/'owned_engine_test.json').write_text(json.dumps({'pid':parent.pid,'start_ticks':ticks,'worker_id':'fixture'}))
        (tmp_path/'release').touch();parent.wait(timeout=5)
        assert process_alive(child,child_ticks)
        result=cleanup_owned_engines(tmp_path,'fixture')
        assert result[0]['state']=='owned_group_stopped'
        assert not process_alive(child,child_ticks)
        assert other.poll() is None,'不得触及其他独立任务'
    finally:
        for process in [parent,other]:
            try:os.killpg(process.pid,signal.SIGTERM)
            except ProcessLookupError:pass
        other.wait(timeout=5)
