'use strict';
const $=id=>document.getElementById(id);
const state={run:null,runInfo:null,route:null,routes:[],frames:[],map:{roads:[],reference_route:[]},frame:null,index:0,live:false,playing:false,sensor:null,generation:0,follow:true,zoom:1,pan:[0,0],lastPlayback:0,exportTimer:null,totalActions:0,requestedAction:1,policy:{keep_latest_tasks:10,ttl_hours:12}};
let pollBusy=false,lastVlRefresh=0;
function publicFrameDetail(frame,selection){
 // 扩展只收到独立公开快照，保留来源时钟与历史附件标记，不暴露核心可变state。
 const route=selection.routes.find(r=>r.route_id===selection.route);
 const detail={run_id:selection.run,route_id:selection.route,
  route_status:route?.status,worker_id:route?.worker_id,
  seq:frame.seq,carla_frame:frame.carla_frame,live:selection.live,
  vl_is_reused:frame.vl_is_reused,vl_recorded_carla_frame:frame.vl_recorded_carla_frame,
  vl_attached:frame.vl_attached,vl_attachment_provenance:frame.vl_attachment_provenance,
  vl:frame.vl||{}};
 return JSON.parse(JSON.stringify(detail));
}
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const base=()=>`/api/runs/${encodeURIComponent(state.run)}/routes/${encodeURIComponent(state.route)}`;
function notice(text,kind='info'){$('notice').hidden=!text;$('notice').textContent=text||'';$('notice').dataset.kind=kind;}
function connectionReady(){
 $('connection').innerHTML=window.E2E_OFFLINE?'离线任务回放':'<i></i>服务已连接';
 if($('notice').dataset.kind==='connection')notice('');
}
async function api(path,options){
 if(window.E2E_OFFLINE)return offlineApi(path,options);
 const get=!options?.method||options.method==='GET';api.pending??=new Map();
 if(get&&api.pending.has(path))return api.pending.get(path);
 if(api.pending.size>=32)throw new Error('请求队列繁忙，请稍后重试');
 const operation=(async()=>{
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),15000);
  try{
   const response=await fetch(path,{...options,signal:controller.signal});
   let result;
   try{result=await response.json();}catch{throw new Error('服务响应不完整（HTTP '+response.status+'），稍后自动重试。');}
   if(!response.ok)throw new Error(result.error||response.statusText);
   return result;
  }catch(error){
   if(controller.signal.aborted)throw new Error('请求超时，正在重试；请保持本机转发窗口运行。');
   if(error.name==='TypeError')throw new Error('无法连接页面服务，正在重试；请检查本机转发窗口是否仍在运行。');
   throw error;
  }finally{clearTimeout(timer);}
 })();
 if(get)api.pending.set(path,operation);
 try{return await operation;}finally{if(get&&api.pending.get(path)===operation)api.pending.delete(path);}
}

const post=(path,value)=>api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(value)});
const bytes=n=>n>=1024**3?(n/1024**3).toFixed(2)+' GiB':n>=1024**2?(n/1024**2).toFixed(1)+' MiB':Math.round(n/1024)+' KiB';
const value=(x,d=1)=>typeof x==='number'&&Number.isFinite(x)?x.toFixed(d):'—';
const localDate=s=>s?new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Singapore',dateStyle:'short',timeStyle:'medium'}).format(new Date(s)):'—';
// 传输层提供资源地址，视图层只读取协议数据。
const assetUrl=(asset,annotated=false)=>window.E2E_OFFLINE?'routes/'+state.route+'/'+(!annotated&&asset.raw_path?asset.raw_path:asset.path):base()+'/assets/'+asset.id+(annotated?'?view=bev-v1':'');
const scene=window.SceneViews.create({state,$,assetUrl,value});
const {drawAll,drawMap,renderCameras}=scene;

