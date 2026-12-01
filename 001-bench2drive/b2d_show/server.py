"""独立只读回放HTTP服务；所有请求按run/route身份定位，不提供任意文件读取。"""
import concurrent.futures
import json
import mimetypes
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from .common import HOME, atomic_json, clean_id, now, process_alive, within, task_workers, metadata_lock, normalize_retention
from .storage import (connect_route, read_json, route_metadata, completed_routes, run_info,
                      storage_bytes, route_summary, export_status, resource_usage)

class ShowServer(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, config):
        self.config = config
        self.root = Path(config['storage_root']).resolve(); self.root.mkdir(parents=True, exist_ok=True)
        self.exports = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix='video-export')
        self.export_jobs = set(); self.export_lock = threading.Lock()
        self.config_lock=threading.Lock()
        super().__init__((config['service']['host'], int(config['service']['port'])), Handler)

    def route_path(self, run_id, route_id):
        run_id = clean_id(run_id); route_id = clean_id(route_id)
        run = within(self.root, self.root / run_id, True)
        if read_json(run / 'run.json', {}).get('run_id') != run_id:
            raise FileNotFoundError(run_id)
        route = within(run, run / 'routes' / route_id, True)
        if read_json(route / 'route.json', {}).get('route_id') != route_id:
            raise FileNotFoundError(route_id)
        return route

