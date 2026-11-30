'use strict';
const $=id=>document.getElementById(id);
const state={run:null,runInfo:null,route:null,routes:[],frames:[],map:{roads:[],reference_route:[]},frame:null,index:0,live:false,playing:false,sensor:null,generation:0,follow:true,zoom:1,pan:[0,0],lastPlayback:0,exportTimer:null,totalActions:0,requestedAction:1,policy:{keep_latest_tasks:10,ttl_hours:12}};
let pollBusy=false,lastVlRefresh=0;
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const base=()=>`/api/runs/${encodeURIComponent(state.run)}/routes/${encodeURIComponent(state.route)}`;
function notice(text){$('notice').hidden=!text;$('notice').textContent=text||'';}
async function api(path,options){if(window.E2E_OFFLINE)return offlineApi(path,options);const response=await fetch(path,options);const value=await response.json();if(!response.ok)throw new Error(value.error||response.statusText);return value;}
const post=(path,value)=>api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(value)});
const bytes=n=>n>=1024**3?(n/1024**3).toFixed(2)+' GB':n>=1024**2?(n/1024**2).toFixed(1)+' MB':Math.round(n/1024)+' KB';
const value=(x,d=1)=>typeof x==='number'&&Number.isFinite(x)?x.toFixed(d):'—';
const localDate=s=>s?new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Singapore',dateStyle:'short',timeStyle:'medium'}).format(new Date(s)):'—';
function setLive(on){state.live=on;$('liveBtn').classList.toggle('active',on);if(on){state.playing=false;$('playBtn').textContent='▶';} }
function actionOf(frame){return frame.action_index??frame.seq+1;}
function renderPolicy(policy){state.policy=policy;$('retentionText').textContent=window.E2E_OFFLINE?'本机离线回放；不执行服务器缓存清理。':`保留最近 ${policy.keep_latest_tasks} 次任务 · 其余${policy.ttl_hours===null?'不过期':policy.ttl_hours+'h后清理'} · 手动保留除外`;$('policyBtn').textContent='缓存设置 · 按测评任务保留';}
async function loadRuns(){
 const data=await api('/api/runs');state.allRuns=data.runs;const terms=($('taskSearch').value||'').toLowerCase().split(/\s+/).filter(Boolean),kind=$('taskKind').value;data.runs=data.runs.filter(r=>(!kind||r.kind===kind)&&terms.every(t=>JSON.stringify([r.run_id,r.label,r.model,r.dataset,r.expected_routes,r.kind]).toLowerCase().includes(t)));const select=$('runSelect'),previous=select.value;
 const options=data.runs.map(r=>`<option value="${esc(r.run_id)}">${esc(r.display_name||r.run_id)} · ${r.kind==='test'?'测试':r.kind==='evaluation'?'测评':'历史'}</option>`).join('');
 if(select.innerHTML!==options)select.innerHTML=options||'<option value="">暂无记录 · 请从统一sh启动测评</option>';
 if(state.run&&data.runs.some(r=>r.run_id===state.run))select.value=state.run;
 else if(data.runs.length){const requested=new URLSearchParams(location.search).get('run');select.value=data.runs.some(r=>r.run_id===requested)?requested:data.runs[0].run_id;await chooseRun(select.value);}
 renderPolicy(data.retention);
 $('connection').innerHTML=window.E2E_OFFLINE?'离线任务回放':'<i></i>服务已连接';
}
async function chooseRun(id){
 state.generation++;state.run=id;state.route=null;state.routes=[];state.frames=[];state.frame=null;state.index=0;state.totalActions=0;state.usage=null;state.usageRun=null;state.map={roads:[],reference_route:[]};setLive(false);state.sensor=null;
 resetObservation();
 lastVlRefresh=0;$('vlEvents').textContent='当前任务语言事件待加载';
 if(!window.E2E_OFFLINE)history.replaceState(null,'','?run='+encodeURIComponent(id));notice('');await loadRoutes();
}