function setLive(on){state.live=on;$('liveBtn').classList.toggle('active',on);if(on){state.playing=false;$('playBtn').textContent='▶';} }
function actionOf(frame){return frame.action_index??frame.seq+1;}
function routePresentation(route){
 // 侧栏只呈现路线身份和终态；GPU/worker等来源信息保留在检查器和悬停说明中。
 const official=route.result?.official_result?.status||'',name=route.route_name||route.route_id||'未命名路线';
 const label=name.replace(/^RouteScenario_/,'路线 ')+(route.repetition>0?' · R'+route.repetition:'');
 let status='等待',kind='pending';
 if(route.invalidated){status='已作废';kind='invalid';}
 else if(route.interrupted){status='已中断';kind='interrupted';}
 else if(['running','starting'].includes(route.status)){status=route.status==='starting'?'初始化':'运行中';kind='running';}
 else if(official==='Perfect'){status='Perfect';kind='perfect';}
 else if(official==='Completed'){status='Completed';kind='completed';}
 else if(official.startsWith('Failed')){status='Failed';kind='failed';}
 else if(route.status==='ended'){status='已结束';kind='completed';}
 const town=String(route.town||'').split('/').pop(),scenarios=Array.isArray(route.scenario)?route.scenario.join(', '):String(route.scenario||'');
 return {label,status,kind,town,steps:route.n??route.frames_written??0,title:[name,scenarios,official||route.status,route.worker_id].filter(Boolean).join(' · ')};
}
function taskOptionLabel(run){
 const date=new Date(run.created_at||''),kind=run.kind==='test'?'测试':run.kind==='evaluation'?'测评':'历史';
 let stamp='时间未登记';
 if(Number.isFinite(date.getTime())){
  const parts=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Singapore',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(date);
  const part=type=>parts.find(p=>p.type===type)?.value||'';
  stamp=part('month')+'/'+part('day')+' '+part('hour')+':'+part('minute');
 }
 return [run.model||'未登记模型',kind,stamp,run.expected_routes==null?'数量未登记':run.expected_routes+'条',run.dataset||'数据未登记'].join(' · ');
}
function renderPolicy(policy){state.policy=policy;$('retentionText').textContent=window.E2E_OFFLINE?'本机离线回放；不执行服务器缓存清理。':`保留最近 ${policy.keep_latest_tasks} 次任务 · 其余${policy.ttl_hours===null?'不过期':policy.ttl_hours+'h后清理'} · 容量${policy.max_cache_gb==null?'不限':policy.max_cache_gb+' GiB'} · 清理${(policy.data_types||['images','video','archive']).map(t=>({images:'图像',video:'MP4',archive:'ZIP'})[t]).join('/')||'关闭'} · 手动保留除外`;$('policyBtn').textContent='缓存设置 · 按测评任务保留';}
async function loadRuns(){
 const data=await api('/api/runs');state.allRuns=data.runs;const terms=($('taskSearch').value||'').toLowerCase().split(/\s+/).filter(Boolean),kind=$('taskKind').value;data.runs=data.runs.filter(r=>(!kind||r.kind===kind)&&terms.every(t=>JSON.stringify([r.run_id,r.label,r.model,r.dataset,r.expected_routes,r.kind]).toLowerCase().includes(t)));const select=$('runSelect'),previous=select.value;
 const options=data.runs.map(r=>`<option value="${esc(r.run_id)}" title="${esc(r.display_name||r.run_id)}">${esc(taskOptionLabel(r))}</option>`).join('');
 if(select.innerHTML!==options)select.innerHTML=options||'<option value="">暂无记录 · 请从统一sh启动测评</option>';
 if(state.run&&data.runs.some(r=>r.run_id===state.run))select.value=state.run;
 else if(data.runs.length){const requested=new URLSearchParams(location.search).get('run');select.value=data.runs.some(r=>r.run_id===requested)?requested:data.runs[0].run_id;await chooseRun(select.value);}
 renderPolicy(data.retention);
 select.title=state.run||'';
 connectionReady();
}
async function chooseRun(id){
 state.generation++;state.run=id;state.runInfo=null;state.route=null;state.routes=[];state.frames=[];state.trajectory=null;state.routeRange=null;state.frame=null;state.index=0;state.totalActions=0;state.usage=null;state.usageRun=null;state.map={roads:[],reference_route:[]};setLive(false);state.sensor=null;
 resetObservation();
 renderRoutes();
 for(const field of ['benchmarkDone','benchmarkDs','benchmarkRc','benchmarkIs'])$(field).textContent='—';
 $('benchmarkProgress').value=0;$('benchmarkScope').textContent='正在加载测评';$('benchmarkReceipt').textContent='正在加载官方评分';
 $('runStatus').textContent='加载中';$('runStatus').dataset.state='starting';
 lastVlRefresh=0;$('vlEvents').textContent='当前任务语言事件待加载';
 if(!window.E2E_OFFLINE)history.replaceState(null,'','?run='+encodeURIComponent(id));notice('');await loadRoutes();
}

function resetObservation(){
 if(typeof window.dispatchEvent==='function'&&typeof window.CustomEvent==='function')window.dispatchEvent(new window.CustomEvent('e2e-show-frame',{detail:{run_id:state.run,route_id:state.route,vl:null,loading:true}}));
 if(!state.runInfo){$('benchmarkKind').textContent='—';$('storageValue').textContent='—';$('benchmark').textContent='Benchmark';}
 state.sensorSpecs={};state.bevStatus=null;state.cameraRetry=false;
 for(const id of ['exportBtn','saveTaskBtn','rawBtn','playBtn','prevBtn','nextBtn','liveBtn'])$(id).disabled=true;
 for(const id of ['routeTitle','routeSubtitle','sensorName','navigationLabel','cameraMeta','bevFrame','usageSummary','predictionSource','predictionNote','modelAction','alignment','provenance'])$(id).title='';
 // 切换任务立即清空上一场画面和数值；新任务尚无帧时不能沿用旧观测。
 state.playing=false;$('playBtn').textContent='▶';
 const pending=state.routes.find(route=>route.route_id===state.route);
 $('routeTitle').textContent=pending?routePresentation(pending).label:'正在加载测评';
 $('routeSubtitle').textContent='正在加载观测与路线信息';
 $('taskIdentity').textContent=state.run||'—';$('routeWorker').textContent=pending?.worker_id||'—';$('runSelect').title=state.run||'';
 for(const id of ['heroImage','bevImage']){$(id).hidden=true;$(id).removeAttribute('src');}
 $('cameraEmpty').hidden=false;$('bevEmpty').hidden=false;$('sensorSelect').innerHTML='';$('sensorSelect').disabled=true;$('sensorSlider').disabled=true;$('sensorSlider').max=1;$('sensorSlider').value=1;$('sensorPosition').textContent='—';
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
 state.runInfo=data.run;state.routes=data.routes;renderBenchmark(data);$('benchmark').textContent=data.run?.profile?.benchmark||'BENCHMARK';$('storageValue').textContent=data.run?.storage_bytes==null?'统计中':bytes(data.run.storage_bytes);
 $('saveTaskBtn').disabled=Boolean(data.run?.process_alive)||Boolean(data.run?.expected_routes&&!data.run?.task_complete)||Boolean(window.E2E_OFFLINE);$('pinBtn').disabled=Boolean(window.E2E_OFFLINE);$('policyBtn').disabled=Boolean(window.E2E_OFFLINE);
 $('pinBtn').textContent=data.run?.pinned?'已保留本次任务':'保留本次任务';
 $('runStatus').textContent=({finished:'已结束',interrupted:'已中断',running:'运行中',starting:'初始化',error:'异常'})[data.run?.observed_state]||data.run?.observed_state||'记录状态未知';
 $('runStatus').dataset.state=data.run?.observed_state||'';$('taskIdentity').textContent=run;renderRoutes();
 if(!state.route&&data.routes.length){
  // 优先正在执行的路线；已结束任务先展示有真实动作的记录，避免默认打开零帧失败尝试。
  const active=(data.run?.process_alive&&data.routes.find(r=>['starting','running'].includes(r.status)))
   ||data.routes.find(r=>!r.invalidated&&!r.writer_error&&Number(r.frames_written??r.n)>0)
   ||data.routes[data.routes.length-1];
  await chooseRoute(active.route_id);
 }
 else if(state.route){const route=data.routes.find(r=>r.route_id===state.route);if(route){updateRouteInfo(route);if(state.live&&(!data.run?.process_alive||!['starting','running'].includes(route.status))){const next=data.routes.find(r=>r.status==='running');if(next&&next.route_id!==state.route&&data.run?.process_alive)await chooseRoute(next.route_id);else{setLive(false);if(state.frames.length){await showAction(1);startPlayback();}}}}}
 if(!data.routes.length){$('routeTitle').textContent=data.run?.label||'等待路线启动';$('routeSubtitle').textContent='当前任务尚无路线观测；进程状态与官方结果以本任务记录为准。';}
 refreshAuxiliary(run,state.generation);
 await refreshPendingMap();
}

