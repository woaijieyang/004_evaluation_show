"""离线把已记录观测组合成MP4；不连接CARLA，不重新运行模型。"""
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile

from .common import atomic_json, now, within
from .storage import connect_route
from .simulator import is_bev, bev_image, asset_overlay, bev_png, sensor_spec, camera_description

DEFAULT_VIDEO_LAYOUT={'main_sensor':'CAM_FRONT','bev_sensor':'bev','include_other_cameras':False,'include_world_map':False,'include_model_prediction':False,'include_controls':True}
from .common import PRESENTATION_VERSION

def resident_mb(pid='self'):
    '''Linux当前RSS；查看器与本次ffmpeg分别计数，不读取其他任务内存。'''
    try:
        for line in Path('/proc',str(pid),'status').read_text().splitlines():
            if line.startswith('VmRSS:'):return int(line.split()[1])/1024
    except FileNotFoundError:pass
    return 0


class ExportBudget:
    '''导出资源边界。内存压力时清理工具自己的展示缓存，仍超额则中止派生导出。'''
    def __init__(self,state,limits=None):
        self.state=state;self.limits={'process_rss_mb':512,'archive_entries':100000,**(limits or {})}
    def check(self,ffmpeg=None):
        total=resident_mb()+resident_mb(ffmpeg.pid) if ffmpeg else resident_mb()
        self.state['observed_peak_rss_mb']=round(max(total,self.state.get('observed_peak_rss_mb',0)),2)
        self.state['rss_budget_mb']=self.limits['process_rss_mb']
        if total>self.limits['process_rss_mb']:
            from .simulator import _cached_png
            from .storage import route_trajectory
            import gc
            _cached_png.cache_clear();route_trajectory.cache_clear();gc.collect()
            total=resident_mb()+(resident_mb(ffmpeg.pid) if ffmpeg else 0)
            if total>self.limits['process_rss_mb']:
                raise MemoryError('导出RSS超过%s MiB预算，已停止本次派生导出；原始记录保留'%self.limits['process_rss_mb'])

def viewer_fingerprint():
    '''界面、资源板块与BEV绘制逻辑任一更新，旧离线包均应重新生成。'''
    import hashlib
    from .common import HOME, presentation_asset
    files = ['web/index.html','web/app.js','web/scene.js','web/style.css','GPU-CPU-usage-record/panel.js',
             'GPU-CPU-usage-record/panel.css','b2d_show/simulator.py']
    files += [name for name in ['web/vl.js','web/vl.css'] if (HOME/name).is_file()]
    # 标注协议也属于包的身份；不能只因JS/CSS未改就复用旧展示元数据。
    return hashlib.sha256(str(PRESENTATION_VERSION).encode()+b''.join(presentation_asset(name).read_bytes() for name in files)).hexdigest()

def archive_source_fingerprint(run_dir):
    import hashlib
    digest=hashlib.sha256()
    meta=json.loads((Path(run_dir)/'run.json').read_text())
    digest.update(json.dumps({key:meta.get(key) for key in ['run_id','model','label','profile','status','ended_at','worker_count']},sort_keys=True).encode())
    for path in sorted(Path(run_dir).glob('routes/*/route.json')):
        digest.update(str(path.parent.name).encode());digest.update(path.read_bytes())
        for name in ['result.json','map.json','video/export.json']:
            source=path.parent/name
            if source.is_file():digest.update(source.read_bytes())
        # 原始动作不变时仍可能新增带来源的公开输出附件；旧离线包需失效。
        # MP4只读取大小与修改时刻，不将整段视频载入内存参与缓存身份计算。
        for name in ['frames.sqlite3','frames.sqlite3-wal','public_outputs.sqlite3','public_outputs.sqlite3-wal','video/replay.mp4']:
            database=path.parent/name
            if database.is_file():
                stat=database.stat();digest.update((name+':'+str(stat.st_size)+':'+str(stat.st_mtime_ns)).encode())
    for source in sorted(Path(run_dir).glob('vl_events_*.jsonl')):
        stat=source.stat();digest.update((source.name+':'+str(stat.st_size)+':'+str(stat.st_mtime_ns)).encode())
    return digest.hexdigest()