function resetObservation(){
 // 切换任务立即清空上一场画面和数值；新任务尚无帧时不能沿用旧观测。
 state.playing=false;$('playBtn').textContent='▶';
 for(const id of ['heroImage','bevImage']){$(id).hidden=true;$(id).removeAttribute('src');}
 $('cameraEmpty').hidden=false;$('bevEmpty').hidden=false;$('cameraStrip').innerHTML='';
 $('cameraStrip').dataset.signature='';
 for(const id of ['speed','latency','simtime','frameNo','actionOrdinal','actionThrottle','actionBrake','actionSteer','actionFlags','modelAction','sensorFrame','bevFrame','benchmarkCurrent'])$(id).textContent='—';
 $('recordCount').textContent='0';$('dropCount').textContent='0 drop';
 $('cameraMeta').textContent='等待本任务真实观测';$('bevMeta').textContent='等待本任务真实观测';
 $('seqLabel').textContent='动作 — / —';$('timelineEnd').textContent='共0次动作';$('timeLabel').textContent='0.00 / 0.00 s';
 $('timeline').value=1;$('timeline').max=1;$('timeline').disabled=true;
 $('playbackMode').textContent='等待本任务动作';$('navigationLabel').textContent='导航命令待采集';
 $('benchmarkSignal').textContent='CARLA GT 信号灯状态待采集';
 $('sensorName').textContent='CAMERA';$('townLabel').textContent='地图待加载';$('alignment').textContent='等待传感器';
 $('provenance').textContent='等待本任务真实观测';$('vlInput').textContent='本任务尚无语言输入';$('vlAnswer').textContent='本任务尚无语言输出';$('vlNodes').textContent='—';$('vlState').textContent='尚无本任务数据';
 $('eventList').innerHTML='';$('rawJson').textContent='';
 $('officialResult').textContent='尚无本路线官方结果';$('eventCount').textContent='0';
 for(const id of ['throttleVal','brakeVal','steerVal'])$(id).textContent='—';
 $('throttleBar').value=0;$('brakeBar').value=0;$('steerDot').style.left='50%';$('actionGap').hidden=true;
 window.UsagePanel?.render(null,null,state.run);drawAll();
}
async function loadRoutes(){
 if(!state.run)return;const run=state.run,generation=state.generation;const data=await api(`/api/runs/${encodeURIComponent(run)}/routes`);if(run!==state.run||generation!==state.generation)return;
 state.runInfo=data.run;state.routes=data.routes;renderBenchmark(data);$('benchmark').textContent=data.run?.profile?.benchmark||'BENCHMARK';$('storageValue').textContent=bytes(data.run?.storage_bytes||0);
 $('saveTaskBtn').disabled=Boolean(data.run?.process_alive)||Boolean(data.run?.expected_routes&&!data.run?.task_complete)||Boolean(window.E2E_OFFLINE);$('pinBtn').disabled=Boolean(window.E2E_OFFLINE);$('policyBtn').disabled=Boolean(window.E2E_OFFLINE);
 if(Date.now()-lastVlRefresh>5000){lastVlRefresh=Date.now();const vl=await api(`/api/runs/${encodeURIComponent(run)}/vl-events`);if(run!==state.run||generation!==state.generation)return;$('vlEvents').innerHTML=vl.events.length?vl.events.map(e=>`<div class="event"><strong>Source frame ${esc(e.data.source_frame)} · ${esc(e.data.request_id)} · ${value(e.data.latency_ms,0)} ms</strong><p>${esc(e.data.question)}</p><p>${esc(e.data.answer)}</p><small>${esc(e.data.frame_alignment)}</small></div>`).join(''):'当前没有独立语言事件。';}
 if(Date.now()-(state.lastUsageRefresh||0)>2000||state.usageRun!==run){state.lastUsageRefresh=Date.now();const usage=await api('/api/runs/'+encodeURIComponent(run)+'/resources'+(!state.live&&state.frame?.recorded_at?'?at='+encodeURIComponent(state.frame.recorded_at):''));if(run===state.run&&generation===state.generation){state.usage=usage;state.usageRun=run;window.UsagePanel?.render(usage,state.live?null:state.frame?.recorded_at,run,state.routes.find(r=>r.route_id===state.route)?.worker_id);}}
 // 资源查询也可能跨越任务切换；A→B→A时仍须拒绝旧generation的响应。
 if(run!==state.run||generation!==state.generation)return;
 $('pinBtn').textContent=data.run?.pinned?'★ 已保留本次任务':'☆ 保留本次任务';
 $('runStatus').textContent=({finished:'测评命令结束',interrupted:'诊断中断',running:'测评运行中',starting:'初始化',error:'测评命令异常'})[data.run?.observed_state]||data.run?.observed_state||'记录状态未知';renderRoutes();
 if(!state.route&&data.routes.length){const active=data.routes.find(r=>r.status==='running')||data.routes[data.routes.length-1];await chooseRoute(active.route_id);}
 else if(state.route){const route=data.routes.find(r=>r.route_id===state.route);if(route){updateRouteInfo(route);if(state.live&&(!data.run?.process_alive||!['starting','running'].includes(route.status))){const next=data.routes.find(r=>r.status==='running');if(next&&next.route_id!==state.route&&data.run?.process_alive)await chooseRoute(next.route_id);else{setLive(false);if(state.frames.length){await display(0);startPlayback();}}}}}
 if(!data.routes.length){$('routeTitle').textContent=data.run?.label||'等待路线启动';$('routeSubtitle').textContent='当前任务尚无路线观测；进程状态与官方结果以本任务记录为准。';}
 await refreshPendingMap();
}