async function refreshAuxiliary(run,generation){
 const key=run+'|'+generation;if(state.auxRequest===key)return;state.auxRequest=key;
 const current=()=>run===state.run&&generation===state.generation;
 try{
  const jobs=[];
  if(Date.now()-lastVlRefresh>5000){lastVlRefresh=Date.now();jobs.push((async()=>{
   const vl=await api(`/api/runs/${encodeURIComponent(run)}/vl-events`);if(!current())return;
   $('vlEvents').innerHTML=vl.events.length?vl.events.map(e=>`<div class="event"><strong>Source frame ${esc(e.data.source_frame)} · ${esc(e.data.request_id)} · ${value(e.data.latency_ms,0)} ms</strong><p>${esc(e.data.question)}</p><p>${esc(e.data.answer)}</p><small>${esc(e.data.frame_alignment)}</small></div>`).join(''):'当前没有独立语言事件。';
  })());}
  if(Date.now()-(state.lastUsageRefresh||0)>2000||state.usageRun!==run){state.lastUsageRefresh=Date.now();jobs.push((async()=>{
   const worker=$('usageWorker').value||state.routes.find(r=>r.route_id===state.route)?.worker_id||'';
   const usage=await api('/api/runs/'+encodeURIComponent(run)+'/resources?worker='+encodeURIComponent(worker)+'&limit='+($('resourcesDisclosure').open?180:1)+(!state.live&&state.frame?.recorded_at?'&at='+encodeURIComponent(state.frame.recorded_at):''));
   if(current()){state.usage=usage;state.usageRun=run;window.UsagePanel?.render(usage,state.live?null:state.frame?.recorded_at,run,worker);}
  })());}
  await Promise.all(jobs);
 }catch(e){if(current())$('usageState').textContent='辅助信息暂不可用，稍后自动重试：'+e.message;}
 finally{if(state.auxRequest===key)state.auxRequest=null;}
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
 $('routeList').innerHTML=state.routes.filter(r=>JSON.stringify([r.route_name,r.scenario,r.town,r.worker_id]).toLowerCase().includes(filter)).map(r=>{
  const view=routePresentation(r);
  return `<button class="routeItem ${r.route_id===state.route?'selected':''}" data-route="${esc(r.route_id)}" title="${esc(view.title)}" aria-current="${r.route_id===state.route?'true':'false'}"><span class="routeTop"><i class="dot ${view.kind}" aria-hidden="true"></i><span class="routeName">${esc(view.label)}</span><span class="routeSteps">${Number(view.steps).toLocaleString('en-US')}步</span></span><span class="routeBottom"><span class="routeState">${esc(view.status)}${r.dropped_frames?' · 有缺帧':''}</span><span>${esc(view.town)}</span></span></button>`;
 }).join('');
 $('routeList').querySelectorAll('[data-route]').forEach(b=>b.onclick=()=>chooseRoute(b.dataset.route).catch(e=>notice(e.message)));
}
async function chooseRoute(id){
 state.routeReady=false;
 const generation=++state.generation;state.route=id;state.frames=[];state.trajectory=null;state.routeRange=null;state.index=0;state.frame=null;state.sensor=null;state.totalActions=0;state.pan=[0,0];state.zoom=1;state.lastMapRefresh=0;state.map={roads:[],reference_route:[]};setLive(false);state.playing=false;renderRoutes();resetObservation();
 const [map,detail]=await Promise.all([api(base()+'/map'),api(base())]);if(generation!==state.generation)return;
 state.map=map;updateRouteInfo(detail);const live=Boolean(state.runInfo?.process_alive&&['running','starting'].includes(detail.status));setLive(live);await loadFrames(generation,detail);if(generation!==state.generation)return;if(!live&&state.frames.length){if(!state.frame)await display(0,generation);startPlayback();}drawAll();state.routeReady=true;
}
function updateRouteInfo(route){
 state.sensorSpecs=Object.fromEntries((route.visualization_sensors||route.sensors||[]).map(spec=>[spec.id,spec]));
 state.bevStatus=route.simulator_bev||null;
 $('routeTitle').textContent=routePresentation(route).label;$('routeTitle').title=route.route_name||route.route_id;
 $('routeSubtitle').textContent=`${state.runInfo?.model||'Model'} · ${state.runInfo?.dataset||'数据未登记'} · ${(route.scenario||[]).join(', ')||'场景未登记'} · ${state.runInfo?.profile?.simulator||'CARLA'} ${route.client_version||state.runInfo?.profile?.carla_version||''}`;
 $('routeSubtitle').title=$('routeSubtitle').textContent;$('routeWorker').textContent=route.worker_id||'历史记录';
 $('townLabel').textContent=String(route.town||state.map.town||'地图未知').split('/').pop();$('recordCount').textContent=route.n??route.frames_written??0;$('dropCount').textContent=`${route.dropped_frames||0} drop${route.image_budget_exceeded?' · 图像预算已达上限':''}`;
 state.totalActions=Math.max(state.totalActions,route.total_actions||route.frames_seen||route.n||0);
 $('officialResult').textContent=route.result?JSON.stringify(route.result,null,2):'尚无官方终止结果；运行中不推测驾驶成功。';
 $('exportBtn').disabled=!route.n||Boolean(state.runInfo?.process_alive&&['running','starting'].includes(route.status));
 if(route.invalidated)notice('此尝试已作废，不计入完整测评：'+route.invalid_reason);else if(route.writer_error)notice('采集写入错误：'+route.writer_error);else if(route.cache_expired_at)notice('本次图像缓存已按策略过期；遥测、身份及评分仍保留，无法重建未保留的图像。');else if(route.dropped_frames)notice(`有界采集队列丢弃了 ${route.dropped_frames} 帧；回放保留seq间隙，不补造图像。`);else if(route.bev_quality_warning)notice(route.bev_quality_warning);else notice('');
 renderEvents(route);
}
async function loadFrames(generation=state.generation,providedDetail=null){
 if(!state.route)return;
 const detail=providedDetail||await api(base());if(generation!==state.generation)return;
 state.routeRange=detail;state.totalActions=detail.total_actions||0;
 if(!state.frames.length||(state.live&&detail.last-state.frames.at(-1).seq>2000))await frameWindow(state.live?Math.max(0,(detail.last||0)-1999):0,generation);
 else if(state.live){
  const fresh=await api(base()+`/frames?after=${state.frames.at(-1).seq}&limit=2000&summary=1`);if(generation!==state.generation)return;
  state.frames=state.frames.concat(fresh.frames).slice(-2000);
 }
 if(generation!==state.generation)return;
 const max=Math.max(0,state.frames.length-1);state.totalActions=Math.max(state.totalActions,state.frames.length?actionOf(state.frames.at(-1)):0);$('timeline').max=Math.max(1,state.totalActions);$('timeline').disabled=!state.frames.length;
 for(const id of ['playBtn','prevBtn','nextBtn','liveBtn'])$(id).disabled=!state.frames.length;
 if(state.live&&state.frames.length)await display(max,generation);
 else if(state.frame){if(state.cameraRetry)await renderCameras(generation);renderFrame();}
 if(!state.frame&&state.frames.length&&!state.live)await display(0,generation);
 if(generation!==state.generation)return;
 $('timelineEnd').textContent=`共 ${state.totalActions} 次动作`;
 if(!state.trajectory||(state.live&&Date.now()-(state.lastTrailRefresh||0)>5000)){const trail=await api(base()+'/trajectory');if(generation!==state.generation)return;state.trajectory=trail.points;state.lastTrailRefresh=Date.now();}
 drawMap();
}
async function frameWindow(first,generation=state.generation){
 const data=await api(base()+`/frames?after=${first-1}&limit=2000&summary=1`);
 if(generation!==state.generation)return false;
 state.frames=data.frames;return true;
}
async function display(index,generation=state.generation,requestedAction=null){
 if(!state.frames.length)return;index=Math.max(0,Math.min(state.frames.length-1,index));state.index=index;const seq=state.frames[index].seq;
 const data=await api(base()+`/frame?seq=${seq}`);if(generation!==state.generation||state.frames[state.index]?.seq!==seq)return;
 state.frame=data.frame;if(!state.frame)return;state.requestedAction=requestedAction??actionOf(state.frame);$('timeline').value=state.requestedAction;await renderCameras(generation);if(generation!==state.generation||state.frames[state.index]?.seq!==seq)return;renderFrame();drawAll();
}
let seekTarget=null,seekPromise=null;
function showAction(number){
 seekTarget={number,generation:state.generation};
 if(seekPromise)return seekPromise;
 seekPromise=(async()=>{
  while(seekTarget){
   const target=seekTarget;seekTarget=null;const generation=target.generation;
   if(generation!==state.generation)continue;
   const number=Math.max(1,Math.min(state.totalActions,target.number));
   if(number<actionOf(state.frames[0]||{})||number>actionOf(state.frames.at(-1)||{})){
    if(!await frameWindow(Math.max(0,number-501),generation))continue;
   }
   if(seekTarget)continue;
   const i=state.frames.findLastIndex(f=>actionOf(f)<=number);await display(Math.max(0,i),generation,number);
  }
 })().catch(e=>notice(e.message)).finally(()=>{seekPromise=null;});
 return seekPromise;
}
function startPlayback(){setLive(false);state.playing=state.totalActions>1;state.lastPlayback=0;$('playBtn').textContent=state.playing?'Ⅱ':'▶';$('playbackMode').textContent=state.playing?'回放中':'单次动作';}
function renderFrame(){$('rawBtn').disabled=false;const f=state.frame,c=f.control||{};const completion=(f.criteria||[]).find(c=>c.name==='RouteCompletionTest');$('benchmarkCurrent').textContent=completion?value(completion.actual_value,1)+'%':'—';$('benchmarkSignal').textContent=!f.ego_traffic_light?'CARLA GT 灯态未采集':f.ego_traffic_light.at_light?'受控信号灯（GT）：'+f.ego_traffic_light.state:'未进入信号灯控制区 · 周边灯态见地图（GT）';window.UsagePanel?.render(state.usage,state.live?null:f.recorded_at,state.run,state.routes.find(r=>r.route_id===state.route)?.worker_id);const command=f.navigation?.next_command??f.navigation?.command;const commandName=({1:'← 左转',2:'右转 →',3:'↑ 直行',4:'沿车道',5:'向左变道',6:'向右变道'})[command]||command||'未采集';$('navigationLabel').textContent='导航：'+commandName;$('navigationLabel').title=JSON.stringify(f.navigation||{});$('speed').textContent=value(typeof f.speed_mps==='number'?f.speed_mps*3.6:null,1);$('latency').textContent=value(f.inference_ms,0);$('simtime').textContent=value(f.sim_time-(state.routeRange?.t0??state.frames[0]?.sim_time??0),2);$('frameNo').textContent=f.carla_frame??'—';$('alignment').textContent=f.sensor_alignment===true?'传感器同帧':f.sensor_alignment===false?'传感器帧号有差异':'未提供同步信息';
 for(const k of ['throttle','brake','steer']){$(k+'Val').textContent=(k==='steer'&&c[k]>=0?'+':'')+value(c[k],3);if(k!=='steer')$(k+'Bar').value=c[k]||0;}$('steerDot').style.left=((c.steer||0)+1)*50+'%';
 const ordinal=actionOf(f);$('seqLabel').textContent=`第 ${ordinal} / ${state.totalActions} 次动作`;$('actionOrdinal').textContent=`${ordinal} / ${state.totalActions}`;$('timeLabel').textContent=`${value(f.sim_time-(state.routeRange?.t0??state.frames[0].sim_time),2)} / ${value((state.routeRange?.t1??state.frames.at(-1).sim_time)-(state.routeRange?.t0??state.frames[0].sim_time),2)} s`;
 for(const key of ['Throttle','Brake','Steer'])$('action'+key).textContent=value(c[key.toLowerCase()],3);
 $('actionFlags').textContent=`${c.gear??'—'} / ${c.reverse===undefined?'—':c.reverse?'倒车':'前进'} / ${c.hand_brake===undefined?'—':c.hand_brake?'手刹开':'手刹关'}`;
 const discrete=f.prediction?.discrete_action;$('modelAction').textContent=discrete?`argmax ${discrete.class_id} / ${discrete.classes} 类`:'未采集原始动作头';$('modelAction').title=discrete?.source||'上方油门/刹车/转向为实际agent控制输出';
 const gap=ordinal!==state.requestedAction;$('actionGap').hidden=!gap;$('actionGap').textContent=gap?`第${state.requestedAction}次动作记录缺失；当前明确显示第${ordinal}次已记录动作。`:'';
 $('playbackMode').textContent=state.live?'实时':state.playing?'回放中':state.index>=state.frames.length-1?'已结束':'已暂停';
 $('provenance').textContent=`${state.runInfo?.profile?.benchmark||'Benchmark'} · ${state.runInfo?.model||'Model'} · frame ${f.carla_frame} · ${f.applied_phase||'已记录'} · gap ${f.dropped_before||0}`;
 const vl=f.vl||{},lang=f.prediction?.language;
 const question=vl.instruction||vl.question||(typeof lang==='object'&&lang?.question)||'当前帧未发布语言任务。';
 const answer=vl.answer||(typeof lang==='string'?lang:lang?.answer)||(lang?JSON.stringify(lang):'当前帧未采集语言输出。');
 $('vlInput').textContent=question;$('vlAnswer').textContent=answer;$('vlNodes').textContent=vl.reasoning_nodes||vl.action?JSON.stringify(vl.reasoning_nodes||vl.action,null,2):'—';$('vlState').textContent=Object.keys(vl).length||lang?'已采集公开任务字段':'本次动作未发布';
 // 公开展示扩展只收到独立快照，不获得核心可变state或整段路线数据。
 if(typeof window.dispatchEvent==='function'&&typeof window.CustomEvent==='function')window.dispatchEvent(new window.CustomEvent('e2e-show-frame',{detail:publicFrameDetail(f,state)}));
}
function renderEvents(route){const events=[];if(route.started_at)events.push({title:'路线观测开始',detail:route.started_at,seq:0});if(route.writer_error)events.push({title:'采集错误',detail:route.writer_error});if(route.dropped_frames)events.push({title:'采集队列有丢帧',detail:`${route.dropped_frames} 个step没有落盘，seq保留间隙`});const criteria=state.frames.at(-1)?.criteria||[];for(const criterion of criteria){for(const event of criterion.events||[])events.push({title:criterion.name+' · '+criterion.status,detail:event.message});}const result=route.result?.official_result;if(result){events.push({title:'官方路线状态',detail:result.status||'已写入统计'});for(const [type,items] of Object.entries(result.infractions||{}))for(const item of items)events.push({title:type,detail:String(item)});}
 const brakes=state.frames.filter((f,i)=>i&&f.control?.brake>.5&&(state.frames[i-1].control?.brake||0)<=.5).slice(-5);for(const f of brakes)events.push({title:'控制事件 · 制动 > 0.5',detail:`frame ${f.carla_frame} · 仅控制信号，不是碰撞判定`,seq:f.seq});
 $('eventCount').textContent=events.length;$('eventList').innerHTML=events.map(e=>`<div class="event">${Number.isInteger(e.seq)?`<button data-seq="${e.seq}">定位</button>`:''}<strong>${esc(e.title)}</strong><small>${esc(e.detail)}</small></div>`).join('')||'<p class="muted">当前没有终止或控制事件</p>';$('eventList').querySelectorAll('[data-seq]').forEach(b=>b.onclick=()=>{setLive(false);showAction(Number(b.dataset.seq)+1);});
}
async function poll(){
 if(pollBusy)return;pollBusy=true;
 try{
  if(!state.run)await loadRuns();
  else{await loadRoutes();if(state.route&&!state.routeReady)await chooseRoute(state.route);await loadFrames();}
  connectionReady();
 }catch(e){$('connection').textContent='连接中断 · 正在重试';notice(e.message,'connection');}
 finally{pollBusy=false;}
}
$('runSelect').onchange=e=>chooseRun(e.target.value).catch(e=>notice(e.message));$('routeFilter').oninput=renderRoutes;$('refreshBtn').onclick=()=>loadRuns().then(loadRoutes).catch(e=>notice(e.message));
$('liveBtn').onclick=()=>{if(!state.runInfo?.process_alive){notice('该任务已结束；正在从首个动作播放历史回放。');showAction(1).then(startPlayback);return;}setLive(true);if(state.frames.length)display(state.frames.length-1);};$('timeline').oninput=e=>{setLive(false);state.playing=false;$('playBtn').textContent='▶';showAction(Number(e.target.value));};
function step(delta){setLive(false);state.playing=false;$('playBtn').textContent='▶';showAction(state.requestedAction+delta);}$('prevBtn').onclick=()=>step(-1);$('nextBtn').onclick=()=>step(1);
$('playBtn').onclick=async()=>{if(state.playing){state.playing=false;$('playBtn').textContent='▶';$('playbackMode').textContent='已暂停';return;}if(state.requestedAction>=state.totalActions)await showAction(1);startPlayback();};
function playbackFrameIndex(frames,target){
 // 按记录的仿真时间定位，慢请求后允许跳过展示帧，不丢弃任何原始动作记录。
 let low=0,high=frames.length-1;
 while(low<=high){const mid=(low+high)>>1;if(frames[mid].sim_time<=target)low=mid+1;else high=mid-1;}
 return Math.max(0,high);
}
async function animate(time){
 const generation=state.generation;
 try{
  if(state.playing&&state.frames.length){
   if(!state.lastPlayback){state.lastPlayback=time;state.playbackTime=state.frames[state.index].sim_time;}
   const rate=Number($('playSpeed').value)||1;
   state.playbackTime+=Math.max(0,time-state.lastPlayback)*rate/1000;state.lastPlayback=time;
   if(state.routeRange&&state.playbackTime>state.frames.at(-1).sim_time&&state.frames.at(-1).seq<state.routeRange.last){
    if(!await frameWindow(state.frames.at(-1).seq+1,generation))return;state.index=-1;
   }
   const next=playbackFrameIndex(state.frames,state.playbackTime);
   if(next!==state.index)await display(next,generation);
   if(generation===state.generation&&next>=state.frames.length-1&&(!state.routeRange||state.frames.at(-1).seq>=state.routeRange.last)){state.playing=false;$('playBtn').textContent='▶';$('playbackMode').textContent='已结束';}
  }
 }catch(error){
  if(generation===state.generation){state.playing=false;$('playBtn').textContent='▶';notice('回放暂时中断：'+error.message);}
 }finally{requestAnimationFrame(animate);}
}
requestAnimationFrame(animate);
$('playSpeed').onchange=()=>{state.lastPlayback=0;};
$('followBtn').onclick=()=>{state.follow=true;state.pan=[0,0];$('followBtn').classList.add('active');drawMap();};$('fitBtn').onclick=()=>{state.follow=false;state.pan=[0,0];state.zoom=1;$('followBtn').classList.remove('active');drawMap();};$('zoomIn').onclick=()=>{state.zoom=Math.min(8,state.zoom*1.35);drawMap();};$('zoomOut').onclick=()=>{state.zoom=Math.max(.15,state.zoom/1.35);drawMap();};
let drag=null;$('mapCanvas').onpointerdown=e=>{drag=[e.clientX,e.clientY,...state.pan];$('mapCanvas').setPointerCapture(e.pointerId);};$('mapCanvas').onpointermove=e=>{if(!drag)return;state.pan=[drag[2]-(e.clientX-drag[0])*.2/state.zoom,drag[3]-(e.clientY-drag[1])*.2/state.zoom];drawMap();};$('mapCanvas').onpointerup=()=>drag=null;
$('pinBtn').onclick=async()=>{if(!state.runInfo)return;try{await post(`/api/runs/${state.run}/pin`,{pinned:!state.runInfo.pinned});await loadRoutes();}catch(e){notice(e.message);}};
$('rawBtn').onclick=()=>{$('rawJson').textContent=JSON.stringify(state.frame,null,2);$('rawDialog').showModal();};$('closeRaw').onclick=()=>$('rawDialog').close();
document.addEventListener('keydown',e=>{if(['INPUT','SELECT','TEXTAREA','BUTTON','SUMMARY','A'].includes(document.activeElement.tagName)||document.activeElement.isContentEditable||document.querySelector('dialog[open]'))return;if(e.code==='Space'){e.preventDefault();$('playBtn').click();}else if(e.key==='ArrowLeft'){e.preventDefault();step(-1);}else if(e.key==='ArrowRight'){e.preventDefault();step(1);}});
// 保存、导出及离线回放属于同一界面模块；文件生成状态与本机保存状态分开显示。
let saveResource=null;
function videoOptionsBusy(busy){$('videoOptions').disabled=busy||Boolean(window.E2E_OFFLINE);}
const offlineScripts=new Map();
function offlineScript(path){
 if(offlineScripts.has(path))return offlineScripts.get(path);
 const promise=new Promise((resolve,reject)=>{const script=document.createElement('script');script.src=path;script.onload=()=>{script.remove();resolve();};script.onerror=()=>{script.remove();reject(new Error('离线数据缺失，请完整解压ZIP后再打开index.html'));};document.head.appendChild(script);});
 offlineScripts.set(path,promise);return promise.finally(()=>offlineScripts.delete(path));
}
async function offlineRoute(id){
 const root=window.E2E_OFFLINE;
 if(!root.routes[id])await offlineScript('routes/'+encodeURIComponent(id)+'/data.js');
 for(const other of Object.keys(root.routes))if(other!==id)delete root.routes[other];
 return root.routes[id];
}
async function offlineChunk(descriptor){
 const root=window.E2E_OFFLINE;root.chunks??={};
 if(!root.chunks[descriptor.path])await offlineScript(descriptor.path);
 const result=root.chunks[descriptor.path];delete root.chunks[descriptor.path];root.chunks[descriptor.path]=result;
 while(Object.keys(root.chunks).length>2)delete root.chunks[Object.keys(root.chunks)[0]];
 return result;
}
async function offlineResources(url){
 const root=window.E2E_OFFLINE,at=url.searchParams.get('at'),limit=Math.min(180,Number(url.searchParams.get('limit')||180));
 if(!root.resource_index)return root.resources||{workers:[]};
 const workers=[];root.usage_chunks??={};
 for(const worker of root.resources?.workers||[]){
  const index=root.resource_index[worker.worker_id]||[],position=index.findLastIndex(d=>!at||d.first<=at);let rows=[];
  for(const d of index.slice(Math.max(0,position-1),position+1)){
   if(!root.usage_chunks[d.path])await offlineScript(d.path);
   rows.push(...root.usage_chunks[d.path]);delete root.usage_chunks[d.path];
  }
  const budget=!url.searchParams.get('worker')||url.searchParams.get('worker')===worker.worker_id?limit:1;
  rows=rows.filter(s=>!at||s.recorded_at<=at).slice(-budget);workers.push({...worker,samples:rows,latest:rows.at(-1)});
 }
 return {...root.resources,workers};
}
async function offlineApi(path,options){
 if(options?.method==='POST')throw new Error('离线包只读；缓存设置与重新导出请在服务器页面操作');
 const root=window.E2E_OFFLINE,url=new URL(path,'http://offline.local'),p=url.pathname;
 if(p==='/api/health')return {service:'E2E-AD-show offline',poll_ms:10000};
 if(p==='/api/runs')return {runs:[{...root.run,process_alive:false}],retention:root.policy};
 if(p==='/api/policy')return root.policy;
 if(p==='/api/video-layout')return {main_sensor:'CAM_FRONT',bev_sensor:'bev',include_other_cameras:false,include_world_map:false,include_model_prediction:false,include_controls:true};
 if(p.endsWith('/resources'))return offlineResources(url);
 if(p.endsWith('/vl-events'))return {events:root.vl_events||[]};
 if(p.endsWith('/routes'))return {run:{...root.run,process_alive:false},routes:root.routes_meta};
 const match=p.match(/\/routes\/([^/]+)(?:\/(.*))?$/);if(!match)throw new Error('离线接口不存在');
 const data=await offlineRoute(decodeURIComponent(match[1])),action=match[2];
 if(!action)return data.summary;if(action==='map')return data.map;if(action==='export')return data.summary.export||{status:'not_requested'};
 if(action==='trajectory')return {points:data.trajectory||data.frames.filter(f=>f.pose).map(f=>({seq:f.seq,xyz:f.pose.xyz}))};
 if(action==='frames'){
  const after=Number(url.searchParams.get('after')??-1),limit=Math.min(2000,Number(url.searchParams.get('limit')??1000));let rows=[];
  const brief=f=>Object.fromEntries(['seq','action_index','carla_frame','sim_time','pose','control','recorded_at'].filter(k=>k in f).map(k=>[k,f[k]]));
  if(data.chunks){
   for(const d of data.chunks){if(d.last<=after)continue;const chunk=await offlineChunk(d);rows.push(...chunk.frames.filter(f=>f.seq>after).map(brief));if(rows.length>=limit)break;}
  }else rows=data.frames.filter(f=>f.seq>after).map(brief);
  const frames=rows.slice(0,limit).map(f=>Object.fromEntries(['seq','action_index','carla_frame','sim_time','pose','control','recorded_at'].filter(k=>k in f).map(k=>[k,f[k]])));
  return {frames,next:frames.at(-1)?.seq??after};
 }
 if(action==='frame'){
  const seq=url.searchParams.get('seq')==='latest'?(data.summary.last??Number.MAX_SAFE_INTEGER):Number(url.searchParams.get('seq'));let bundle=data;
  if(data.chunks){const d=data.chunks.findLast(d=>d.first<=seq)||data.chunks[0];bundle=await offlineChunk(d);}
  const frame=bundle.frames.findLast(f=>f.seq<=seq);if(!frame)return {frame:null};
  const bySensor={};for(const asset of bundle.assets)if(asset.seq<=frame.seq)bySensor[asset.sensor_id]=asset;
  return {frame:{...frame,display_images:Object.values(bySensor)}};
 }
 throw new Error('离线接口不支持此操作');
}
function exportLocalUrl(path){if(!window.E2E_OFFLINE)return path;return 'routes/'+state.route+'/replay.mp4';}
function readySave(url,name,type){saveResource={url,name,type};$('downloadVideo').href=url;$('downloadVideo').download=name;$('downloadVideo').textContent='↓ 下载到本机：'+name;$('downloadVideo').hidden=false;$('saveAsBtn').hidden=!('showSaveFilePicker' in window);$('saveReceipt').textContent='文件已在服务器生成；点击下载或选择保存位置后，才会写入本机。';}
$('downloadVideo').onclick=()=>{$('saveReceipt').textContent='已请求浏览器下载。请在浏览器下载列表确认文件已完成；不要使用Ctrl+S保存网页。';};
$('saveAsBtn').onclick=async()=>{if(!saveResource)return;try{const handle=await window.showSaveFilePicker({suggestedName:saveResource.name});const response=await fetch(saveResource.url);if(!response.ok)throw new Error('下载失败');const writable=await handle.createWritable();if(response.body)await response.body.pipeTo(writable);else{await writable.abort();throw new Error('浏览器不支持流式保存，请使用普通下载按钮');}$('saveReceipt').textContent='已写入本机所选文件：'+handle.name;}catch(e){if(e.name!=='AbortError')$('saveReceipt').textContent='保存失败：'+e.message;}};
$('closeExport').onclick=()=>{$('exportDialog').close();clearInterval(state.exportTimer);$('exportVideo').pause();$('exportVideo').removeAttribute('src');$('exportVideo').load();};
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
   const layout=taskArchive?null:{...defaults,main_sensor:state.sensor||defaults.main_sensor,include_other_cameras:$('videoOthers').checked,include_world_map:$('videoMap').checked,include_model_prediction:$('videoPrediction').checked,include_controls:$('videoControls').checked};
   try{const old=await api(path);const same=taskArchive||JSON.stringify(old.layout)===JSON.stringify(layout);if(old.status!=='ready'||!same){if(window.E2E_OFFLINE)throw new Error('离线包不能重新编码；可下载已附带视频，或在服务器选择布局重新生成。');await post(path,taskArchive?{}:{layout});}if(!await update())state.exportTimer=setInterval(()=>update().catch(e=>{videoOptionsBusy(false);$('exportStatus').textContent=e.message;clearInterval(state.exportTimer);$('generateVideoBtn').disabled=false;}),1000);else $('generateVideoBtn').disabled=false;}catch(e){videoOptionsBusy(false);$('exportStatus').textContent=e.message;$('generateVideoBtn').disabled=false;}
  };
  $('generateVideoBtn').onclick=generate;
  if(taskArchive)await generate();else if(existing.status==='ready'){await update();$('generateVideoBtn').disabled=Boolean(window.E2E_OFFLINE);}else if(['queued','running'].includes(existing.status)){videoOptionsBusy(true);$('generateVideoBtn').disabled=true;await update();state.exportTimer=setInterval(()=>update().catch(e=>{videoOptionsBusy(false);$('exportStatus').textContent=e.message;clearInterval(state.exportTimer);}),1000);}else{$('exportStatus').textContent='默认保存主相机＋BEV并列；选择其他内容后点击生成。';$('generateVideoBtn').disabled=Boolean(window.E2E_OFFLINE);}
 }catch(e){$('exportStatus').textContent=e.message;}
}
$('exportBtn').onclick=()=>saveRecording(false);$('saveTaskBtn').onclick=()=>saveRecording(true);
for(const id of ['videoOthers','videoMap','videoPrediction','videoControls'])$(id).onchange=()=>{saveResource=null;$('downloadVideo').hidden=true;$('saveAsBtn').hidden=true;$('exportVideo').hidden=true;$('exportStatus').textContent='并列布局已更改；点击“按所选布局生成 MP4”后再下载。';};
$('policyBtn').onclick=async()=>{try{const policy=await api('/api/policy');$('keepTasks').value=policy.keep_latest_tasks;$('ttlHours').value=policy.ttl_hours??12;$('neverExpire').checked=policy.ttl_hours===null;$('ttlHours').disabled=policy.ttl_hours===null;for(const type of ['images','video','archive'])$('cache'+type).checked=(policy.data_types||['images','video','archive']).includes(type);$('cacheBudget').value=policy.max_cache_gb??50;$('noCacheBudget').checked=policy.max_cache_gb===null;$('cacheBudget').disabled=policy.max_cache_gb===null;$('policyReceipt').textContent='';$('policyDialog').showModal();}catch(e){notice(e.message);}};
$('closePolicy').onclick=()=>$('policyDialog').close();$('neverExpire').onchange=()=>{$('ttlHours').disabled=$('neverExpire').checked;};
$('savePolicy').onclick=async()=>{try{const policy=await post('/api/policy',{keep_latest_tasks:Number($('keepTasks').value),ttl_hours:$('neverExpire').checked?null:Number($('ttlHours').value),data_types:['images','video','archive'].filter(type=>$('cache'+type).checked),max_cache_gb:$('noCacheBudget').checked?null:Number($('cacheBudget').value)});renderPolicy(policy);$('policyReceipt').textContent='已保存，立即生效';}catch(e){$('policyReceipt').textContent=e.message;}};
function setupInspectors(){
 // 展开后再按实际尺寸重画canvas；关闭状态不创建无意义的1px资源曲线。
 const panels=[...document.querySelectorAll('details[data-inspector]')],key='e2e-ad.inspectors.v2';
 let saved={};try{saved=JSON.parse(localStorage.getItem(key)||'{}');}catch{}
 for(const panel of panels){
  panel.open=saved[panel.dataset.inspector]===true;
  panel.addEventListener('toggle',()=>{
   try{localStorage.setItem(key,JSON.stringify(Object.fromEntries(panels.map(p=>[p.dataset.inspector,p.open]))));}catch{}
   if(panel.open)requestAnimationFrame(()=>{
    drawAll();
    if(panel.dataset.inspector==='resources')window.UsagePanel?.render(state.usage,state.live?null:state.frame?.recorded_at,state.run,state.routes.find(r=>r.route_id===state.route)?.worker_id);
   });
  });
 }
}
setupInspectors();
new ResizeObserver(drawAll).observe(document.querySelector('main'));
loadRuns().catch(e=>notice(e.message));if(!window.E2E_OFFLINE)api('/api/health').then(h=>setInterval(poll,Math.max(250,Math.min(10000,h.poll_ms||1000)))) .catch(()=>setInterval(poll,1000));

$('taskSearch').oninput=()=>loadRuns().catch(e=>notice(e.message));$('taskKind').onchange=()=>loadRuns().catch(e=>notice(e.message));

// 指标只来自官方 StatisticsManager，均值分母是已有官方结果的路线数量。
function renderBenchmark(data){
 const unique=new Map();
 for(const r of [...data.routes].sort((a,b)=>String(a.ended_at||a.started_at).localeCompare(String(b.ended_at||b.started_at)))){
  // 与后端 completed_routes 使用相同条件；先排除无效尝试，再选择同一路线的最新有效结果。
  const record=r.result;
  if(r.status!=='ended'||r.interrupted||r.invalidated||!record?.official_result)continue;
  if(!r.frames_written||r.writer_error||record.crash_message)continue;
  if(['Rejected','Crashed','Invalid','Skipped'].includes(record.entry_status))continue;
  unique.set(String(r.route_name??r.route_index??r.route_id)+'|'+(r.repetition??0),record.official_result);
 }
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

window.addEventListener('e2e-usage-worker',()=>{state.lastUsageRefresh=0;});

$('noCacheBudget').onchange=()=>{$('cacheBudget').disabled=$('noCacheBudget').checked;};
