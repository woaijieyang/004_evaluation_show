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


def viewer_fingerprint():
    '''界面、资源板块与BEV绘制逻辑任一更新，旧离线包均应重新生成。'''
    import hashlib
    from .common import HOME
    files = ['web/index.html','web/app.js','web/scene.js','web/style.css','GPU-CPU-usage-record/panel.js',
             'GPU-CPU-usage-record/panel.css','b2d_show/simulator.py']
    return hashlib.sha256(b''.join((HOME/name).read_bytes() for name in files)).hexdigest()

def archive_source_fingerprint(run_dir):
    import hashlib
    digest=hashlib.sha256()
    meta=json.loads((Path(run_dir)/'run.json').read_text())
    digest.update(json.dumps({key:meta.get(key) for key in ['run_id','model','label','profile','status','ended_at','worker_count']},sort_keys=True).encode())
    for path in sorted(Path(run_dir).glob('routes/*/route.json')):
        digest.update(str(path.parent.name).encode());digest.update(path.read_bytes())
        for name in ['result.json','map.json']:
            source=path.parent/name
            if source.is_file():digest.update(source.read_bytes())
    for source in sorted(Path(run_dir).glob('vl_events_*.jsonl')):digest.update(source.read_bytes())
    return digest.hexdigest()

def normalize_video_layout(value=None):
    result=dict(DEFAULT_VIDEO_LAYOUT)
    for key,item in (value or {}).items():
        if key not in result:raise ValueError('未知视频布局字段：'+key)
        if key.startswith('include_') and type(item) is not bool:raise ValueError(key+'必须是bool')
        if key.endswith('_sensor') and (not isinstance(item,str) or len(item)>80):raise ValueError(key+'必须是sensor ID字符串')
        result[key]=item
    return result