def normalize_video_layout(value=None):
    if value is not None and not isinstance(value,dict):raise ValueError('视频布局必须为JSON对象')
    result=dict(DEFAULT_VIDEO_LAYOUT)
    for key,item in (value or {}).items():
        if key not in result:raise ValueError('未知视频布局字段：'+key)
        if key.startswith('include_') and type(item) is not bool:raise ValueError(key+'必须是bool')
        if key.endswith('_sensor') and (not isinstance(item,str) or not item.strip() or len(item)>80):raise ValueError(key+'必须是非空sensor ID字符串，最长80字符')
        result[key]=item
    return result


def video_camera_label(asset):
    '''用已核对的相机方向和原始ID标注视频，不根据模型名猜视角。'''
    if asset is None:return 'not recorded'
    direction=asset['camera']['direction'].replace('_',' ').upper()
    if direction=='UNKNOWN':direction='DIRECTION UNKNOWN'
    return direction+' / '+asset['sensor_id']


def fitted_panel_caption(draw,label,suffix,fonts,width):
    '''标题限制在本面板内；字号不低于提供的最小字号，源帧后缀始终保留。'''
    def fits(text,font):
        box=draw.textbbox((0,0),text,font=font)
        return box[2]-box[0]<=width
    for font in fonts:
        if fits(label+suffix,font):return label+suffix,font
    # 极长ID只省略尾部，不裁掉源frame；二分避免逐字符反复测量。
    font=fonts[-1];low=0;high=len(label)
    while low<high:
        middle=(low+high+1)//2
        if fits(label[:middle]+'…'+suffix,font):low=middle
        else:high=middle-1
    return label[:low]+'…'+suffix,font