async function refreshPendingMap(){
 // 路线在world/agent初始化前就登记；首次没有map.json时，后续必须自动补载。
 if(!state.route||!state.map.missing||Date.now()-(state.lastMapRefresh||0)<2000)return;
 state.lastMapRefresh=Date.now();
 const generation=state.generation,route=state.route,run=state.run;
 const map=await api(base()+'/map');
 if(generation!==state.generation||route!==state.route||run!==state.run)return;
 state.map=map;drawMap();
}
function renderRoutes(){
 const filter=$('routeFilter').value.toLowerCase();$('routeCount').textContent=state.routes.length;
 $('routeList').innerHTML=state.routes.filter(r=>JSON.stringify([r.route_name,r.scenario,r.town,r.worker_id]).toLowerCase().includes(filter)).map(r=>`<button class="routeItem ${r.route_id===state.route?'selected':''}" data-route="${esc(r.route_id)}"><strong><i class="dot ${esc(r.invalidated?'error':r.status)}"></i>${esc(r.route_name||r.route_id)}</strong><small>${esc(String(r.town||'Town未知').split('/').pop())} · rep ${r.repetition??0} · ${r.n??r.frames_written??0} 帧</small><small>${esc(r.invalidated?'无效尝试 · 不计入验收':r.interrupted?'中断 · 非完整路线':r.result?.official_result?.status||r.status)}${r.dropped_frames?' · '+r.dropped_frames+' drop':''}</small><small>${esc(r.worker_id||'历史记录')}</small></button>`).join('');
 $('routeList').querySelectorAll('[data-route]').forEach(b=>b.onclick=()=>chooseRoute(b.dataset.route).catch(e=>notice(e.message)));
}
async function chooseRoute(id){
 const generation=++state.generation;state.route=id;state.frames=[];state.index=0;state.frame=null;state.sensor=null;state.totalActions=0;state.pan=[0,0];state.zoom=1;state.lastMapRefresh=0;state.map={roads:[],reference_route:[]};setLive(false);state.playing=false;renderRoutes();resetObservation();
 const [map,detail]=await Promise.all([api(base()+'/map'),api(base())]);if(generation!==state.generation)return;
 state.map=map;updateRouteInfo(detail);const live=Boolean(state.runInfo?.process_alive&&['running','starting'].includes(detail.status));setLive(live);await loadFrames(generation);if(generation!==state.generation)return;if(!live&&state.frames.length){await display(0,generation);startPlayback();}drawAll();
}
function updateRouteInfo(route){
 $('routeTitle').textContent=route.route_name||route.route_id;$('routeSubtitle').textContent=`${state.runInfo?.model||'Model'} / ${(route.scenario||[]).join(', ')||'Scenario未知'} / ${state.runInfo?.profile?.simulator||'CARLA'} ${route.client_version||state.runInfo?.profile?.carla_version||''}`;
 $('townLabel').textContent=String(route.town||state.map.town||'地图未知').split('/').pop();$('recordCount').textContent=route.n??route.frames_written??0;$('dropCount').textContent=`${route.dropped_frames||0} drop${route.image_budget_exceeded?' · 图像预算已达上限':''}`;
 state.totalActions=Math.max(state.totalActions,route.total_actions||route.frames_seen||route.n||0);
 $('officialResult').textContent=route.result?JSON.stringify(route.result,null,2):'尚无官方终止结果；运行中不推测驾驶成功。';
 $('exportBtn').disabled=!route.n||Boolean(state.runInfo?.process_alive&&['running','starting'].includes(route.status));
 if(route.invalidated)notice('此尝试已作废，不计入完整测评：'+route.invalid_reason);else if(route.writer_error)notice('采集写入错误：'+route.writer_error);else if(route.cache_expired_at)notice('本次图像/视频缓存已按策略过期；遥测、身份及评分仍保留，无法重建未保留的图像。');else if(route.dropped_frames)notice(`有界采集队列丢弃了 ${route.dropped_frames} 帧；回放保留seq间隙，不补造图像。`);else if(route.bev_quality_warning)notice(route.bev_quality_warning);else notice('');
 renderEvents(route);
}
async function loadFrames(generation=state.generation){
 if(!state.route)return;let after=state.frames.length?state.frames[state.frames.length-1].seq:-1;
 // 分页拉取，长路线不会让每次刷新重传全部记录。
 for(let page=0;page<4;page++){
  const data=await api(base()+`/frames?after=${after}&limit=1000`);if(generation!==state.generation)return;
  state.frames.push(...data.frames);if(data.frames.length<1000)break;after=data.next;
 }
 const max=Math.max(0,state.frames.length-1);state.totalActions=Math.max(state.totalActions,state.frames.length?actionOf(state.frames.at(-1)):0);$('timeline').max=Math.max(1,state.totalActions);$('timeline').disabled=!state.frames.length;
 if(state.live&&state.frames.length)await display(max,generation);
 else if(state.frame)renderFrame();
 $('timelineEnd').textContent=`共 ${state.totalActions} 次动作`;
}
async function display(index,generation=state.generation,requestedAction=null){
 if(!state.frames.length)return;index=Math.max(0,Math.min(state.frames.length-1,index));state.index=index;const seq=state.frames[index].seq;
 const data=await api(base()+`/frame?seq=${seq}`);if(generation!==state.generation||state.frames[state.index]?.seq!==seq)return;
 state.frame=data.frame;if(!state.frame)return;state.requestedAction=requestedAction??actionOf(state.frame);$('timeline').value=state.requestedAction;await renderCameras(generation);if(generation!==state.generation||state.frames[state.index]?.seq!==seq)return;renderFrame();drawAll();
}
function showAction(number){number=Math.max(1,Math.min(state.totalActions,number));let i=state.frames.findLastIndex(f=>actionOf(f)<=number);return display(Math.max(0,i),state.generation,number);}
function startPlayback(){setLive(false);state.playing=state.frames.length>1;state.lastPlayback=0;$('playBtn').textContent=state.playing?'Ⅱ':'▶';$('playbackMode').textContent=state.playing?'历史回放中':'单次动作';}
function renderFrame(){const f=state.frame,c=f.control||{};const completion=(f.criteria||[]).find(c=>c.name==='RouteCompletionTest');$('benchmarkCurrent').textContent=completion?value(completion.actual_value,1)+'%':'—';$('benchmarkSignal').textContent=!f.ego_traffic_light?'CARLA GT 灯态未采集':f.ego_traffic_light.at_light?'受控信号灯（GT）：'+f.ego_traffic_light.state:'未进入信号灯控制区 · 周边灯态见地图（GT）';window.UsagePanel?.render(state.usage,state.live?null:f.recorded_at,state.run,state.routes.find(r=>r.route_id===state.route)?.worker_id);const command=f.navigation?.next_command??f.navigation?.command;const commandName=({1:'← 左转',2:'右转 →',3:'↑ 直行',4:'沿车道',5:'向左变道',6:'向右变道'})[command]||command||'未采集';$('navigationLabel').textContent='导航：'+commandName;$('navigationLabel').title=JSON.stringify(f.navigation||{});$('speed').textContent=value((f.speed_mps??0)*3.6,1);$('latency').textContent=value(f.inference_ms,0);$('simtime').textContent=value(f.sim_time-(state.frames[0]?.sim_time??0),2);$('frameNo').textContent=f.carla_frame??'—';$('alignment').textContent=f.sensor_alignment===true?'传感器同帧':f.sensor_alignment===false?'传感器帧号有差异':'未提供同步信息';
 for(const k of ['throttle','brake','steer']){$(k+'Val').textContent=(k==='steer'&&c[k]>=0?'+':'')+value(c[k],3);if(k!=='steer')$(k+'Bar').value=c[k]||0;}$('steerDot').style.left=((c.steer||0)+1)*50+'%';
 const ordinal=actionOf(f);$('seqLabel').textContent=`第 ${ordinal} / ${state.totalActions} 次动作`;$('actionOrdinal').textContent=`${ordinal} / ${state.totalActions}`;$('timeLabel').textContent=`${value(f.sim_time-state.frames[0].sim_time,2)} / ${value(state.frames.at(-1).sim_time-state.frames[0].sim_time,2)} s`;
 for(const key of ['Throttle','Brake','Steer'])$('action'+key).textContent=value(c[key.toLowerCase()],3);
 $('actionFlags').textContent=`${c.gear??'—'} / ${c.reverse===undefined?'—':c.reverse?'倒车':'前进'} / ${c.hand_brake===undefined?'—':c.hand_brake?'手刹开':'手刹关'}`;
 const discrete=f.prediction?.discrete_action;$('modelAction').textContent=discrete?`argmax ${discrete.class_id} / ${discrete.classes} 类`:'未采集原始动作头';$('modelAction').title=discrete?.source||'上方油门/刹车/转向为实际agent控制输出';
 const gap=ordinal!==state.requestedAction;$('actionGap').hidden=!gap;$('actionGap').textContent=gap?`第${state.requestedAction}次动作记录缺失；当前明确显示第${ordinal}次已记录动作。`:'';
 $('playbackMode').textContent=state.live?'实时动作跟随':state.playing?'历史回放中':state.index>=state.frames.length-1?'回放结束 · 拖动或点击播放重看':'已暂停 / 可拖动动作条';
 $('provenance').textContent=`${state.runInfo?.profile?.benchmark||'Benchmark'} · ${state.runInfo?.model||'Model'} · frame ${f.carla_frame} · ${f.applied_phase||'已记录'} · gap ${f.dropped_before||0}`;
 const vl=f.vl||{},lang=f.prediction?.language;$('vlInput').textContent=vl.instruction||vl.question||'当前帧未发布语言任务。';$('vlAnswer').textContent=vl.answer||(lang?JSON.stringify(lang):'当前帧未采集语言输出。');$('vlNodes').textContent=vl.reasoning_nodes||vl.action?JSON.stringify(vl.reasoning_nodes||vl.action,null,2):'—';$('vlState').textContent=Object.keys(vl).length||lang?'已采集公开任务字段':'当前模型未发布';
}
const isBev=x=>/(^bev$|bird.?eye|top.?down)/i.test(x.sensor_id);
function assetUrl(asset){if(window.E2E_OFFLINE)return 'routes/'+state.route+'/'+asset.path;return base()+'/assets/'+asset.id;}
async function renderCameras(generation){const all=state.frame?.display_images||[],images=all.filter(x=>!isBev(x)),bev=all.find(isBev),displayedSeq=state.frame?.seq;
 if(bev){const view=new Image();view.src=assetUrl(bev)+(window.E2E_OFFLINE?'':'?view=bev-v1');try{await view.decode();}catch{}if(generation===state.generation&&displayedSeq===state.frame?.seq&&view.naturalWidth){$('bevImage').src=view.src;$('bevImage').hidden=false;$('bevEmpty').hidden=true;$('bevFrame').textContent=`${bev.sensor_id} · sensor frame ${bev.sensor_frame} · ${bev.width}×${bev.height} 源图 · 本车红框 GT`;$('bevMeta').textContent=bev.seq===state.frame.seq?'本动作观测':`观测来自动作 ${bev.seq+1}`;}}
 else{$('bevImage').hidden=true;$('bevEmpty').hidden=false;$('bevFrame').textContent='无已记录BEV相机';}
 if(!images.length){$('heroImage').hidden=true;$('cameraEmpty').hidden=false;$('cameraMeta').textContent='当前动作之前没有已记录相机帧';return;}
 if(!images.some(x=>x.sensor_id===state.sensor))state.sensor=images.find(x=>/front|rgb$/i.test(x.sensor_id))?.sensor_id||images[0].sensor_id;
 const asset=images.find(x=>x.sensor_id===state.sensor);
 const signature=images.map(x=>x.id+':'+x.sensor_id).join('|')+'|'+state.sensor+'|'+state.generation;
 if($('cameraStrip').dataset.signature!==signature){$('cameraStrip').dataset.signature=signature;$('cameraStrip').innerHTML=images.map(x=>`<button class="cameraTile ${x.sensor_id===state.sensor?'selected':''}" data-sensor="${esc(x.sensor_id)}"><img src="${assetUrl(x)}" alt="${esc(x.sensor_id)}"><span>${esc(x.sensor_id)}</span></button>`).join('');$('cameraStrip').querySelectorAll('[data-sensor]').forEach(b=>b.onclick=()=>{state.sensor=b.dataset.sensor;renderCameras(state.generation);});}
 const url=window.E2E_OFFLINE?'routes/'+state.route+'/'+asset.path:assetUrl(asset);const image=new Image();image.src=url;try{await image.decode();}catch{return;}if(generation!==state.generation||asset.sensor_id!==state.sensor||displayedSeq!==state.frame?.seq)return;
 $('heroImage').src=url;$('heroImage').hidden=false;$('cameraEmpty').hidden=true;$('sensorName').textContent=asset.sensor_id;$('sensorFrame').textContent=`sensor frame ${asset.sensor_frame}`;
 const held=asset.seq!==state.frame.seq;$('cameraMeta').textContent=held?`复用已采集观测 seq ${asset.seq} · 当前 seq ${state.frame.seq}`:`观测与记录对应 · ${asset.width} × ${asset.height}`;
}
function context(id){const canvas=$(id),rect=canvas.getBoundingClientRect(),ratio=devicePixelRatio||1;if(!rect.width||!rect.height)return null;const w=Math.floor(rect.width),h=Math.floor(rect.height);if(canvas.width!==w*ratio||canvas.height!==h*ratio){canvas.width=w*ratio;canvas.height=h*ratio;}const c=canvas.getContext('2d');c.setTransform(ratio,0,0,ratio,0,0);c.clearRect(0,0,w,h);return {c,w,h};}
function path(c,points,xy,color,width,dashed=false){if(points.length<2)return;c.beginPath();c.setLineDash(dashed?[5,6]:[]);points.forEach((p,i)=>{const [x,y]=xy(p);i?c.lineTo(x,y):c.moveTo(x,y);});c.strokeStyle=color;c.lineWidth=width;c.lineCap='round';c.lineJoin='round';c.stroke();c.setLineDash([]);}
function drawMap(){const view=context('mapCanvas');if(!view)return;const {c,w,h}=view;c.fillStyle='#fcfdfe';c.fillRect(0,0,w,h);const ref=(state.map.reference_route||[]).map(x=>x.xyz),trajectory=state.frames.slice(0,state.index+1).filter(f=>f.pose).map(f=>f.pose.xyz),ego=state.frame?.pose;let center=[0,0],span=80/state.zoom;
 if(state.follow&&ego)center=ego.xyz;
 else{const pts=ref.length?ref:trajectory;if(pts.length){const xs=pts.map(p=>p[0]),ys=pts.map(p=>p[1]);center=[(Math.min(...xs)+Math.max(...xs))/2,(Math.min(...ys)+Math.max(...ys))/2];span=Math.max(40,Math.max(...xs)-Math.min(...xs),Math.max(...ys)-Math.min(...ys))*1.35/state.zoom;}}
 center=[center[0]+state.pan[0],center[1]+state.pan[1]];const scale=Math.min(w,h)/span,xy=p=>[w/2+(p[0]-center[0])*scale,h/2+(p[1]-center[1])*scale];
 c.strokeStyle='#edf2f6';c.lineWidth=1;for(let i=-200;i<=200;i+=10){const [x]=xy([Math.floor(center[0]/10)*10+i,center[1]]),[,y]=xy([center[0],Math.floor(center[1]/10)*10+i]);c.beginPath();c.moveTo(x,0);c.lineTo(x,h);c.moveTo(0,y);c.lineTo(w,y);c.stroke();}
 for(const road of state.map.roads||[])path(c,road.points,xy,'#e3eaf0',Math.max(2,road.width*scale));
 path(c,ref,xy,'#91a9c3',3,true);path(c,trajectory,xy,'#008f85',3);
 for(const actor of state.frame?.actors||[]){
  const [x,y]=xy(actor.xyz);c.save();c.translate(x,y);
  if(actor.type?.startsWith('walker')){c.fillStyle='#d47b2a';c.beginPath();c.arc(0,0,4.5,0,7);c.fill();c.strokeStyle='white';c.lineWidth=1.5;c.stroke();}
  else if(actor.extent){c.rotate((actor.yaw||0)*Math.PI/180);c.fillStyle='#91a5b7';c.fillRect(-actor.extent[0]*scale,-actor.extent[1]*scale,2*actor.extent[0]*scale,2*actor.extent[1]*scale);}
  else{c.fillStyle='#91a5b7';c.fillRect(-3,-3,6,6);}
  c.restore();
 }
 for(const light of state.frame?.traffic_lights||[]){
  const [x,y]=xy(light.xyz),name=String(light.state).split('.').at(-1),color=({Red:'#e52d44',Yellow:'#efbd23',Green:'#00a976'})[name]||'#7c8e9d';
  c.fillStyle='#223b4a';c.fillRect(x-6,y-9,12,18);c.fillStyle=color;c.beginPath();c.arc(x,y,4.5,0,7);c.fill();
  c.fillStyle='#243f53';c.font='bold 11px sans-serif';c.textAlign='left';c.fillText(({Red:'R',Yellow:'Y',Green:'G'})[name]||'?',x+9,y+4);
 }
 if(ego){
  // 小红框是本车当前位置标记；以真实pose跟随，框内三角保留朝向信息。
  const [x,y]=xy(ego.xyz);c.save();c.translate(x,y);c.rotate(ego.yaw*Math.PI/180);
  c.shadowColor='#cf183640';c.shadowBlur=8;c.fillStyle='#ffffffea';c.fillRect(-13,-8,26,16);
  c.strokeStyle='white';c.lineWidth=5;c.strokeRect(-13,-8,26,16);
  c.strokeStyle='#e32139';c.lineWidth=2.5;c.strokeRect(-13,-8,26,16);c.shadowBlur=0;
  c.beginPath();c.moveTo(8,0);c.lineTo(-6,-4);c.lineTo(-3,0);c.lineTo(-6,4);c.closePath();c.fillStyle='#e32139';c.fill();c.restore();
 }
 if(ref.length){for(const [p,label,color] of [[ref[0],'S','#7b94ac'],[ref.at(-1),'G','#008f85']]){const [x,y]=xy(p);c.fillStyle=color;c.beginPath();c.arc(x,y,7,0,7);c.fill();c.fillStyle='white';c.font='9px sans-serif';c.textAlign='center';c.fillText(label,x,y+3);}}
 if(!ref.length&&!ego){c.fillStyle='#9aabb7';c.textAlign='center';c.font='12px sans-serif';c.fillText('等待真实地图与位姿',w/2,h/2);}
 $('mapScale').textContent=`${value(50/scale,0)} m`;
}
function drawPred(){const view=context('predictionCanvas');if(!view)return;const {c,w,h}=view,pred=state.frame?.prediction,paths=pred?.paths||[];c.fillStyle='#fff';c.fillRect(0,0,w,h);$('predictionSource').textContent=pred?.source||'未采集';$('predictionNote').textContent=pred?.selection||'原始模型局部坐标，axis0/axis1为米；未核验world转换，不与参考路线混画。';
 if(!paths.length){c.fillStyle='#9caebb';c.textAlign='center';c.font='14px sans-serif';c.fillText('当前模型没有发布可用轨迹',w/2,h/2);return;}
 const pts=paths.flatMap(x=>x.points).concat([[0,0]]),xs=pts.map(p=>p[0]),ys=pts.map(p=>p[1]);const xmin=Math.min(...xs)-2,xmax=Math.max(...xs)+2,ymin=Math.min(...ys)-2,ymax=Math.max(...ys)+2,scale=Math.min((w-60)/(xmax-xmin),(h-35)/(ymax-ymin));const xy=p=>[w/2+(p[0]-(xmin+xmax)/2)*scale,h/2-(p[1]-(ymin+ymax)/2)*scale];
 c.strokeStyle='#e8eef3';c.beginPath();const [zx,zy]=xy([0,0]);c.moveTo(25,zy);c.lineTo(w-15,zy);c.moveTo(zx,10);c.lineTo(zx,h-15);c.stroke();
 paths.forEach((p,i)=>path(c,p.points,xy,['#e78749','#168b91','#6089c7','#a784b8','#b3a55e','#d27c94'][i%6],2));c.beginPath();c.arc(zx,zy,3,0,7);c.fillStyle='#243f53';c.fill();c.font='12px sans-serif';c.fillStyle='#8ba0af';c.textAlign='left';c.fillText('axis1 ↑',8,15);c.fillText('axis0 →',w-60,h-6);
}
function drawControls(){const view=context('controlChart');if(!view)return;const {c,w,h}=view;const rows=state.frames.slice(Math.max(0,state.index-200),state.index+1);c.strokeStyle='#edf1f5';for(const y of [15,h/2,h-15]){c.beginPath();c.moveTo(17,y);c.lineTo(w-17,y);c.stroke();}if(rows.length<2)return;for(const [key,color] of [['throttle','#008f85'],['brake','#d45e6c'],['steer','#e78749']]){const pts=rows.map((f,i)=>[i,key==='steer'?((f.control?.[key]||0)+1)/2:(f.control?.[key]||0)]);path(c,pts,p=>[17+p[0]*(w-34)/(rows.length-1),h-15-p[1]*(h-30)],color,1.7);}}
function drawAll(){drawMap();drawPred();drawControls();}
function renderEvents(route){const events=[];if(route.started_at)events.push({title:'路线观测开始',detail:route.started_at,seq:0});if(route.writer_error)events.push({title:'采集错误',detail:route.writer_error});if(route.dropped_frames)events.push({title:'采集队列有丢帧',detail:`${route.dropped_frames} 个step没有落盘，seq保留间隙`});const criteria=state.frames.at(-1)?.criteria||[];for(const criterion of criteria){for(const event of criterion.events||[])events.push({title:criterion.name+' · '+criterion.status,detail:event.message});}const result=route.result?.official_result;if(result){events.push({title:'官方路线状态',detail:result.status||'已写入统计'});for(const [type,items] of Object.entries(result.infractions||{}))for(const item of items)events.push({title:type,detail:String(item)});}
 const brakes=state.frames.filter((f,i)=>i&&f.control?.brake>.5&&(state.frames[i-1].control?.brake||0)<=.5).slice(-5);for(const f of brakes)events.push({title:'控制事件 · 制动 > 0.5',detail:`frame ${f.carla_frame} · 仅控制信号，不是碰撞判定`,seq:f.seq});
 $('eventCount').textContent=events.length;$('eventList').innerHTML=events.map(e=>`<div class="event">${Number.isInteger(e.seq)?`<button data-seq="${e.seq}">定位</button>`:''}<strong>${esc(e.title)}</strong><small>${esc(e.detail)}</small></div>`).join('')||'<p class="muted">当前没有终止或控制事件</p>';$('eventList').querySelectorAll('[data-seq]').forEach(b=>b.onclick=()=>{setLive(false);const i=state.frames.findIndex(f=>f.seq>=Number(b.dataset.seq));display(Math.max(0,i));});
}
async function poll(){if(pollBusy)return;pollBusy=true;try{if(!state.run)await loadRuns();else{await loadRoutes();await loadFrames();}}catch(e){$('connection').textContent='连接暂不可用';notice(e.message);}finally{pollBusy=false;}}
$('runSelect').onchange=e=>chooseRun(e.target.value).catch(e=>notice(e.message));$('routeFilter').oninput=renderRoutes;$('refreshBtn').onclick=()=>loadRuns().then(loadRoutes).catch(e=>notice(e.message));
$('liveBtn').onclick=()=>{if(!state.runInfo?.process_alive){notice('该任务已结束；正在从首个动作播放历史回放。');display(0).then(startPlayback);return;}setLive(true);if(state.frames.length)display(state.frames.length-1);};$('timeline').oninput=e=>{setLive(false);state.playing=false;$('playBtn').textContent='▶';showAction(Number(e.target.value));};
function step(delta){setLive(false);state.playing=false;$('playBtn').textContent='▶';showAction(state.requestedAction+delta);}$('prevBtn').onclick=()=>step(-1);$('nextBtn').onclick=()=>step(1);
$('playBtn').onclick=async()=>{if(state.playing){state.playing=false;$('playBtn').textContent='▶';$('playbackMode').textContent='已暂停 / 可拖动动作条';return;}if(state.index>=state.frames.length-1)await display(0);startPlayback();};
async function animate(time){if(state.playing&&state.frames.length){if(!state.lastPlayback)state.lastPlayback=time;const current=state.frames[state.index],next=state.frames[state.index+1];if(next&&time-state.lastPlayback>=(next.sim_time-current.sim_time)*1000/Number($('playSpeed').value)){state.lastPlayback=time;await display(state.index+1);}else if(!next){document.getElementById('playbackMode').textContent='回放结束 · 拖动或点击播放重看';state.playing=false;$('playBtn').textContent='▶';}}requestAnimationFrame(animate);}requestAnimationFrame(animate);
$('followBtn').onclick=()=>{state.follow=true;state.pan=[0,0];$('followBtn').classList.add('active');drawMap();};$('fitBtn').onclick=()=>{state.follow=false;state.pan=[0,0];state.zoom=1;$('followBtn').classList.remove('active');drawMap();};$('zoomIn').onclick=()=>{state.zoom=Math.min(8,state.zoom*1.35);drawMap();};$('zoomOut').onclick=()=>{state.zoom=Math.max(.15,state.zoom/1.35);drawMap();};
let drag=null;$('mapCanvas').onpointerdown=e=>{drag=[e.clientX,e.clientY,...state.pan];$('mapCanvas').setPointerCapture(e.pointerId);};$('mapCanvas').onpointermove=e=>{if(!drag)return;state.pan=[drag[2]-(e.clientX-drag[0])*.2/state.zoom,drag[3]-(e.clientY-drag[1])*.2/state.zoom];drawMap();};$('mapCanvas').onpointerup=()=>drag=null;
$('pinBtn').onclick=async()=>{if(!state.runInfo)return;try{await post(`/api/runs/${state.run}/pin`,{pinned:!state.runInfo.pinned});await loadRoutes();}catch(e){notice(e.message);}};
$('rawBtn').onclick=()=>{$('rawJson').textContent=JSON.stringify(state.frame,null,2);$('rawDialog').showModal();};$('closeRaw').onclick=()=>$('rawDialog').close();
document.addEventListener('keydown',e=>{if(['INPUT','SELECT','TEXTAREA'].includes(document.activeElement.tagName)||document.querySelector('dialog[open]'))return;if(e.code==='Space'){e.preventDefault();$('playBtn').click();}else if(e.key==='ArrowLeft'){e.preventDefault();step(-1);}else if(e.key==='ArrowRight'){e.preventDefault();step(1);}});
// 保存、导出及离线回放属于同一界面模块；文件生成状态与本机保存状态分开显示。
let saveResource=null;
function videoOptionsBusy(busy){$('videoOptions').disabled=busy||Boolean(window.E2E_OFFLINE);}
function offlineRoute(id){const root=window.E2E_OFFLINE;if(root.routes[id])return Promise.resolve(root.routes[id]);return new Promise((resolve,reject)=>{const script=document.createElement('script');script.src='routes/'+encodeURIComponent(id)+'/data.js';script.onload=()=>resolve(root.routes[id]);script.onerror=()=>reject(new Error('离线路线数据缺失，请完整解压ZIP后再打开index.html'));document.head.appendChild(script);});}
async function offlineApi(path,options){
 if(options?.method==='POST')throw new Error('离线包只读；缓存设置与重新导出请在服务器页面操作');
 const root=window.E2E_OFFLINE,url=new URL(path,'http://offline.local'),p=url.pathname;
 if(p==='/api/health')return {service:'E2E-AD-show offline',poll_ms:10000};
 if(p==='/api/runs')return {runs:[{...root.run,process_alive:false}],retention:root.policy};
 if(p==='/api/policy')return root.policy;
 if(p==='/api/video-layout')return {main_sensor:'CAM_FRONT',bev_sensor:'bev',include_other_cameras:false,include_world_map:false,include_model_prediction:false,include_controls:true};
 if(p.endsWith('/resources'))return root.resources||{workers:[]};
 if(p.endsWith('/vl-events'))return {events:root.vl_events||[]};
 if(p.endsWith('/routes'))return {run:{...root.run,process_alive:false},routes:root.routes_meta};
 const match=p.match(/\/routes\/([^/]+)(?:\/(.*))?$/);if(!match)throw new Error('离线接口不存在');
 const data=await offlineRoute(decodeURIComponent(match[1])),action=match[2];
 if(!action)return data.summary;if(action==='map')return data.map;if(action==='export')return data.summary.export||{status:'not_requested'};
 if(action==='frames'){const after=Number(url.searchParams.get('after')??-1),limit=Number(url.searchParams.get('limit')??1000);const frames=data.frames.filter(f=>f.seq>after).slice(0,limit);return {frames,next:frames.at(-1)?.seq??after};}
 if(action==='frame'){const seq=url.searchParams.get('seq'),frame=seq==='latest'?data.frames.at(-1):data.frames.findLast(f=>f.seq<=Number(seq));if(!frame)return {frame:null};const bySensor={};for(const asset of data.assets)if(asset.seq<=frame.seq)bySensor[asset.sensor_id]=asset;return {frame:{...frame,display_images:Object.values(bySensor)}};}
 throw new Error('离线接口不支持此操作');
}
function exportLocalUrl(path){if(!window.E2E_OFFLINE)return path;return 'routes/'+state.route+'/replay.mp4';}
function readySave(url,name,type){saveResource={url,name,type};$('downloadVideo').href=url;$('downloadVideo').download=name;$('downloadVideo').textContent='↓ 下载到 Windows：'+name;$('downloadVideo').hidden=false;$('saveAsBtn').hidden=!('showSaveFilePicker' in window);$('saveReceipt').textContent='文件已在服务器生成；点击下载或选择保存位置后，才会写入本机。';}
$('downloadVideo').onclick=()=>{$('saveReceipt').textContent='已请求浏览器下载。请在浏览器下载列表确认文件已完成；不要使用Ctrl+S保存网页。';};
$('saveAsBtn').onclick=async()=>{if(!saveResource)return;try{const handle=await window.showSaveFilePicker({suggestedName:saveResource.name});const response=await fetch(saveResource.url);if(!response.ok)throw new Error('下载失败');const writable=await handle.createWritable();if(response.body)await response.body.pipeTo(writable);else{await writable.write(await response.blob());await writable.close();}$('saveReceipt').textContent='已写入本机所选文件：'+handle.name;}catch(e){if(e.name!=='AbortError')$('saveReceipt').textContent='保存失败：'+e.message;}};
$('closeExport').onclick=()=>{$('exportDialog').close();clearInterval(state.exportTimer);$('exportVideo').pause();};
async function saveRecording(taskArchive=false){
 if(!state.route||!state.run)return;state.playing=false;$('playBtn').textContent='▶';const run=state.run,route=state.route,path=taskArchive?`/api/runs/${encodeURIComponent(run)}/archive`:base()+'/export';
 clearInterval(state.exportTimer);saveResource=null;$('exportTitle').textContent=taskArchive?'保存整次测评任务 · 离线回放ZIP':'保存当前路线 · MP4视频';$('exportVideo').hidden=true;$('downloadVideo').hidden=true;$('saveAsBtn').hidden=true;$('saveReceipt').textContent='';$('videoOptions').hidden=taskArchive;videoOptionsBusy(true);$('generateVideoBtn').disabled=false;$('exportStatus').textContent='正在检查文件…';$('exportDialog').showModal();
 $('exportDescription').textContent=taskArchive?'包含本任务所有路线、动作、相机/BEV及遥测。下载完整ZIP，解压后双击index.html即可回放，无需服务器。':'视频按已记录的仿真时间播放，包含并列视角、导航和控制；点击下载才保存到本机。';
 const update=async()=>{const x=await api(path);$('exportStatus').textContent=x.status==='ready'?`文件已就绪 · ${taskArchive?(x.routes_written+'条路线'):value(x.duration_seconds,1)+'s'} · ${bytes(x.bytes)}`:x.status==='error'?'生成失败：'+x.error:`${x.status==='queued'?'排队中':'生成中'} · ${taskArchive?(x.routes_written||0)+'条路线':(x.frames||0)+' / '+(x.total_frames||'—')+'帧'}`;
  if(x.status==='ready'){clearInterval(state.exportTimer);videoOptionsBusy(false);document.getElementById('generateVideoBtn').disabled=Boolean(window.E2E_OFFLINE);if(taskArchive)readySave(path+'/download?v='+encodeURIComponent(x.ended_at),run+'_replay.zip','application/zip');else{const video=exportLocalUrl(`/api/runs/${run}/routes/${route}/video`);$('exportVideo').src=video+(window.E2E_OFFLINE?'':'?v='+encodeURIComponent(x.ended_at));$('exportVideo').hidden=false;$('exportVideo').muted=true;$('exportVideo').play().catch(()=>{});readySave(window.E2E_OFFLINE?video:video+'?download=1&v='+encodeURIComponent(x.ended_at),run+'_'+route+'.mp4','video/mp4');}return true;}
  if(x.status==='error'){clearInterval(state.exportTimer);videoOptionsBusy(false);return true;}return false;};
 try{
  const defaults=taskArchive?null:await api('/api/video-layout'),existing=await api(path);
  if(!taskArchive){const chosen=existing.layout||defaults;for(const [id,key] of [['videoOthers','include_other_cameras'],['videoMap','include_world_map'],['videoPrediction','include_model_prediction'],['videoControls','include_controls']]){$(id).checked=chosen[key];$(id).disabled=Boolean(window.E2E_OFFLINE);}videoOptionsBusy(false);}
  const generate=async()=>{clearInterval(state.exportTimer);videoOptionsBusy(true);$('generateVideoBtn').disabled=true;$('downloadVideo').hidden=true;$('saveAsBtn').hidden=true;saveResource=null;
   const layout=taskArchive?null:{...defaults,include_other_cameras:$('videoOthers').checked,include_world_map:$('videoMap').checked,include_model_prediction:$('videoPrediction').checked,include_controls:$('videoControls').checked};
   try{const old=await api(path);const same=taskArchive||JSON.stringify(old.layout)===JSON.stringify(layout);if(old.status!=='ready'||!same){if(window.E2E_OFFLINE)throw new Error('离线包不能重新编码；可下载已附带视频，或在服务器选择布局重新生成。');await post(path,taskArchive?{}:{layout});}if(!await update())state.exportTimer=setInterval(()=>update().catch(e=>{videoOptionsBusy(false);$('exportStatus').textContent=e.message;clearInterval(state.exportTimer);$('generateVideoBtn').disabled=false;}),1000);else $('generateVideoBtn').disabled=false;}catch(e){videoOptionsBusy(false);$('exportStatus').textContent=e.message;$('generateVideoBtn').disabled=false;}
  };
  $('generateVideoBtn').onclick=generate;
  if(taskArchive)await generate();else if(existing.status==='ready'){await update();$('generateVideoBtn').disabled=Boolean(window.E2E_OFFLINE);}else if(['queued','running'].includes(existing.status)){videoOptionsBusy(true);$('generateVideoBtn').disabled=true;await update();state.exportTimer=setInterval(()=>update().catch(e=>{videoOptionsBusy(false);$('exportStatus').textContent=e.message;clearInterval(state.exportTimer);}),1000);}else{$('exportStatus').textContent='默认保存主相机＋BEV并列；选择其他内容后点击生成。';$('generateVideoBtn').disabled=Boolean(window.E2E_OFFLINE);}
 }catch(e){$('exportStatus').textContent=e.message;}
}
$('exportBtn').onclick=()=>saveRecording(false);$('saveTaskBtn').onclick=()=>saveRecording(true);
for(const id of ['videoOthers','videoMap','videoPrediction','videoControls'])$(id).onchange=()=>{saveResource=null;$('downloadVideo').hidden=true;$('saveAsBtn').hidden=true;$('exportVideo').hidden=true;$('exportStatus').textContent='并列布局已更改；点击“按所选布局生成 MP4”后再下载。';};
$('policyBtn').onclick=async()=>{try{const policy=await api('/api/policy');$('keepTasks').value=policy.keep_latest_tasks;$('ttlHours').value=policy.ttl_hours??12;$('neverExpire').checked=policy.ttl_hours===null;$('policyReceipt').textContent='';$('policyDialog').showModal();}catch(e){notice(e.message);}};
$('closePolicy').onclick=()=>$('policyDialog').close();$('neverExpire').onchange=()=>{$('ttlHours').disabled=$('neverExpire').checked;};
$('savePolicy').onclick=async()=>{try{const policy=await post('/api/policy',{keep_latest_tasks:Number($('keepTasks').value),ttl_hours:$('neverExpire').checked?null:Number($('ttlHours').value)});renderPolicy(policy);$('policyReceipt').textContent='已保存，立即生效';}catch(e){$('policyReceipt').textContent=e.message;}};
new ResizeObserver(drawAll).observe(document.querySelector('main'));
loadRuns().catch(e=>notice(e.message));if(!window.E2E_OFFLINE)api('/api/health').then(h=>setInterval(poll,Math.max(250,Math.min(10000,h.poll_ms||1000)))) .catch(()=>setInterval(poll,1000));