def export_video(route,layout=None):
    from PIL import Image, ImageDraw, ImageFont
    route=Path(route).resolve(); output=route/'video';output.mkdir(exist_ok=True)
    layout=normalize_video_layout(layout)
    state={'status':'running','started_at':now(),'frames':0,'layout':layout,'presentation_version':PRESENTATION_VERSION,'timing':'recorded simulation time; repeated visual states are explicit frame holds'}
    atomic_json(output/'export.json',state)
    tmp=output/'replay.partial.mp4'
    ff=None
    try:
        if not shutil.which('ffmpeg'):raise RuntimeError('ffmpeg不可用')
        conn=connect_route(route)
        rows=conn.execute('SELECT payload FROM frames ORDER BY seq').fetchall()
        metadata=json.loads((route/'route.json').read_text())
        assets=[dict(x,camera=camera_description(x['sensor_id'],sensor_spec(metadata,x['sensor_id']))) for x in conn.execute('SELECT * FROM assets ORDER BY seq,id')];conn.close()
        frames=[json.loads(r[0]) for r in rows]
        if not frames or not assets:raise ValueError('没有真实观测图像可导出')
        roads=json.loads((route/'map.json').read_text()) if (route/'map.json').exists() else {'roads':[],'reference_route':[]}
        fontfile=next((p for p in [Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),Path('/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf')] if p.exists()),None)
        font=ImageFont.truetype(str(fontfile),17) if fontfile else ImageFont.load_default()
        big=ImageFont.truetype(str(fontfile),25) if fontfile else font
        fps=10;start=frames[0]['sim_time'];duration=max(.1,frames[-1]['sim_time']-start)
        total=int(math.ceil(duration*fps))+1
        ff=subprocess.Popen(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','1280x720','-r',str(fps),'-i','-','-an','-c:v','libx264','-threads','2','-preset','veryfast','-crf','22','-pix_fmt','yuv420p','-movflags','+faststart',str(tmp)],stdin=subprocess.PIPE,stderr=(output/'ffmpeg.log').open('wb'))
        def scalar(value,digits=3,signed=False):
            if type(value) not in [int,float] or not math.isfinite(value):return 'N/A'
            return format(value,('+' if signed else '')+'.'+str(digits)+'f')
        def camera_panel(asset,w,h):
            image=Image.new('RGB',(w,h),'#102333')
            if asset:
                source = bev_image(within(route, route/asset['path'], True), asset_overlay(route, asset)) if asset['camera']['role']=='simulator_bev' else Image.open(within(route,route/asset['path'],True))
                with source as original:
                    original=original.convert('RGB');original.thumbnail((w,h));image.paste(original,((w-original.width)//2,(h-original.height)//2))
            else:ImageDraw.Draw(image).text((15,20),'NO RECORDED BEV',font=font,fill='#a9c3d6')
            return image
        def geometry_panel(w,h,frame,index,kind):
            image=Image.new('RGB',(w,h),'white');draw=ImageDraw.Draw(image)
            if kind=='map':
                coords=[r['xyz'] for r in roads.get('reference_route',[])];actual=[f['pose']['xyz'] for f in frames[:index+1] if f.get('pose')];points=coords+actual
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
        idx=0;ai=0;current_assets={};trajectory=[]
        for number in range(total):
            at=start+number/fps
            while idx+1<len(frames) and frames[idx+1]['sim_time']<=at:idx+=1
            frame=frames[idx]
            while ai<len(assets) and assets[ai]['seq']<=frame['seq']:
                current_assets[assets[ai]['sensor_id']]=assets[ai];ai+=1
            canvas=Image.new('RGB',(1280,720),'#edf2f6');d=ImageDraw.Draw(canvas)
            d.rectangle((0,0,1280,70),fill='#102333');d.text((24,20),'E2E-AD / RECORDED EVALUATION',font=big,fill='white')
            d.text((800,25),'Frame %s  |  Sim %.2fs' % (frame.get('carla_frame'),frame['sim_time']-start),font=font,fill='#b8d7ea')
            import re
            preferred=current_assets.get(layout['bev_sensor'])
            bev=preferred if preferred and preferred['camera']['role']=='simulator_bev' else next((a for a in current_assets.values() if a['camera']['role']=='simulator_bev'),None)
            main=current_assets.get(layout['main_sensor']) or next((a for a in current_assets.values() if a is not bev),None)
            panels=[('MAIN: '+str(main['sensor_id'] if main else 'missing'),'camera',main),('BEV: '+str(bev['sensor_id'] if bev else 'not recorded'),'camera',bev)]
            if layout['include_other_cameras']:panels.extend((a['sensor_id'],'camera',a) for a in current_assets.values() if a is not main and a is not bev)
            if layout['include_world_map']:panels.append(('REFERENCE + ACTUAL WORLD XY','map',None))
            if layout['include_model_prediction']:panels.append(('MODEL LOCAL XY','prediction',None))
            columns=2 if len(panels)<=4 else 3;rows=math.ceil(len(panels)/columns);pw=(1240-(columns-1)*12)//columns;ph=(530-(rows-1)*12)//rows
            for j,(label,kind,asset) in enumerate(panels):
                x=20+(j%columns)*(pw+12);y=86+(j//columns)*(ph+12)
                image=camera_panel(asset,pw,ph-28) if kind=='camera' else geometry_panel(pw,ph-28,frame,idx,kind)
                canvas.paste(image,(x,y+28));d.rectangle((x,y,x+pw,y+28),fill='#1d3649')
                d.text((x+9,y+4),label+((' | sensor '+str(asset['sensor_frame'])) if asset else ''),font=font,fill='white')
            c=frame.get('control',{});d.rectangle((0,630,1280,720),fill='#102333')
            speed=frame.get('speed_mps')
            values='Speed %s km/h   Steer %s   Throttle %s   Brake %s' % (scalar(speed*3.6 if type(speed) in [int,float] else None,1),scalar(c.get('steer'),signed=True),scalar(c.get('throttle')),scalar(c.get('brake')))
            if layout['include_controls']:d.text((22,646),values,font=big,fill='white')
            d.text((22,686),'Action %s | Recorded observations only | %s' % (frame.get('action_index',frame['seq']+1),route.name),font=font,fill='#b8d7ea')
            ff.stdin.write(canvas.tobytes())
            if number%30==0:state.update(frames=number,total_frames=total);atomic_json(output/'export.json',state)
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
    atomic_json(output/'export.json',state)
    return state

def export_task_archive(run_dir):
    """整次任务的离线ZIP：每条路线延迟加载自己的数据，Windows解压后双击HTML即可回放。"""
    import zipfile
    import os
    import hashlib
    from .common import HOME, normalize_retention
    from .storage import read_json,run_info,route_summary,resource_usage
    run_dir=Path(run_dir).resolve();out=run_dir/'exports';out.mkdir(exist_ok=True)
    status={'status':'running','started_at':now(),'routes_written':0}
    atomic_json(out/'archive.json',status);partial=out/'task-replay.partial.zip'
    try:
        info=run_info(run_dir)
        if info['process_alive']:raise RuntimeError('整次任务仍在运行，不能封存离线包')
        if info.get('expected_routes') and not info.get('task_complete'):
            raise RuntimeError('整次任务尚未完成：%s/%s条已有官方结果' % (info.get('finished_routes',0),info['expected_routes']))
        routes=[p.parent for p in sorted(run_dir.glob('routes/*/route.json'))]
        summaries=[route_summary(p) for p in routes]
        vl_events=[]
        for source in run_dir.glob('vl_events_*.jsonl'):
            within(run_dir,source,True)
            for line in source.read_text().splitlines():
                if line.strip():vl_events.append(json.loads(line))
        manifest={'run':info,'routes_meta':summaries,'routes':{},'vl_events':vl_events,'resources':resource_usage(run_dir, limit=None),'policy':normalize_retention(read_json(run_dir/'run.json',{}).get('config',{}).get('retention',{})),'offline':True}
        with zipfile.ZipFile(partial,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=3,allowZip64=True) as archive:
            index=(HOME/'web/index.html').read_text().replace('href="/style.css"','href="style.css"').replace('src="/app.js"','src="app.js"').replace('src="/scene.js"','src="scene.js"').replace('href="/"','href="index.html"')
            index=index.replace('href="/GPU-CPU-usage-record/', 'href="GPU-CPU-usage-record/').replace('src="/GPU-CPU-usage-record/', 'src="GPU-CPU-usage-record/')
            index=index.replace('<script src="app.js">','<script src="task-data.js"></script><script src="app.js">')
            archive.writestr('index.html',index)
            for name in ['app.js','scene.js','style.css']:archive.write(HOME/'web'/name,name)
            for name in ['panel.js','panel.css']:
                archive.write(HOME/'GPU-CPU-usage-record'/name,'GPU-CPU-usage-record/'+name)
            archive.writestr('task-data.js','window.E2E_OFFLINE='+json.dumps(manifest,ensure_ascii=True)+';\n')
            archive.writestr('OFFLINE_README.txt','WINDOWS OFFLINE REPLAY\nExtract the entire ZIP, then open index.html (file://) in Edge or Chrome.\nDo not open a preview inside the ZIP or save the server page using Ctrl+S.\nAll routes, actions, camera/BEV views and telemetry are local. No CARLA, Python or server is required.\nOriginal task: '+run_dir.name+'\n')
            for route,meta in zip(routes,summaries):
                within(run_dir,route,True);conn=connect_route(route);frames=[];assets=[]
                if conn:
                    try:
                        frames=[json.loads(r[0]) for r in conn.execute('SELECT payload FROM frames ORDER BY seq')]
                        assets=[dict(r) for r in conn.execute('SELECT * FROM assets ORDER BY seq,id')]
                    finally:conn.close()
                available=[]
                for asset in assets:
                    path=within(route,route/asset['path'])
                    if path.is_file():
                        archive.write(path,'routes/'+route.name+'/'+asset['path'])
                        displayed = dict(asset,camera=camera_description(asset['sensor_id'],sensor_spec(meta,asset['sensor_id'])))
                        if displayed['camera']['role']=='simulator_bev':
                            displayed['raw_path'] = asset['path']
                            displayed['path'] = str(Path(asset['path']).with_suffix('.bev.png'))
                            archive.writestr('routes/'+route.name+'/'+displayed['path'], bev_png(route, asset))
                        available.append(displayed)
                if frames and not available:raise ValueError('路线图像缓存已过期，无法制作完整离线回放：'+route.name)
                for frame in frames:frame.setdefault('action_index',frame['seq']+1)
                data={'map':read_json(route/'map.json',{'roads':[],'reference_route':[]}), 'frames':frames,'assets':available,'summary':meta}
                assignment='window.E2E_OFFLINE.routes['+json.dumps(route.name)+']='+json.dumps(data,ensure_ascii=True)+';\n'
                archive.writestr('routes/'+route.name+'/data.js',assignment)
                if meta.get('export',{}).get('status')=='ready' and (route/'video/replay.mp4').is_file():archive.write(route/'video/replay.mp4','routes/'+route.name+'/replay.mp4')
                status['routes_written']+=1;atomic_json(out/'archive.json',status)
        with zipfile.ZipFile(partial) as archive:
            failure=archive.testzip()
            if failure:raise RuntimeError('ZIP校验失败：'+failure)
        partial.replace(out/'task-replay.zip')
        fingerprint=viewer_fingerprint()
        status.update(status='ready',ended_at=now(),bytes=(out/'task-replay.zip').stat().st_size,download_name=run_dir.name+'_replay.zip',viewer_fingerprint=fingerprint,task_data_fingerprint=archive_source_fingerprint(run_dir))
    except Exception as exc:
        if partial.exists():partial.unlink()
        status.update(status='error',ended_at=now(),error=type(exc).__name__+': '+str(exc))
    atomic_json(out/'archive.json',status);return status
