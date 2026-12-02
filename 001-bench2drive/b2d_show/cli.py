"""统一启动/测评包装/配置检查/缓存管理命令。"""
import argparse
import ast
import datetime
import json
import math
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid

from .common import HOME, CORE_HOME, atomic_json, clean_id, create_run, git_head, load_config, now, process_alive, within, metadata_lock, task_workers, normalize_retention

def service_state(config):
    return HOME / 'state' / ('service_' + str(config['service']['port']) + '.json')

def health(config):
    try:
        with urllib.request.urlopen('http://127.0.0.1:%s/api/health' % config['service']['port'], timeout=2) as response:
            data=json.load(response)
        return data if data.get('service')=='E2E-AD-show' and data.get('root')==config['storage_root'] else None
    except Exception:
        return None

def ensure_server(config):
    # 多worker同时冷启动时共享服务创建锁；避免一方因端口竞争退出。
    with metadata_lock(HOME/'state'):
        return start_server_locked(config)

def start_server_locked(config):
    if health(config):
        return
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1',int(config['service']['port'])))==0:
            raise RuntimeError('配置的可视化端口已被其他服务占用；请更改config.service.port')
    logs=HOME/'state';logs.mkdir(exist_ok=True)
    with (logs/('server_'+str(config['service']['port'])+'.log')).open('ab') as log:
        child=subprocess.Popen([sys.executable,'-m','b2d_show.cli','--config',config['_source'],'serve'],cwd=str(HOME),stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True,
                               env={**os.environ,'PYTHONPATH':str(HOME),'PYTHONDONTWRITEBYTECODE':'1'})
    for _ in range(60):
        if child.poll() is not None:raise RuntimeError('可视化服务退出，请查看state/server日志')
        if health(config):return
        time.sleep(.1)
    raise TimeoutError('可视化服务未在6秒内就绪')

def doctor(config, profile_name):
    profile=config['profiles'][profile_name];checks=[]
    def add(name,ok,detail):checks.append({'check':name,'ok':ok,'detail':detail})
    add('storage_boundary', True, config['storage_root'])
    add('ffmpeg', bool(shutil.which('ffmpeg')), shutil.which('ffmpeg'))
    try:
        import PIL
        add('Pillow',True,PIL.__version__)
    except ImportError:add('Pillow',False,'视频服务需要Pillow')
    add('version_profile',profile['carla_version'] in profile['supported_carla_versions'],profile)
    if profile['integration']=='leaderboard_b2d':
        root=Path(profile['benchmark_root'])
        evaluator=profile.get('evaluator_entry','leaderboard/leaderboard/leaderboard_evaluator.py')
        for rel,symbol,methods in [('leaderboard/leaderboard/autoagents/autonomous_agent.py','AutonomousAgent',['__call__','set_global_plan']),('leaderboard/leaderboard/autoagents/agent_wrapper.py','AgentWrapper',['_preprocess_sensor_spec','setup_sensors']),('leaderboard/leaderboard/envs/sensor_interface.py','SensorInterface',['get_data']),('leaderboard/leaderboard/scenarios/scenario_manager.py','ScenarioManager',['load_scenario']),(evaluator,'LeaderboardEvaluator',['_load_and_run_scenario','_register_statistics','_setup_simulation'])]:
            rel=profile.get('entry_points',{}).get(symbol,{}).get('file',rel)
            path=within(root,root/rel)
            try:
                tree=ast.parse(path.read_text());cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==symbol);names={x.name for x in cls.body if isinstance(x,(ast.FunctionDef,ast.AsyncFunctionDef))}
                add(symbol,set(methods)<=names,{'file':str(path),'required':methods,'commit':git_head(root)})
            except Exception as exc:add(symbol,False,str(exc))
        for hook in profile.get('vl_hooks',[]):
            candidates=[root/(hook['module'].replace('.','/')+'.py'),root/'B2DVL_Adapter'/(hook['module'].replace('.','/')+'.py')]
            path=next((p for p in candidates if p.is_file()),candidates[0])
            try:
                tree=ast.parse(path.read_text());cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==hook['class']);fn=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name==hook['method'])
                required={'question_bubble','qid','frame'};actual={a.arg for a in fn.args.args}
                add('VL '+hook['class']+'.'+hook['method'],required<=actual,{'file':str(path),'parameters':sorted(actual)})
            except Exception as exc:add('VL '+hook['class']+'.'+hook['method'],False,str(exc))
    return {'profile':profile_name,'ready':all(x['ok'] for x in checks),'checks':checks}