class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, fmt, *args):
        if args and str(args[1] if len(args)>1 else '') not in ['200', '304']:
            super().log_message(fmt, *args)

    def respond(self, value, status=200):
        data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status); self.send_header('Content-Type', 'application/json; charset=utf-8'); self.send_header('Content-Length', str(len(data))); self.send_header('Cache-Control', 'no-store'); self.end_headers(); self.wfile.write(data)

    def image_bytes(self, data):
        '''展示副本按 PNG 返回；原始 JPEG 的读取接口和缓存保持独立。'''
        self.send_response(200)
        self.send_header('Content-Type', 'image/png')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'private, max-age=3600')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers(); self.wfile.write(data)

    def secure_request(self, mutation=False):
        host = self.headers.get('Host', '')
        if not re.fullmatch(r'(127\.0\.0\.1|localhost)(:\d+)?', host):
            raise PermissionError('仅允许loopback Host')
        if mutation:
            origin = self.headers.get('Origin')
            if origin and origin not in ['http://' + host, 'https://' + host]:
                raise PermissionError('拒绝跨域修改')
            if not self.headers.get('Content-Type', '').startswith('application/json'):
                raise PermissionError('需要application/json')

    def do_GET(self):
        try:
            self.secure_request()
            self.get()
        except (ValueError, PermissionError) as exc:
            self.respond({'error': str(exc)}, 403)
        except FileNotFoundError:
            self.respond({'error': '记录/资源不存在'}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            self.respond({'error': type(exc).__name__ + ': ' + str(exc)}, 500)

    def get(self):
        url = urlparse(self.path); path = unquote(url.path); query = parse_qs(url.query)
        if path in ['/', '/app.js', '/scene.js', '/style.css']:
            return self.file(HOME / 'web' / {'/':'index.html', '/app.js':'app.js', '/scene.js':'scene.js', '/style.css':'style.css'}[path])
        if path in ['/GPU-CPU-usage-record/panel.js', '/GPU-CPU-usage-record/panel.css']:
            return self.file(HOME/path.lstrip('/'))
        if path == '/api/health':
            return self.respond({'service': 'E2E-AD-show', 'schema_version': 1, 'root': str(self.server.root), 'poll_ms':self.server.config['service'].get('poll_ms',1000),'at': now()})
        if path == '/api/runs':
            runs = [run_info(p.parent) for p in sorted(self.server.root.glob('*/run.json'), reverse=True)]
            runs = [r for r in runs if r]
            terms = query.get('q', [''])[0].casefold().split()
            kind = query.get('kind', [''])[0]
            runs = [r for r in runs if (not kind or r.get('kind') == kind) and
                    all(term in json.dumps([r.get(k) for k in ['run_id','label','model','dataset','expected_routes','kind']], ensure_ascii=False).casefold() for term in terms)]
            return self.respond({'runs': runs, 'retention': self.server.config['retention']})
        if path=='/api/policy':return self.respond(self.server.config['retention'])
        if path=='/api/video-layout':
            from .video import normalize_video_layout
            return self.respond(normalize_video_layout(self.server.config.get('video',{})))
        usage = re.fullmatch(r'/api/runs/([^/]+)/resources', path)
        if usage:
            run = within(self.server.root, self.server.root/clean_id(usage[1]), True)
            limit=min(180,max(1,int(query.get('limit',['180'])[0])))
            return self.respond(resource_usage(run, limit=limit, at=query.get('at', [None])[0]))
        archive=re.fullmatch(r'/api/runs/([^/]+)/archive(?:/(download))?',path)
        if archive:
            run=self.server.root/clean_id(archive[1]);within(self.server.root,run,True)
            if archive[2]:return self.file(within(run,run/'exports/task-replay.zip',True),download=True,download_name=run.name+'_replay.zip')
            status=read_json(run/'exports/archive.json',{'status':'not_requested'})
            if status['status']=='ready':
                from .video import archive_source_fingerprint,viewer_fingerprint
                fingerprint=viewer_fingerprint()
                if status.get('viewer_fingerprint')!=fingerprint or status.get('task_data_fingerprint')!=archive_source_fingerprint(run):status={**status,'status':'stale','reason':'task or viewer updated; regenerate offline package'}
            return self.respond(status)
        match = re.fullmatch(r'/api/runs/([^/]+)/vl-events', path)
        if match:
            run_id=clean_id(match[1]);run=within(self.server.root,self.server.root/run_id,True)
            events=[]
            for p in run.glob('vl_events_*.jsonl'):
                within(run,p,True)
                # 有界窗口，独立VLM进程事件不能凭相同整数擅自绑定当前CARLA帧。
                with p.open() as f:
                    from collections import deque
                    for line in deque(f,maxlen=100):
                        try:events.append(json.loads(line))
                        except ValueError:pass
            return self.respond({'events':sorted(events,key=lambda x:x['recorded_at'])[-100:]})
        match = re.fullmatch(r'/api/runs/([^/]+)/routes', path)
        if match:
            run_id = clean_id(match[1]); run = within(self.server.root, self.server.root / run_id, True)
            return self.respond({'run': run_info(run), 'routes': [route_summary(p.parent) for p in sorted(run.glob('routes/*/route.json'))]})
        match = re.fullmatch(r'/api/runs/([^/]+)/routes/([^/]+)(?:/(.*))?', path)
        if not match:
            raise FileNotFoundError(path)
        run_id, route_id, action = match.groups(); route = self.server.route_path(run_id, route_id)
        if not action:
            return self.respond(route_summary(route))
        if action == 'map':
            return self.respond(read_json(route / 'map.json', {'roads': [], 'reference_route': [], 'missing': True}))
        if action == 'export':
            return self.respond(export_status(route))
        if action == 'video':
            return self.file(within(route, route / 'video/replay.mp4', True), download=query.get('download') == ['1'],download_name=run_id+'_'+route_id+'.mp4')
        conn = connect_route(route)
        if not conn:
            return self.respond({'frames': [], 'pending': True})
        try:
            if action == 'frames':
                after = int(query.get('after', [-1])[0]); limit = min(2000, max(1, int(query.get('limit', [500])[0])))
                rows = conn.execute('SELECT payload FROM frames WHERE seq>? ORDER BY seq LIMIT ?', (after, limit)).fetchall()
                return self.respond({'frames': [json.loads(r[0]) for r in rows], 'next': json.loads(rows[-1][0])['seq'] if rows else after})
            if action == 'frame':
                seq = query.get('seq', ['latest'])[0]
                row = conn.execute('SELECT payload FROM frames ORDER BY seq DESC LIMIT 1').fetchone() if seq == 'latest' else conn.execute('SELECT payload FROM frames WHERE seq<=? ORDER BY seq DESC LIMIT 1', (int(seq),)).fetchone()
                if row is None:
                    return self.respond({'frame': None})
                payload = json.loads(row[0]); requested = payload['seq']
                payload.setdefault('action_index',payload['seq']+1)
                images = conn.execute('SELECT a.* FROM assets a JOIN (SELECT sensor_id,max(seq) s FROM assets WHERE seq<=? GROUP BY sensor_id) b ON a.sensor_id=b.sensor_id AND a.seq=b.s ORDER BY a.id', (requested,)).fetchall()
                # 重用较早的已采集图像时明确标记其观察帧，绝不宣称新帧已有图像。
                from .simulator import camera_description, sensor_spec
                metadata=route_metadata(route)
                payload['display_images'] = [dict(x,camera=camera_description(x['sensor_id'],sensor_spec(metadata,x['sensor_id']))) for x in images if within(route,route/x['path']).is_file()]
                payload['image_cache_expired']=bool(read_json(route/'route.json',{}).get('cache_expired_at'))
                return self.respond({'frame': payload})
            asset = re.fullmatch(r'assets/(\d+)', action)
            if asset:
                row = conn.execute('SELECT * FROM assets WHERE id=?', (int(asset[1]),)).fetchone()
                if row is None:
                    raise FileNotFoundError(asset[1])
                if query.get('view') == ['bev-v1']:
                    from .simulator import is_bev, bev_png, sensor_spec
                    if not is_bev(row['sensor_id'],sensor_spec(route_metadata(route),row['sensor_id'])):
                        raise ValueError('此资源不是俯视相机')
                    return self.image_bytes(bev_png(route, row, conn))
                return self.file(within(route, route / row['path'], True))
        finally:
            conn.close()
        raise FileNotFoundError(action)

    def do_POST(self):
        try:
            self.secure_request(mutation=True)
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 4096:
                raise ValueError('请求体长度越界')
            value = json.loads(self.rfile.read(length))
            path = urlparse(self.path).path
            if path=='/api/policy':
                policy=normalize_retention(value)
                with self.server.config_lock:
                    source=Path(self.server.config['_source']);saved=read_json(source)
                    saved['retention']=policy;atomic_json(source,saved);self.server.config['retention']=policy
                    pending=HOME/'state/retention_unit_pending.json'
                    if pending.is_file() and read_json(pending,{}).get('config_source')==str(source):pending.unlink()
                return self.respond(policy)
            match = re.fullmatch(r'/api/runs/([^/]+)/pin', path)
            if match:
                run_id = clean_id(match[1]); run = within(self.server.root, self.server.root / run_id, True)
                if not isinstance(value.get('pinned'), bool):
                    raise ValueError('pinned必须为bool')
                with metadata_lock(run):
                    meta = read_json(run / 'run.json'); meta['pinned'] = value['pinned']; atomic_json(run / 'run.json', meta)
                return self.respond({'pinned': meta['pinned']})
            archive=re.fullmatch(r'/api/runs/([^/]+)/archive',path)
            if archive:
                run=self.server.root/clean_id(archive[1]);within(self.server.root,run,True)
                info=run_info(run)
                if info['process_alive']:return self.respond({'error':'整次任务仍在运行，请结束后保存离线包'},409)
                if info.get('expected_routes') and not info.get('task_complete'):
                    return self.respond({'error':'整次任务尚未完成，不能把部分路线封存为完整任务'},409)
                key='archive:'+str(run)
                with self.server.export_lock:
                    if key not in self.server.export_jobs:
                        self.server.export_jobs.add(key);atomic_json(run/'exports/archive.json',{'status':'queued','at':now()})
                        def archive_work():
                            try:
                                from .video import export_task_archive
                                export_task_archive(run)
                            finally:
                                with self.server.export_lock:self.server.export_jobs.discard(key)
                        self.server.exports.submit(archive_work)
                return self.respond({'status':'queued'},202)
            match = re.fullmatch(r'/api/runs/([^/]+)/routes/([^/]+)/export', path)
            if match:
                route = self.server.route_path(match[1], match[2]); info = route_summary(route)
                from .video import normalize_video_layout
                layout=normalize_video_layout(value.get('layout',self.server.config.get('video',{})))
                if info.get('status') in ['running', 'starting'] and run_info(route.parent.parent)['process_alive']:
                    return self.respond({'error': '请在路线结束后导出；录制中的数据继续实时查看'}, 409)
                key = str(route)
                with self.server.export_lock:
                    if key not in self.server.export_jobs:
                        self.server.export_jobs.add(key)
                        atomic_json(route / 'video/export.json', {'status': 'queued', 'layout':layout,'at': now()})
                        def work():
                            try:
                                from .video import export_video
                                export_video(route,layout)
                            finally:
                                with self.server.export_lock: self.server.export_jobs.discard(key)
                        self.server.exports.submit(work)
                return self.respond({'status': 'queued'}, 202)
            raise FileNotFoundError(path)
        except (ValueError, PermissionError) as exc:
            self.respond({'error': str(exc)}, 403)
        except FileNotFoundError:
            self.respond({'error': '记录不存在'}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def file(self, path, download=False,download_name=None):
        size = path.stat().st_size; start, end = 0, size - 1
        range_header = self.headers.get('Range', '')
        partial = re.fullmatch(r'bytes=(\d+)-(\d*)', range_header)
        if partial:
            start = int(partial[1]); end = min(size - 1, int(partial[2])) if partial[2] else size - 1
            if start > end:
                self.send_response(416); self.send_header('Content-Length', '0'); self.end_headers(); return
        self.send_response(206 if partial else 200)
        self.send_header('Content-Type', mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
        self.send_header('Content-Length', str(end-start+1)); self.send_header('Accept-Ranges', 'bytes'); self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'private, max-age=3600' if path.suffix in ['.jpg', '.mp4'] else 'no-store')
        if partial: self.send_header('Content-Range', 'bytes %d-%d/%d' % (start,end,size))
        if download: self.send_header('Content-Disposition', 'attachment; filename="'+(download_name or path.name)+'"')
        self.end_headers()
        with path.open('rb') as f:
            f.seek(start); remaining=end-start+1
            while remaining:
                chunk=f.read(min(262144, remaining))
                if not chunk: break
                self.wfile.write(chunk); remaining-=len(chunk)