def export_video(route,layout=None,limits=None):
    from PIL import Image, ImageDraw, ImageFont
    route=Path(route).resolve(); output=route/'video';output.mkdir(exist_ok=True)
    layout=normalize_video_layout(layout)
    state={'status':'running','started_at':now(),'frames':0,'layout':layout,'presentation_version':PRESENTATION_VERSION,'timing':'recorded simulation time; repeated visual states are explicit frame holds'}
    budget=ExportBudget(state,limits)
    atomic_json(output/'export.json',state)
    tmp=output/'replay.partial.mp4'
    ff=None;conn=None;error_log=None
    try:
        budget.check()
        if not shutil.which('ffmpeg'):raise RuntimeError('ffmpeg不可用')
        conn=connect_route(route)
        first=conn.execute('SELECT payload FROM frames ORDER BY seq LIMIT 1').fetchone()
        last=conn.execute('SELECT sim_time FROM frames ORDER BY seq DESC LIMIT 1').fetchone()
        metadata=json.loads((route/'route.json').read_text())
        if first is None or not conn.execute('SELECT 1 FROM assets LIMIT 1').fetchone():raise ValueError('没有真实观测图像可导出')
        frames=iter(conn.execute('SELECT payload FROM frames ORDER BY seq'))
        frame=json.loads(next(frames)[0]);next_row=next(frames,None);next_frame=json.loads(next_row[0]) if next_row else None
        assets=iter(conn.execute('SELECT * FROM assets ORDER BY seq,id'));next_asset=next(assets,None)
        from .storage import trajectory_samples
        trail=trajectory_samples(conn)

        roads=json.loads((route/'map.json').read_text()) if (route/'map.json').exists() else {'roads':[],'reference_route':[]}
        fontfile=next((p for p in [Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),Path('/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf')] if p.exists()),None)
        font=ImageFont.truetype(str(fontfile),17) if fontfile else ImageFont.load_default()
        big=ImageFont.truetype(str(fontfile),25) if fontfile else font
        caption_fonts=[font]+[ImageFont.truetype(str(fontfile),size) for size in [16,15,14]] if fontfile else [font]
        fps=10;start=frame['sim_time'];duration=max(.1,last[0]-start)
        total=int(math.ceil(duration*fps))+1
        error_log=(output/'ffmpeg.log').open('wb')
        ff=subprocess.Popen(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','1280x720','-r',str(fps),'-i','-','-an','-c:v','libx264','-threads','2','-preset','veryfast','-crf','22','-pix_fmt','yuv420p','-movflags','+faststart',str(tmp)],stdin=subprocess.PIPE,stderr=error_log)
        def scalar(value,digits=3,signed=False):
            if type(value) not in [int,float] or not math.isfinite(value):return 'N/A'
            return format(value,('+' if signed else '')+'.'+str(digits)+'f')
        def camera_panel(asset,w,h):
            image=Image.new('RGB',(w,h),'#102333')
            if asset:
                source = bev_image(within(route, route/asset['path'], True), asset_overlay(route, asset)) if asset['camera']['role']=='simulator_bev' else Image.open(within(route,route/asset['path'],True))
                with source as original:
                    original=original.convert('RGB');original.thumbnail((w,h));image.paste(original,((w-original.width)//2,(h-original.height)//2))
            else:ImageDraw.Draw(image).text((15,20),'NO RECORDED IMAGE',font=font,fill='#a9c3d6')
            return image
        def geometry_panel(w,h,frame,index,kind):
            image=Image.new('RGB',(w,h),'white');draw=ImageDraw.Draw(image)
            if kind=='map':
                coords=[r['xyz'] for r in roads.get('reference_route',[])];actual=[p['xyz'] for p in trail if p['seq']<=frame['seq']];points=coords+actual
                if not points:return image
                xs=[p[0] for p in points];ys=[p[1] for p in points];cx=(min(xs)+max(xs))/2;cy=(min(ys)+max(ys))/2;span=max(max(xs)-min(xs),max(ys)-min(ys),40)+20;scale=min(w,h)/span
                def xy(p):return (w/2+(p[0]-cx)*scale,h/2+(p[1]-cy)*scale)
                for road in roads.get('roads',[]):
                    if len(road['points'])>1:draw.line([xy(p) for p in road['points']],fill='#e0e8ef',width=max(2,int(road['width']*scale)))
                if len(coords)>1:draw.line([xy(p) for p in coords],fill='#91a6be',width=3)
                if len(actual)>1:draw.line([xy(p) for p in actual],fill='#008f85',width=4)
                if actual:
                    ex,ey=xy(actual[-1]);draw.rectangle((ex-10,ey-7,ex+10,ey+7),fill='white',outline='#e32139',width=3)
            else:
                paths=(frame.get('prediction') or {}).get('paths',[]);points=[p for path in paths for p in path['points']]+[[0,0]];xs=[p[0] for p in points];ys=[p[1] for p in points];xmin=min(xs)-1;xmax=max(xs)+1;ymin=min(ys)-1;ymax=max(ys)+1;scale=min((w-25)/max(xmax-xmin,.1),(h-25)/max(ymax-ymin,.1))
                def xy(p):return (w/2+(p[0]-(xmin+xmax)/2)*scale,h/2-(p[1]-(ymin+ymax)/2)*scale)
                for i,path in enumerate(paths):
                    if len(path['points'])>1:draw.line([xy(p) for p in path['points']],fill=['#e78749','#008f85','#6089c7'][i%3],width=3)
            return image
        idx=0;current_assets={}
        for number in range(total):
            at=start+number/fps
            while next_frame and next_frame['sim_time']<=at:
                frame=next_frame;idx+=1;next_row=next(frames,None);next_frame=json.loads(next_row[0]) if next_row else None
            while next_asset and next_asset['seq']<=frame['seq']:
                asset=dict(next_asset);asset['camera']=camera_description(asset['sensor_id'],sensor_spec(metadata,asset['sensor_id']))
                current_assets[asset['sensor_id']]=asset;next_asset=next(assets,None)
            canvas=Image.new('RGB',(1280,720),'#edf2f6');d=ImageDraw.Draw(canvas)
            d.rectangle((0,0,1280,70),fill='#102333');d.text((24,20),'E2E-AD / RECORDED EVALUATION',font=big,fill='white')
            d.text((800,25),'Frame %s  |  Sim %.2fs' % (frame.get('carla_frame'),frame['sim_time']-start),font=font,fill='#b8d7ea')
            import re
            preferred=current_assets.get(layout['bev_sensor'])
            bev=preferred if preferred and preferred['camera']['role']=='simulator_bev' else next((a for a in current_assets.values() if a['camera']['role']=='simulator_bev'),None)
            main=current_assets.get(layout['main_sensor']) or next((a for a in current_assets.values() if a is not bev),None)
            panels=[('MAIN: '+video_camera_label(main),'camera',main),('BEV: '+video_camera_label(bev),'camera',bev)]
            if layout['include_other_cameras']:panels.extend((video_camera_label(a),'camera',a) for a in current_assets.values() if a is not main and a is not bev)
            if layout['include_world_map']:panels.append(('REFERENCE + ACTUAL WORLD XY','map',None))
            if layout['include_model_prediction']:panels.append(('MODEL LOCAL XY','prediction',None))
            columns=2 if len(panels)<=4 else 3;rows=math.ceil(len(panels)/columns);pw=(1240-(columns-1)*12)//columns;ph=(530-(rows-1)*12)//rows
            for j,(label,kind,asset) in enumerate(panels):
                x=20+(j%columns)*(pw+12);y=86+(j//columns)*(ph+12)
                image=camera_panel(asset,pw,ph-28) if kind=='camera' else geometry_panel(pw,ph-28,frame,idx,kind)
                canvas.paste(image,(x,y+28));d.rectangle((x,y,x+pw,y+28),fill='#1d3649')
                suffix=(' | sensor '+str(asset['sensor_frame'])) if asset else ''
                title,title_font=fitted_panel_caption(d,label,suffix,caption_fonts,pw-18)
                d.text((x+9,y+4),title,font=title_font,fill='white')
            c=frame.get('control',{});d.rectangle((0,630,1280,720),fill='#102333')
            speed=frame.get('speed_mps')
            values='Speed %s km/h   Steer %s   Throttle %s   Brake %s' % (scalar(speed*3.6 if type(speed) in [int,float] else None,1),scalar(c.get('steer'),signed=True),scalar(c.get('throttle')),scalar(c.get('brake')))
            if layout['include_controls']:d.text((22,646),values,font=big,fill='white')
            d.text((22,686),'Action %s | Recorded observations only | %s' % (frame.get('action_index',frame['seq']+1),route.name),font=font,fill='#b8d7ea')
            ff.stdin.write(canvas.tobytes())
            if number%30==0:budget.check(ff);state.update(frames=number,total_frames=total);atomic_json(output/'export.json',state)
        ff.stdin.close();code=ff.wait(timeout=120)
        if code:raise RuntimeError('ffmpeg退出码 '+str(code))
        # 完整解码验证后才原子替换正式视频，失败时保留已有正式导出。
        test=subprocess.run(['ffmpeg','-v','error','-i',str(tmp),'-f','null','-'],capture_output=True,timeout=120)
        if test.returncode:raise RuntimeError('MP4完整解码失败')
        tmp.replace(output/'replay.mp4')
        state.update(status='ready',ended_at=now(),frames=total,fps=fps,duration_seconds=total/fps,bytes=(output/'replay.mp4').stat().st_size)
    except Exception as exc:
        if ff and ff.poll() is None:ff.terminate();ff.wait(timeout=10)
        if tmp.exists():tmp.unlink()
        state.update(status='error',error=type(exc).__name__+': '+str(exc),ended_at=now())
    finally:
        if conn:conn.close()
        if error_log:error_log.close()
    atomic_json(output/'export.json',state)
    return state

def export_task_archive(run_dir,limits=None):
    """整次任务的离线ZIP：每条路线延迟加载自己的数据，Windows/macOS解压后打开HTML即可回放。"""
    import zipfile
    import os
    import hashlib
    from .common import HOME, normalize_retention
    from .storage import read_json,run_info,route_summary,resource_usage
    run_dir=Path(run_dir).resolve();out=run_dir/'exports';out.mkdir(exist_ok=True)
    status={'status':'running','started_at':now(),'routes_written':0}
    budget=ExportBudget(status,limits)
    atomic_json(out/'archive.json',status);partial=out/'task-replay.partial.zip'
    try:
        budget.check()
        info=run_info(run_dir)
        if info['process_alive']:raise RuntimeError('整次任务仍在运行，不能封存离线包')
        if info.get('expected_routes') and not info.get('task_complete'):
            raise RuntimeError('整次任务尚未完成：%s/%s条已有官方结果' % (info.get('finished_routes',0),info['expected_routes']))
        # 先固定本次读取的身份，不能在封装结束后才给旧内容贴上新版本标记。
        fingerprint=viewer_fingerprint()
        data_fingerprint=archive_source_fingerprint(run_dir)
        routes=[p.parent for p in sorted(run_dir.glob('routes/*/route.json'))]
        summaries=[route_summary(p) for p in routes]
        from .storage import language_events
        vl_events=language_events(run_dir)
        manifest={'run':info,'routes_meta':summaries,'routes':{},'chunks':{},'usage_chunks':{},'vl_events':vl_events[-100:],'resources':resource_usage(run_dir, limit=1),'resource_index':{},'policy':normalize_retention(read_json(run_dir/'run.json',{}).get('config',{}).get('retention',{})),'offline':True}
        class BoundedArchive(zipfile.ZipFile):
            # zipfile需要在内存保留中央目录。到达明确边界就报错，绝不截断成“完整包”。
            def _writecheck(self,zinfo):
                if len(self.filelist)>=budget.limits['archive_entries']:raise ValueError('离线包超过%s项安全上限，请按任务拆分归档或保留服务器回放'%budget.limits['archive_entries'])
                return super()._writecheck(zinfo)
        with BoundedArchive(partial,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=3,allowZip64=True) as archive:
            from .common import presentation_asset
            index=presentation_asset('web/index.html').read_text().replace('href="/style.css"','href="style.css"').replace('src="/app.js"','src="app.js"').replace('src="/scene.js"','src="scene.js"').replace('href="/"','href="index.html"')
            index=index.replace('src="/vl.js"','src="vl.js"').replace('href="/vl.css"','href="vl.css"')
            index=index.replace('href="/GPU-CPU-usage-record/', 'href="GPU-CPU-usage-record/').replace('src="/GPU-CPU-usage-record/', 'src="GPU-CPU-usage-record/')
            index=index.replace('<script src="app.js">','<script src="task-data.js"></script><script src="app.js">')
            archive.writestr('index.html',index)
            names=['app.js','scene.js','style.css']
            names += [name for name in ['vl.js','vl.css'] if (HOME/'web'/name).is_file()]
            for name in names:archive.write(presentation_asset('web/'+name),name)
            for name in ['panel.js','panel.css']:
                archive.write(presentation_asset('GPU-CPU-usage-record/'+name),'GPU-CPU-usage-record/'+name)
            # 资源历史也分块；manifest只保留每个worker的最近一条及块索引。
            for source in sorted(run_dir.glob('workers/*/GPU-CPU-usage-record/samples.jsonl')):
                worker=source.parent.parent.name;index=[];batch=[]
                with source.open() as stream:
                    for line in stream:
                        try:batch.append(json.loads(line))
                        except ValueError:continue
                        if len(batch)==180:
                            key='usage/'+worker+'/'+str(len(index))+'.js'
                            archive.writestr(key,'window.E2E_OFFLINE.usage_chunks['+json.dumps(key)+']='+json.dumps(batch,ensure_ascii=True)+';')
                            index.append(dict(path=key,first=batch[0]['recorded_at'],last=batch[-1]['recorded_at']));batch=[]
                if batch:
                    key='usage/'+worker+'/'+str(len(index))+'.js'
                    archive.writestr(key,'window.E2E_OFFLINE.usage_chunks['+json.dumps(key)+']='+json.dumps(batch,ensure_ascii=True)+';')
                    index.append(dict(path=key,first=batch[0]['recorded_at'],last=batch[-1]['recorded_at']))
                manifest['resource_index'][worker]=index
                archive.write(source,'usage/'+worker+'/samples.jsonl')
            for source in run_dir.glob('vl_events_*.jsonl'):archive.write(source,'language/'+source.name)
            archive.writestr('task-data.js','window.E2E_OFFLINE='+json.dumps(manifest,ensure_ascii=True)+';\n')
            archive.writestr('OFFLINE_README.txt','E2E-AD OFFLINE REPLAY\nExtract the entire ZIP, then open index.html (file://) in Edge or Chrome.\nDo not open a preview inside the ZIP or save the server page using Ctrl+S.\nAll routes, actions, camera/BEV views and telemetry are local. No CARLA, Python or server is required.\nOriginal task: '+run_dir.name+'\n')
            for route,meta in zip(routes,summaries):
                within(run_dir,route,True);conn=connect_route(route)
                if conn is None:continue
                try:
                    chunks=[];batch=[];available=[];latest={};size=0
                    frames=iter(conn.execute('SELECT payload FROM frames ORDER BY seq'))
                    assets=iter(conn.execute('SELECT * FROM assets ORDER BY seq,id'));pending=next(assets,None)
                    def flush_chunk():
                        nonlocal batch,available,size
                        if not batch:return
                        budget.check()
                        key='routes/'+route.name+'/chunk_'+str(len(chunks))+'.js'
                        data={'frames':batch,'assets':available}
                        archive.writestr(key,'window.E2E_OFFLINE.chunks['+json.dumps(key)+']='+json.dumps(data,ensure_ascii=True)+';')
                        chunks.append(dict(path=key,first=batch[0]['seq'],last=batch[-1]['seq']))
                        batch=[];available=list(latest.values());size=0
                    for row in frames:
                        frame=json.loads(row[0]);frame.setdefault('action_index',frame['seq']+1)
                        from .storage import resolve_frame_language
                        frame=resolve_frame_language(conn,frame)
                        # 问答引用与事后附件在这里才还原；预算按还原后的动作计数，
                        # 避免很小的数据库引用在浏览器中展开成一大块文本。
                        encoded=len(json.dumps(frame,ensure_ascii=True))
                        if batch and (len(batch)>=250 or size+encoded>4*1024**2):flush_chunk()
                        while pending and pending['seq']<=frame['seq']:
                            asset=dict(pending);path=within(route,route/asset['path'])
                            if path.is_file():
                                archive.write(path,'routes/'+route.name+'/'+asset['path'])
                                displayed=dict(asset,camera=camera_description(asset['sensor_id'],sensor_spec(meta,asset['sensor_id'])))
                                if displayed['camera']['role']=='simulator_bev':
                                    displayed['raw_path']=asset['path'];displayed['path']=str(Path(asset['path']).with_suffix('.bev.png'))
                                    archive.writestr('routes/'+route.name+'/'+displayed['path'],bev_png(route,asset))
                                available.append(displayed);latest[asset['sensor_id']]=displayed
                            pending=next(assets,None)
                        batch.append(frame);size+=encoded
                    if (batch or chunks) and not latest:raise ValueError('路线图像缓存已过期，无法制作完整离线回放：'+route.name)
                    from .storage import trajectory_samples
                    data={'map':read_json(route/'map.json',{'roads':[],'reference_route':[]}), 'summary':meta,'trajectory':trajectory_samples(conn)}
                    if chunks:
                        flush_chunk();data.update(chunks=chunks,frames=[],assets=[])
                    else:data.update(frames=batch,assets=available)
                finally:conn.close()
                assignment='window.E2E_OFFLINE.routes['+json.dumps(route.name)+']='+json.dumps(data,ensure_ascii=True)+';\n'
                archive.writestr('routes/'+route.name+'/data.js',assignment)
                if meta.get('export',{}).get('status')=='ready' and (route/'video/replay.mp4').is_file():archive.write(route/'video/replay.mp4','routes/'+route.name+'/replay.mp4')
                budget.check();status['routes_written']+=1;atomic_json(out/'archive.json',status)
        with zipfile.ZipFile(partial) as archive:
            failure=archive.testzip()
            if failure:raise RuntimeError('ZIP校验失败：'+failure)
        if fingerprint!=viewer_fingerprint() or data_fingerprint!=archive_source_fingerprint(run_dir):
            raise RuntimeError('导出期间页面或任务数据发生变化，请在更新完成后重新导出；原始记录保留')
        partial.replace(out/'task-replay.zip')
        status.update(status='ready',ended_at=now(),bytes=(out/'task-replay.zip').stat().st_size,download_name=run_dir.name+'_replay.zip',viewer_fingerprint=fingerprint,task_data_fingerprint=data_fingerprint)
    except Exception as exc:
        if partial.exists():partial.unlink()
        status.update(status='error',ended_at=now(),error=type(exc).__name__+': '+str(exc))
    atomic_json(out/'archive.json',status);return status