def execute(args,config):
    command=list(args.command)
    if command and command[0]=='--':command.pop(0)
    if not command:raise ValueError('run后必须用 -- 指定原测评命令')
    # 参数错误必须在启动服务、创建任务目录或派发原命令之前报告。
    timeout=getattr(args,'timeout_seconds',0)
    if isinstance(timeout,bool) or not isinstance(timeout,(int,float)) or not math.isfinite(timeout) or timeout<0:
        raise ValueError('timeout-seconds必须为有限非负秒数；0表示不设置诊断截断')
    gpu=getattr(args,'simulator_gpu',None)
    if gpu is not None and (type(gpu) is not int or gpu<0):
        raise ValueError('simulator GPU必须为非负整数')
    user_adapter=getattr(args,'adapter',None)
    if user_adapter:
        candidate=Path(user_adapter)
        adapter=(candidate if candidate.is_absolute() else HOME/candidate).resolve()
        if not adapter.is_file():raise FileNotFoundError(adapter)
    result=doctor(config,args.profile)
    if not result['ready']:raise RuntimeError('接入前检查未通过：'+json.dumps(result,ensure_ascii=False))
    ensure_server(config)
    inherited=os.environ.get('E2E_SHOW_RUN_DIR')
    task_id=getattr(args,'task_id',None)
    if not task_id and inherited:
        inherited_path=within(config['storage_root'],inherited,True)
        task_id=inherited_path.name
    run_dir,meta=create_run(config,args.profile,args.label,args.model,command,task_id=task_id,
                            dataset=getattr(args,'dataset',None), count=getattr(args,'count',None), kind=getattr(args,'kind',None))
    worker_id=clean_id(getattr(args,'worker_id',None) or ('worker_'+uuid.uuid4().hex[:12]))
    worker_dir=run_dir/'workers'/worker_id
    with metadata_lock(run_dir):
        worker_dir.mkdir(parents=True,exist_ok=False)
    atomic_json(run_dir/'preflight.json',result)
    child_env={**os.environ,'E2E_SHOW_RUN_DIR':str(run_dir),'E2E_SHOW_TASK_ID':meta['run_id'],'E2E_SHOW_WORKER_ID':worker_id,'PYTHONDONTWRITEBYTECODE':'1',
               'PYTHONPATH':str(CORE_HOME/'bootstrap')+os.pathsep+str(HOME)+(os.pathsep+os.environ['PYTHONPATH'] if os.environ.get('PYTHONPATH') else '')}
    # GPU属于worker运行资源，不进入任务身份；不同GPU仍归并到同一测评任务。
    if getattr(args,'simulator_gpu',None) is not None:
        child_env['E2E_SHOW_SIMULATOR_GPU']=str(args.simulator_gpu)
    adapters=[]
    for value in [meta['profile'].get('capture_adapter'),getattr(args,'adapter',None)]:
        if not value:continue
        candidate=Path(value)
        adapter=(candidate if candidate.is_absolute() else HOME/candidate).resolve()
        if not adapter.is_file():raise FileNotFoundError(adapter)
        if str(adapter) not in adapters:adapters.append(str(adapter))
    child_env.pop('E2E_SHOW_ADAPTER',None)
    child_env['E2E_SHOW_ADAPTERS']=json.dumps(adapters)
    profile=meta['profile']
    if profile.get('carla_root'):child_env['CARLA_ROOT']=profile['carla_root']
    atomic_json(run_dir/'resolved_config.json',config)
    print('\n[E2E-AD-show] RUN='+meta['run_id']+'\n[E2E-AD-show] DATA='+str(run_dir)+'\n[E2E-AD-show] VIEW=http://127.0.0.1:%s/?run=%s\n' % (config['service']['port'],meta['run_id']),flush=True)
    child=subprocess.Popen(command,env=child_env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True,bufsize=0)
    try:ticks=(Path('/proc')/str(child.pid)/'stat').read_text().rpartition(')')[2].split()[19]
    except FileNotFoundError:ticks=''
    worker={'worker_id':worker_id,'pid':child.pid,'start_ticks':ticks,'wrapper_pid':os.getpid(),'started_at':now(),'status':'running','command':command,'simulator_gpu':getattr(args,'simulator_gpu',None)}
    atomic_json(worker_dir/'worker.json',worker)
    monitor = None
    resource_config = config.get('resources', {})
    if resource_config.get('enabled', True):
        monitor_log = (worker_dir/'resource_monitor.log').open('ab')
        monitor = subprocess.Popen([sys.executable, str(CORE_HOME/'GPU-CPU-usage-record/monitor.py'),
                                    '--pid', str(child.pid), '--output', str(worker_dir/'GPU-CPU-usage-record'),
                                    '--interval', str(resource_config.get('interval_seconds', 2))],
                                   stdin=subprocess.DEVNULL, stdout=monitor_log, stderr=monitor_log)
        monitor_log.close()
    with metadata_lock(run_dir):
        meta=json.loads((run_dir/'run.json').read_text());meta.update(status='running');meta.pop('ended_at',None);atomic_json(run_dir/'run.json',meta)
    def copy_output():
        with (worker_dir/'evaluation.log').open('ab',buffering=0) as log:
            while True:
                content=child.stdout.read(8192)
                if not content:break
                log.write(content)
                try:sys.stdout.buffer.write(content);sys.stdout.buffer.flush()
                except (BrokenPipeError,OSError):pass
    thread=threading.Thread(target=copy_output,daemon=True);thread.start()
    interrupted=[]
    def mark_interruption(reason):
        atomic_json(worker_dir/'interrupt.json', {'at': now(), 'reason': reason})
    def forward(sig,frame):
        interrupted.append(sig)
        mark_interruption('external signal '+str(sig))
        if child.poll() is None:os.killpg(child.pid,signal.SIGINT if sig==signal.SIGINT else signal.SIGTERM)
    previous={s:signal.signal(s,forward) for s in [signal.SIGINT,signal.SIGTERM]}
    timed_out=False
    try:
        try:code=child.wait(timeout=args.timeout_seconds or None)
        except subprocess.TimeoutExpired:
            timed_out=True;mark_interruption('diagnostic timeout');os.killpg(child.pid,signal.SIGINT)
            try:code=child.wait(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid,signal.SIGTERM)
                try:code=child.wait(timeout=15)
                except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);code=child.wait()
        thread.join(15)
    finally:
        for s,handler in previous.items():signal.signal(s,handler)
    worker.update(status='interrupted' if timed_out or interrupted else ('finished' if code==0 else 'error'),exit_code=code,ended_at=now(),diagnostic_timeout=timed_out,engine_cleanup=cleanup_owned_engines(run_dir,worker_id))
    if monitor:
        try:
            monitor.wait(timeout=8)
        except subprocess.TimeoutExpired:
            monitor.terminate(); monitor.wait(timeout=8)
        worker['resource_monitor_exit_code'] = monitor.returncode
    atomic_json(worker_dir/'worker.json',worker)
    with metadata_lock(run_dir):
        current=json.loads((run_dir/'run.json').read_text());workers=task_workers(run_dir)
        active=any(w['process_alive'] for w in workers)
        terminal='error' if any(w['status']=='error' for w in workers) else ('interrupted' if any(w['status']=='interrupted' for w in workers) else 'finished')
        current.update(status='running' if active else terminal,worker_count=len(workers),capture_routes=len(list(run_dir.glob('routes/*/route.json'))))
        from .storage import completed_routes
        current['finished_routes']=len(completed_routes(run_dir))
        if not active and current.get('expected_routes') and current['finished_routes']>=current['expected_routes']:
            current['status']='finished'
            current['prior_worker_failures']=sum(w['status'] in ['error','interrupted'] for w in workers)
        if not active:current['ended_at']=now()
        current['capture_status']='recorded' if current['capture_routes'] else 'no_route_captured'
        atomic_json(run_dir/'run.json',current)
    print('\n[E2E-AD-show] '+json.dumps({'task_id':meta['run_id'],'worker_id':worker_id,'status':current['status'],'capture_routes':current['capture_routes'],'exit_code':code},ensure_ascii=False),flush=True)
    return 124 if timed_out else (130 if interrupted else code)