$('taskSearch').oninput=()=>loadRuns().catch(e=>notice(e.message));$('taskKind').onchange=()=>loadRuns().catch(e=>notice(e.message));

// 指标只来自官方 StatisticsManager，均值分母是已有官方结果的路线数量。
function renderBenchmark(data){
 const unique=new Map();for(const r of [...data.routes].sort((a,b)=>String(a.ended_at||a.started_at).localeCompare(String(b.ended_at||b.started_at))))if(r.status==='ended'&&!r.interrupted&&!r.invalidated&&r.result?.official_result)unique.set(String(r.route_name??r.route_index??r.route_id)+'|'+(r.repetition??0),r.result.official_result);
 const records=[...unique.values()].filter(r=>typeof r.status==='string'),scored=records.filter(r=>r.scores&&Number.isFinite(r.scores.score_composed));
 const expected=data.run?.expected_routes||data.routes.length,done=records.length;
 // 官方将到达终点分为Perfect与Completed；后者仍可能有违规，两者都属于路线完成。
 const completed=records.filter(r=>r.status==='Completed'||r.status==='Perfect').length;
 $('benchmarkDone').textContent=done+' / '+(expected||'—');$('benchmarkProgress').max=expected||1;$('benchmarkProgress').value=done;
 $('benchmarkKind').textContent=data.run?.kind==='test'?'调试测试':data.run?.kind==='evaluation'?'正式测评':'历史记录';
 $('benchmarkScope').textContent=(data.run?.dataset||'数据名称未登记')+' · '+data.routes.length+' 次路线启动（含重试） · 活跃 '+(data.run?.active_workers||0)+' / 历史 '+(data.run?.worker_count||0)+' workers';
 for(const [id,key,d] of [['benchmarkDs','score_composed',2],['benchmarkRc','score_route',1],['benchmarkIs','score_penalty',3]])$(id).textContent=scored.length?value(scored.reduce((s,r)=>s+r.scores[key],0)/scored.length,d):'—';
 $('benchmarkReceipt').textContent='官方终态 '+done+' / '+expected+'；车辆完成路线 '+completed+' 条；其余官方终态 '+(done-completed)+' 条。指标为已有 '+scored.length+' 条评分的均值，非完整 benchmark 成绩。';
}