def cleanup_owned_engines(run_dir,worker_id=None):
    '''只收回本worker声明、UID/会话/启动时间/命令均匹配的模拟器组，包括父shell已退出的情形。'''
    results=[]
    for path in Path(run_dir).glob('owned_engine_*.json'):
        record=json.loads(path.read_text());pid=record['pid'];result={'pid':pid,'state':'already_exited'}
        if worker_id is not None and record.get('worker_id')!=worker_id:continue
        if not str(record.get('start_ticks','')).isdigit():
            results.append(dict(result,state='identity_mismatch_not_stopped'));continue
        leader_verified=False
        try:
            leader=Path('/proc')/str(pid)
            stat=(leader/'stat').read_text().rpartition(')')[2].split()
            if stat[19]!=str(record['start_ticks']):
                results.append(dict(result,state='identity_mismatch_not_stopped'));continue
            if stat[0]!='Z':
                cmd=(leader/'cmdline').read_bytes()
                leader_verified=(leader.stat().st_uid==os.getuid() and int(stat[2])==pid and int(stat[3])==pid and b'CarlaUE4' in cmd and b'-carla-rpc-port=' in cmd and str(run_dir).encode() in cmd)
                if not leader_verified:
                    results.append(dict(result,state='identity_mismatch_not_stopped'));continue
        except FileNotFoundError:pass
        members=[];mismatch=False
        for proc in Path('/proc').iterdir():
            if not proc.name.isdigit():continue
            try:
                if proc.stat().st_uid!=os.getuid():continue
                stat=(proc/'stat').read_text().rpartition(')')[2].split()
                if int(stat[2])!=pid or stat[0]=='Z':continue
                cmd=(proc/'cmdline').read_bytes()
                # 独立setsid创建的会话ID应等于原组长；不能仅按端口或GPU推断归属。
                if int(stat[3])!=pid or int(stat[19])<int(record['start_ticks']) or (not leader_verified and (b'CarlaUE4' not in cmd or b'-carla-rpc-port=' not in cmd or str(run_dir).encode() not in cmd)):
                    mismatch=True
                members.append((int(proc.name),stat[19]))
            except (FileNotFoundError,ProcessLookupError):continue
        if members and mismatch:
            result['state']='identity_mismatch_not_stopped'
        elif members:
            # UE父shell可能早已退出；只看组长PID会漏掉占用端口/显存的Shipping子进程。
            try:
                os.killpg(pid,signal.SIGTERM)
                for _ in range(30):
                    if not any(process_alive(child,ticks) for child,ticks in members):break
                    time.sleep(.1)
                if any(process_alive(child,ticks) for child,ticks in members):
                    os.killpg(pid,signal.SIGKILL)
                    for _ in range(30):
                        if not any(process_alive(child,ticks) for child,ticks in members):break
                        time.sleep(.1)
                result['state']='owned_group_stop_pending' if any(process_alive(child,ticks) for child,ticks in members) else 'owned_group_stopped'
                result['members']=[child for child,_ in members]
            except ProcessLookupError:pass
        results.append(result)
    return results

def cleanup(config,apply=False):
    from .storage import read_json,run_info,registered_caches
    root=Path(config['storage_root']);rows=[];total=0
    for p in root.glob('*/run.json'):
        info=run_info(p.parent)
        if info:
            folders=[folder for folder in p.parent.glob('routes/*/*') if folder.name in ['images','video'] and folder.is_dir() and not folder.is_symlink()]
            folders.append(p.parent/'exports')
            folders.extend(registered_caches(p.parent))
            info['cache_bytes']=sum(f.stat().st_size for folder in folders if folder.is_dir() and not folder.is_symlink() for f in folder.rglob('*') if f.is_file() and not f.is_symlink())
            rows.append((p.parent,info));total+=info['cache_bytes']
    policy=normalize_retention(config['retention']);ttl=None if policy['ttl_hours'] is None else policy['ttl_hours']*3600;removed=[]
    # 保留数量按整次任务计算，worker/路线数量不会消耗额外名额。
    eligible=sorted([(p,i) for p,i in rows if i['cache_bytes']>0 and i['frames_written']>0],key=lambda x:x[1]['created_at'],reverse=True)
    protected={i['run_id'] for p,i in eligible[:policy['keep_latest_tasks']]}
    capacity=None if policy['max_cache_gb'] is None else policy['max_cache_gb']*1024**3
    pressure=capacity is not None and total>capacity
    for path,info in sorted(rows,key=lambda x:x[1]['created_at']):
        if info['process_alive'] or info['pinned'] or info['run_id'] in protected or info['cache_bytes']==0:
            continue
        busy=read_json(path/'exports/archive.json',{}).get('status') in ['queued','running'] or any(read_json(p,{}).get('status') in ['queued','running'] for p in path.glob('routes/*/video/export.json'))
        if busy:continue
        age=time.time()-datetime.datetime.fromisoformat(info.get('ended_at') or info['created_at']).timestamp()
        expired=ttl is not None and age>=ttl
        over_budget=pressure and total>capacity*.8
        if (expired or over_budget) and policy['data_types']:
            within(root,path,True)
            if path.is_symlink():raise ValueError('拒绝清理符号链接run')
            caches=[]
            for route in path.glob('routes/*'):
                for name in ['images','video']:
                    if name in policy['data_types'] and (route/name).exists():caches.append(route/name)
            if 'archive' in policy['data_types'] and (path/'exports').exists():caches.append(path/'exports')
            caches.extend(registered_caches(path,policy['data_types']))
            selected_bytes=0
            for cache in caches:
                within(path,cache,True)
                if cache.is_symlink() or any(f.is_symlink() for f in cache.rglob('*')):raise ValueError('拒绝清理符号链接缓存')
                selected_bytes+=sum(f.stat().st_size for f in cache.rglob('*') if f.is_file())
            if not caches:continue
            removed.append({'run_id':info['run_id'],'bytes':selected_bytes,'data_types':policy['data_types'],'reason':'capacity_pressure' if over_budget else 'outside_latest_tasks_and_expired'})
            total-=selected_bytes
            if apply:
                # 只清理本工具拥有的图像/视频派生缓存；run身份、telemetry、官方结果仍保留。
                for cache in caches:
                    shutil.rmtree(cache)
                    if cache.name=='images':
                        route_meta=read_json(cache.parent/'route.json',{});route_meta['cache_expired_at']=now();atomic_json(cache.parent/'route.json',route_meta)
                meta=read_json(path/'run.json');meta['cache_cleanup_at']=now();meta['cache_cleanup_types']=policy['data_types'];atomic_json(path/'run.json',meta)
                removed[-1]['reclaimed_bytes']=selected_bytes
    return {'applied':apply,'runs':removed,'protected_task_ids':sorted(protected),'retained_bytes':total,'policy':policy,
            'over_budget':capacity is not None and total>capacity,'capacity_note':'受保护任务及未勾选的数据不强删；仍超额时需减少保留数量或调整策略'}

def main():
    parser=argparse.ArgumentParser(description='E2E-AD统一可视化：实时、回放、视频与缓存')
    parser.add_argument('--config',default=str(HOME/'config/default.json'))
    sub=parser.add_subparsers(dest='action',required=True)
    for name in ['start','serve','status','stop','list']:sub.add_parser(name)
    p=sub.add_parser('doctor');p.add_argument('--profile',default='bench2drive_0915')
    p=sub.add_parser('run');p.add_argument('--profile',default='bench2drive_0915');p.add_argument('--model',required=True);p.add_argument('--label',default='E2E-AD evaluation');p.add_argument('--task-id');p.add_argument('--worker-id');p.add_argument('--timeout-seconds',type=float,default=0);p.add_argument('command',nargs=argparse.REMAINDER)
    p=sub.add_parser('new-task');p.add_argument('--profile',default='bench2drive_0915');p.add_argument('--model',required=True);p.add_argument('--label',default='E2E-AD evaluation')
    for name in ['run','new-task']:
        task_parser=sub.choices[name]
        task_parser.add_argument('--dataset', help='数据名称，例如Bench2Drive_val')
        task_parser.add_argument('--count', type=int, help='整次任务计划路线数量；各GPU共用总数')
        task_parser.add_argument('--kind', choices=['test','evaluation'], help='test=调试测试，evaluation=正式测评')
        if name == 'run':
            task_parser.add_argument('--adapter', help='用户提供的预测提取adapter.py；可选，不加载模型')
            task_parser.add_argument('--simulator-gpu',type=int,help='当前worker的物理渲染GPU，不改变任务身份')
    p=sub.add_parser('cleanup');p.add_argument('--apply',action='store_true')
    p=sub.add_parser('export');p.add_argument('run_id');p.add_argument('route_id')
    args=parser.parse_args();config=load_config(args.config)
    if args.action=='run':return execute(args,config)
    if args.action=='new-task':
        directory,meta=create_run(config,args.profile,args.label,args.model,[],dataset=args.dataset,count=args.count,kind=args.kind);print(meta['run_id']);return 0
    if args.action=='doctor':result=doctor(config,args.profile);print(json.dumps(result,ensure_ascii=False,indent=2));return 0 if result['ready'] else 1
    if args.action=='start':ensure_server(config);print('http://127.0.0.1:%s/'%config['service']['port']);return 0
    if args.action=='status':print(json.dumps(health(config) or {'status':'offline'},ensure_ascii=False,indent=2));return 0
    if args.action=='list':
        from .storage import run_info
        print(json.dumps([run_info(p.parent) for p in Path(config['storage_root']).glob('*/run.json')],ensure_ascii=False,indent=2));return 0
    if args.action=='cleanup':print(json.dumps(cleanup(config,args.apply),ensure_ascii=False,indent=2));return 0
    if args.action=='export':
        from .video import export_video
        from .server import run_info
        path=within(config['storage_root'],Path(config['storage_root'])/clean_id(args.run_id)/'routes'/clean_id(args.route_id),True)
        if run_info(path.parent.parent)['process_alive'] and json.loads((path/'route.json').read_text())['status'] in ['starting','running']:
            raise RuntimeError('路线仍在录制，请结束后导出')
        result=export_video(path,config.get('video'),config.get('export_limits'));print(json.dumps(result,ensure_ascii=False,indent=2));return 0 if result['status']=='ready' else 1
    if args.action=='stop':
        path=service_state(config)
        if not path.exists():print('服务未运行');return 0
        state=json.loads(path.read_text())
        if state['root']!=config['storage_root']:raise RuntimeError('配置存储根与该服务身份不符')
        if process_alive(state['pid'],state['start_ticks']):
            cmd=(Path('/proc')/str(state['pid'])/'cmdline').read_bytes()
            if b'b2d_show.cli' not in cmd or b'serve' not in cmd:raise RuntimeError('服务PID身份不符')
            os.kill(state['pid'],signal.SIGTERM)
        print('仅停止可视化服务；模型测评继续运行');return 0
    if args.action=='serve':
        from .server import ShowServer
        server=ShowServer(config)
        atomic_json(service_state(config),{'pid':os.getpid(),'start_ticks':(Path('/proc')/str(os.getpid())/'stat').read_text().rpartition(')')[2].split()[19],'root':config['storage_root'],'port':server.server_address[1]})
        def stop(sig,frame):threading.Thread(target=server.shutdown,daemon=True).start()
        signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
        maintenance_stop=threading.Event()
        def maintenance():
            while not maintenance_stop.wait(60):
                try:
                    current=load_config(config['_source'])
                    config['retention']=current['retention']
                    pending=HOME/'state/retention_unit_pending.json'
                    if pending.is_file() and json.loads(pending.read_text()).get('config_source')==config['_source']:continue
                    atomic_json(HOME/'state/last_cleanup.json',cleanup(config,apply=True))
                except Exception as exc:atomic_json(HOME/'state/last_cleanup_error.json',{'at':now(),'error':str(exc)})
        maintenance_thread=threading.Thread(target=maintenance,daemon=True);maintenance_thread.start()
        print('E2E-AD-show ready',server.server_address,flush=True)
        try:server.serve_forever()
        finally:maintenance_stop.set();maintenance_thread.join(2);server.server_close();server.exports.shutdown(wait=True)
    return 0

if __name__=='__main__':
    raise SystemExit(main())
