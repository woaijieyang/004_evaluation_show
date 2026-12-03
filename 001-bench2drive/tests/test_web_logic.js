'use strict';


// 纯数据逻辑测试，不打开浏览器，不把合成数据当作正式测评。
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../web/app.js'),'utf8');

test('VL extension receives attachment provenance and an immutable route-scoped snapshot',()=>{
 const helper=source.match(/function publicFrameDetail\([\s\S]*?\n\}/)[0];
 const context={JSON};vm.createContext(context);vm.runInContext(helper+';this.build=publicFrameDetail;',context);
 const frame={seq:1,carla_frame:101,vl_attached:true,vl_attachment_provenance:{source:'native.jsonl',sha256:'abc'},vl:{answer:'actual output',clock_domain:'agent_step',source_frame:7}};
 const detail=context.build(frame,{run:'task_a',route:'route_a',routes:[{route_id:'route_a',status:'ended',worker_id:'worker_a'}],live:false});
 frame.vl.answer='later mutation';frame.vl_attachment_provenance.source='changed';
 assert.equal(detail.route_status,'ended');assert.equal(detail.vl_attached,true);
 assert.equal(detail.worker_id,'worker_a','公开快照保留真实路线所属worker，供阶段匹配');
 assert.equal(detail.vl_attachment_provenance.source,'native.jsonl');
 assert.equal(detail.vl.answer,'actual output');assert.equal(detail.vl.clock_domain,'agent_step');
 assert.equal(detail.vl.source_frame,7);assert.equal(detail.carla_frame,101);
});

test('duplicate GETs share a bounded request and release it after completion',async()=>{
 const begin=source.indexOf('async function api('),end=source.indexOf('\nconst post=',begin);
 let release,calls=0;
 const context={window:{},AbortController,setTimeout,clearTimeout,
  fetch:async()=>{calls++;await new Promise(r=>release=r);return {ok:true,json:async()=>({ok:true})};}};
 vm.createContext(context);vm.runInContext(source.slice(begin,end)+';this.request=api;',context);
 const a=context.request('/same'),b=context.request('/same');assert.equal(calls,1);
 release();await Promise.all([a,b]);assert.equal(context.request.pending.size,0);
});

test('route and first observation do not wait for auxiliary resource requests',async()=>{
 const match=source.match(/async function loadRoutes\(\)\{[\s\S]*?\n\}/),nodes={},selected=[];
 let aux=0;const state={run:'r',generation:1,routes:[],route:null};
 const context={state,Boolean,bytes:()=>'',renderBenchmark:()=>{},renderRoutes:()=>{},refreshPendingMap:async()=>{},
  $:id=>nodes[id]||(nodes[id]={dataset:{}}),window:{},
  api:async()=>({run:{profile:{}},routes:[{route_id:'route_a',status:'ended'}]}),
  chooseRoute:async id=>{selected.push(id);state.route=id;},refreshAuxiliary:()=>{aux++;return new Promise(()=>{});}};
 vm.createContext(context);vm.runInContext(match[0]+';this.load=loadRoutes;',context);
 await context.load();assert.deepEqual(selected,['route_a']);assert.equal(aux,1);
});

test('capacity pending state stays distinct from a measured empty task',async()=>{
 const match=source.match(/async function loadRoutes\(\)\{[\s\S]*?\n\}/),nodes={};
 const context={state:{run:'r',generation:1,routes:[],route:null},Boolean,bytes:n=>String(n)+' bytes',
  renderBenchmark:()=>{},renderRoutes:()=>{},refreshPendingMap:async()=>{},refreshAuxiliary:()=>{},
  $:id=>nodes[id]||(nodes[id]={dataset:{}}),window:{}};
 vm.createContext(context);vm.runInContext(match[0]+';this.load=loadRoutes;',context);
 for(const [value,label] of [[null,'统计中'],[0,'0 bytes'],[123,'123 bytes']]){
  context.api=async()=>({run:{profile:{},storage_bytes:value},routes:[]});
  await context.load();assert.equal(nodes.storageValue.textContent,label);
 }
});

test('rapid seeks coalesce to the newest target with one in-flight window',async()=>{
 const start=source.indexOf('let seekTarget=null'),end=source.indexOf('function startPlayback',start);
 let release,calls=0,shown=[];
 const state={generation:1,totalActions:20000,frames:[{seq:0,action_index:1}]};
 const context={state,Math,actionOf:f=>f.action_index||f.seq+1,notice:e=>{throw Error(e);},
  frameWindow:async(first)=>{calls++;if(calls===1)await new Promise(r=>release=r);state.frames=Array.from({length:2000},(_,i)=>({seq:first+i,action_index:first+i+1}));return true;},
  display:async(_index,_generation,number)=>shown.push(number)};
 vm.createContext(context);vm.runInContext(source.slice(start,end)+';this.seek=showAction;',context);
 const first=context.seek(5000);for(let n=5001;n<=19000;n++)context.seek(n);
 assert.equal(calls,1);release();await first;
 assert.equal(calls,2);assert.deepEqual(shown,[19000]);assert.equal(state.frames.length,2000);
});

test('offline chunks evict old payloads and preserve full-route seeking',async()=>{
 const helper=source.slice(source.indexOf('async function offlineChunk('),source.indexOf('async function offlineResources('));
 const api=source.slice(source.indexOf('async function offlineApi('),source.indexOf('function exportLocalUrl('));
 const root={routes:{r:{summary:{last:11999},chunks:[],trajectory:[]}},chunks:{}};
 for(let n=0;n<48;n++)root.routes.r.chunks.push({path:'chunk'+n,first:n*250,last:n*250+249});
 let loads=0,max=0;
 const context={window:{E2E_OFFLINE:root},URL,offlineRoute:async()=>root.routes.r,
  offlineScript:async path=>{loads++;const n=Number(path.slice(5));root.chunks[path]={frames:Array.from({length:250},(_,i)=>({seq:n*250+i,sim_time:(n*250+i)*.05,actors:[{large:'fixture'}]})),assets:[{seq:0,sensor_id:'front'}]};}};
 vm.createContext(context);vm.runInContext(helper+api+';this.get=offlineApi;',context);
 for(const seq of [0,7000,11999,250,3000,0]){
  const result=await context.get('/routes/r/frame?seq='+seq);assert.equal(result.frame.seq,seq);assert.equal(result.frame.display_images[0].sensor_id,'front');
  max=Math.max(max,Object.keys(root.chunks).length);
 }
 assert.ok(loads>=6);assert.ok(max<=2);
 const summaries=await context.get('/routes/r/frames?after=5000&limit=2000&summary=1');
 assert.equal(summaries.frames.length,2000);assert.equal(summaries.frames[0].seq,5001);assert.equal(summaries.frames.at(-1).seq,7000);
 assert.equal(summaries.frames[0].actors,undefined);assert.ok(Object.keys(root.chunks).length<=2);
});
function helper(context){
 const match=source.match(/async function refreshPendingMap\(\)\{[\s\S]*?\n\}/);
 assert.ok(match,'缺少等待地图生成后自动加载的逻辑');
 vm.createContext(context);vm.runInContext(match[0]+';this.refresh=refreshPendingMap;',context);
 return context.refresh;
}
test('starting route reloads the map when it becomes available',async()=>{
 let calls=0,draws=0;
 const state={route:'route_a',run:'task_a',generation:1,map:{missing:true}};
 const context={state,Date,base:()=>'/task_a/route_a',api:async()=>{calls++;return {roads:[1],reference_route:[2]};},drawMap:()=>draws++};
 await helper(context)();assert.equal(calls,1);assert.equal(draws,1);assert.equal(state.map.roads[0],1);
 await context.refresh();assert.equal(calls,1);
});
test('map from the previous route cannot overwrite a new route',async()=>{
 let resolve,draws=0;const state={route:'route_a',run:'task_a',generation:1,map:{missing:true}};
 const context={state,Date,base:()=>'/task_a/route_a',api:()=>new Promise(r=>resolve=r),drawMap:()=>draws++};
 const promise=helper(context)();state.route='route_b';state.generation++;
 resolve({roads:['old']});await promise;assert.equal(draws,0);assert.equal(state.map.missing,true);
});

function routesHelper(context){
 const match=source.match(/async function loadRoutes\(\)\{[\s\S]*?\n\}/);
 assert.ok(match,'缺少任务路线加载函数');
 vm.createContext(context);vm.runInContext(match[0]+';this.loadRoutes=loadRoutes;',context);
 return context.loadRoutes;
}

test('opening a finished task selects a recorded route before an empty interrupted attempt',async()=>{
 const nodes={},selected=[],routes=[{route_id:'completed',frames_written:279,status:'ended'},{route_id:'empty',frames_written:0,status:'interrupted'}];
 const state={run:'task',generation:1,route:null};
 const context={state,api:async()=>({run:{process_alive:false},routes}),$:id=>nodes[id]||(nodes[id]={dataset:{}}),
  bytes:()=>'',renderBenchmark:()=>{},renderRoutes:()=>{},chooseRoute:async id=>selected.push(id),
  refreshAuxiliary:()=>{},refreshPendingMap:async()=>{},window:{}};
 await routesHelper(context)();assert.deepEqual(selected,['completed']);
});
async function staleResourceCase(returnToSameTask){
 let resolveResource,resourceReady,selected=[],mutations=0;
 const ready=new Promise(r=>resourceReady=r),nodes={};
 const state={run:'task_a',generation:1,route:null,routes:[],lastUsageRefresh:0,usageRun:null,live:false};
 const context={state,Date,lastVlRefresh:Date.now(),
  $:id=>nodes[id]||(nodes[id]={}),bytes:()=>'',renderBenchmark:()=>{},renderRoutes:()=>mutations++,
  chooseRoute:async id=>selected.push(id),updateRouteInfo:()=>{},refreshPendingMap:async()=>{},
  window:{E2E_OFFLINE:false,UsagePanel:{render:()=>{}}},
  api:async url=>{
   if(url.endsWith('/routes'))return {run:{pinned:false,observed_state:'finished'},routes:[{route_id:'old_route',status:'ended'}]};
   if(url.includes('/resources')){resourceReady();return new Promise(r=>resolveResource=r);}
   throw new Error('unexpected API '+url);
  }};
 const match=source.match(/async function refreshAuxiliary\(run,generation\)\{[\s\S]*?\n\}/);
 vm.createContext(context);vm.runInContext(match[0]+';this.refreshAux=refreshAuxiliary;',context);
 const pending=context.refreshAux('task_a',1);await ready;
 state.run='task_b';state.generation++;state.routes=[];state.route=null;
 if(returnToSameTask){state.run='task_a';state.generation++;}
 resolveResource({workers:[]});await pending;
 assert.deepEqual(selected,[],'旧资源响应不应选择新任务中的旧路线');
 assert.equal(mutations,0,'旧资源响应不应继续刷新任务列表或标题');
 assert.equal(state.usageRun,null,'旧资源响应不应覆盖新任务的资源状态');
}
test('task switch while resources are pending cannot choose an old route',()=>staleResourceCase(false));
test('returning to the same task still rejects a previous request generation',()=>staleResourceCase(true));


test('Perfect and Completed both count as completion; invalid attempts are excluded',()=>{
 const match=source.match(/function renderBenchmark\(data\)\{[\s\S]*?\n\}/);
 assert.ok(match);const nodes={};
 const route=(name,status,score,invalidated=false)=>({route_id:name,route_name:name,status:'ended',frames_written:10,invalidated,result:{official_result:{status,scores:{score_composed:score,score_route:score,score_penalty:1}}}});
 const context={Map,Number,String,$:id=>nodes[id]||(nodes[id]={}),value:(v,d)=>v.toFixed(d)};
 vm.createContext(context);vm.runInContext(match[0]+';this.render=renderBenchmark;',context);
 context.render({run:{expected_routes:3,kind:'evaluation'},routes:[route('a','Perfect',100),route('b','Completed',50),route('c','Failed - Agent got blocked',0),route('invalid','Perfect',100,true)]});
 assert.equal(nodes.benchmarkDone.textContent,'3 / 3');
 assert.match(nodes.benchmarkReceipt.textContent,/车辆完成路线 2 条/);
 assert.equal(nodes.benchmarkDs.textContent,'50.00');
});

test('benchmark rejects truncated, empty and failed recordings before deduplicating retries',()=>{
 const match=source.match(/function renderBenchmark\(data\)\{[\s\S]*?\n\}/),nodes={};
 const route=(name,score)=>({route_name:name,status:'ended',frames_written:10,result:{entry_status:'Finished',official_result:{status:'Completed',scores:{score_composed:score,score_route:100,score_penalty:1}}}});
 const valid=route('same',80);valid.ended_at='2026-12-01';
 const truncated=route('same',0);truncated.ended_at='2026-12-02';truncated.result.crash_message='TickRuntime';
 const empty=route('empty',100);empty.frames_written=0;
 const writer=route('writer',100);writer.writer_error='disk full';
 const rejected=route('rejected',100);rejected.result.entry_status='Rejected';
 const context={Map,Number,String,$:id=>nodes[id]||(nodes[id]={}),value:(v,d)=>v.toFixed(d)};
 vm.createContext(context);vm.runInContext(match[0]+';this.render=renderBenchmark;',context);
 context.render({run:{expected_routes:5},routes:[valid,truncated,empty,writer,rejected]});
 assert.equal(nodes.benchmarkDone.textContent,'1 / 5');
 assert.equal(nodes.benchmarkDs.textContent,'80.00');
});

test('playback follows elapsed time at every requested speed despite a slow render',async()=>{
 const begin=source.indexOf('async function animate(time)'),end=source.indexOf("\n$('followBtn')",begin);
 assert.ok(begin>=0&&end>begin);
 const helper=source.match(/function playbackFrameIndex\(frames,target\)\{[\s\S]*?\n\}/)?.[0]||'';
 for(const rate of [0.5,0.75,1,1.25,1.5,2,2.5,5]){
  const state={playing:true,frames:Array.from({length:201},(_,i)=>({sim_time:i/20})),index:0,lastPlayback:0,generation:1};
  const nodes={playSpeed:{value:String(rate)},playBtn:{},playbackMode:{}};
  const context={state,$:id=>nodes[id]||(nodes[id]={}),requestAnimationFrame:()=>{},notice:()=>{},display:async index=>{state.index=index;},document:{getElementById:id=>nodes[id]}};
  vm.createContext(context);vm.runInContext(helper+'\n'+source.slice(begin,end)+';this.advance=animate;',context);
  await context.advance(1000);await context.advance(2000);
  assert.equal(state.index,rate*20,rate+'x should advance by simulation time instead of one frame');
 }
});
test('Space on a disclosure retains native expand/collapse behavior',()=>{
 const listener=source.split('\n').find(line=>line.startsWith("document.addEventListener('keydown'"));
 let handler,plays=0,prevented=0;
 const context={document:{activeElement:{tagName:'SUMMARY'},querySelector:()=>null,addEventListener:(_event,fn)=>handler=fn},$:()=>({click:()=>plays++}),step:()=>{}};
 vm.createContext(context);vm.runInContext(listener,context);
 handler({code:'Space',key:' ',preventDefault:()=>prevented++});
 assert.equal(plays,0);assert.equal(prevented,0);
});


function sceneFixture(assets,stall=false){
 const nodes={},state={frame:{seq:0,display_images:assets},sensor:null,generation:1},context={window:{},setTimeout:(fn,ms)=>setTimeout(fn,stall?10:ms),clearTimeout,Image:class{constructor(){this.naturalWidth=100;}async decode(){if(stall)return new Promise(()=>{});};}};
 vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/scene.js'),'utf8'),context);
 const node=id=>nodes[id]||(nodes[id]={hidden:true,dataset:{}});
 const views=context.window.SceneViews.create({state,$:node,assetUrl:(asset,gt=false)=>'asset/'+asset.id+(gt?'?GT':''),value:String});
 return {nodes,state,views};
}
test('camera chooser uses recorded Agent views and excludes the simulator BEV',async()=>{
 const assets=['CAM_FRONT','CAM_BACK','bev'].map((sensor_id,i)=>({sensor_id,id:i+1,seq:0,width:100,height:50,sensor_frame:200}));
 const f=sceneFixture(assets);await f.views.renderCameras(1);
 assert.equal(f.nodes.sensorSlider.max,2);assert.equal(f.state.sensor,'CAM_FRONT');
 assert.equal(f.nodes.bevImage.src,'asset/3?GT');
 await f.nodes.sensorSlider.oninput({target:{value:'1'}});
 const chosen=f.state.sensor;assert.notEqual(chosen,'CAM_FRONT');
 assert.equal(f.nodes.heroImage.src,'asset/'+assets.find(a=>a.sensor_id===chosen).id);
 f.state.frame.display_images=[...assets].reverse();await f.views.renderCameras(1);
 assert.equal(f.state.sensor,chosen,'Changing frame asset order must not change selected camera');
 assert.equal(f.nodes.bevImage.src,'asset/3?GT','Camera selection must not change the BEV pane');
});

test('camera chooser displays the backend camera description without guessing a model layout',async()=>{
 const f=sceneFixture([{sensor_id:'rgb_0',id:1,seq:0,width:80,height:40,sensor_frame:20,camera:{role:'agent_camera',label:'LEFT / 左视 · rgb_0'}}]);
 await f.views.renderCameras(1);
 assert.match(f.nodes.sensorName.textContent,/LEFT/);
 assert.match(f.nodes.sensorName.textContent,/rgb_0/);
 assert.equal(f.nodes.sensorSlider.max,1);
});

test('simulator role remains authoritative for a custom observer sensor ID',async()=>{
 const f=sceneFixture([{sensor_id:'rgb_0',id:1,seq:0,width:80,height:40,sensor_frame:20,camera:{role:'agent_camera',label:'FRONT / 前视 · rgb_0'}},
 {sensor_id:'overhead_custom',id:2,seq:0,width:80,height:80,sensor_frame:20,camera:{role:'simulator_bev',label:'TOP DOWN'}}]);
 await f.views.renderCameras(1);
 assert.equal(f.nodes.sensorSlider.max,1);
 assert.equal(f.nodes.bevImage.src,'asset/2?GT');
});

test('a stalled fetch times out instead of permanently locking polling',async()=>{
 const begin=source.indexOf('async function api('),end=source.indexOf('\nconst post=',begin);
 const context={window:{},AbortController,setTimeout:(fn,ms)=>setTimeout(fn,Math.min(ms,10)),clearTimeout,
  fetch:(_url,options)=>new Promise((_resolve,reject)=>options?.signal?.addEventListener('abort',()=>reject(Object.assign(new Error('aborted'),{name:'AbortError'}))))};
 vm.createContext(context);vm.runInContext(source.slice(begin,end)+';this.request=api;',context);
 await assert.rejects(Promise.race([context.request('/test'),new Promise((_r,reject)=>setTimeout(()=>reject(new Error('request never settled')),100))]),/超时/);
});

test('poll recovers the connection label and retries interrupted route initialization',async()=>{
 const begin=source.indexOf('async function poll()'),end=source.indexOf("\n$('runSelect')",begin);
 const ready=source.match(/function connectionReady\(\)\{[\s\S]*?\n\}/)?.[0]||'';
 const nodes={connection:{textContent:'连接暂不可用'},notice:{dataset:{kind:'connection'}}},state={run:'r',route:'q',routeReady:false};
 let retries=0;
 const context={state,pollBusy:false,window:{},$:id=>nodes[id]||(nodes[id]={dataset:{}}),notice:()=>{},
  loadRoutes:async()=>{},loadFrames:async()=>{},loadRuns:async()=>{},chooseRoute:async()=>{retries++;state.routeReady=true;}};
 vm.createContext(context);vm.runInContext(ready+'\n'+source.slice(begin,end)+';this.pollOnce=poll;',context);
 await context.pollOnce();
 assert.equal(retries,1);assert.match(nodes.connection.innerHTML||nodes.connection.textContent,/服务已连接/);
});
test('single-camera input is supported without inventing a missing BEV observation',async()=>{
 const f=sceneFixture([{sensor_id:'rgb_0',id:1,seq:0,width:1024,height:512,sensor_frame:20}]);
 await f.views.renderCameras(1);
 assert.equal(f.nodes.sensorSlider.disabled,true);assert.equal(f.nodes.sensorPosition.textContent,'1 / 1');
 assert.equal(f.nodes.bevImage.hidden,true);assert.equal(f.nodes.bevEmpty.hidden,false);
 assert.equal(f.nodes.heroImage.src,'asset/1');
});

test('seeking before the first BEV frame clears later-action provenance',async()=>{
 const f=sceneFixture([{sensor_id:'bev',id:3,seq:277,width:1024,height:1024,sensor_frame:300}]);
 f.state.frame.seq=278;await f.views.renderCameras(1);
 assert.match(f.nodes.bevMeta.textContent,/278/);
 f.state.frame={seq:0,display_images:[]};
 f.state.bevStatus={source:'dedicated_simulator_observer'};
 await f.views.renderCameras(1);
 assert.equal(f.nodes.bevImage.hidden,true);
 assert.equal(f.nodes.bevMeta.textContent,'当前动作之前没有已记录俯视帧');
 assert.equal(f.nodes.bevFrame.title,f.nodes.bevFrame.textContent);
});

test('BEV decode timeout clears the previous frame provenance',async()=>{
 const f=sceneFixture([{sensor_id:'bev',id:3,seq:0,width:100,height:100,sensor_frame:10}],true);
 f.nodes.bevMeta={textContent:'观测来自动作 278'};
 f.nodes.bevFrame={title:'old sensor frame'};
 await f.views.renderCameras(1);
 assert.equal(f.nodes.bevMeta.textContent,'当前俯视图未加载');
 assert.equal(f.nodes.bevFrame.title,f.nodes.bevFrame.textContent);
 assert.equal(f.nodes.bevImage.hidden,true);
});

test('a stalled image does not lock polling or leave an old image under a new camera label',async()=>{
 const f=sceneFixture([{sensor_id:'CAM_FRONT',id:1,seq:0,width:80,height:40,sensor_frame:20}],true);
 await Promise.race([f.views.renderCameras(1),new Promise((_resolve,reject)=>setTimeout(()=>reject(new Error('image never settled')),100))]);
 assert.equal(f.state.cameraRetry,true);
 assert.equal(f.nodes.heroImage.hidden,true);
 assert.equal(f.nodes.cameraEmpty.hidden,false);
 assert.match(f.nodes.cameraMeta.textContent,/加载失败/);
});

test('missing telemetry is shown as unknown while a measured zero remains zero',()=>{
 const begin=source.indexOf('function renderFrame()'),end=source.indexOf('function renderEvents(',begin);
 for(const [speed,expected] of [[undefined,'—'],[0,'0.0']]){
  const nodes={},frame={seq:0,sim_time:0,carla_frame:1};if(speed!==undefined)frame.speed_mps=speed;
  const context={state:{frame,frames:[frame],routes:[],index:0,totalActions:1,requestedAction:1},window:{},
   $:id=>nodes[id]||(nodes[id]={style:{}}),actionOf:f=>f.seq+1,value:(x,d=1)=>typeof x==='number'&&Number.isFinite(x)?x.toFixed(d):'—'};
  vm.createContext(context);vm.runInContext(source.slice(begin,end)+';renderFrame();',context);
  assert.equal(nodes.speed.textContent,expected);
 }
});

test('control curves do not turn missing values into zero or join across missing samples',()=>{
 const scene=fs.readFileSync(path.join(__dirname,'../web/scene.js'),'utf8');
 const begin=scene.indexOf('function drawControls()'),end=scene.indexOf('function drawAll()',begin),draws=[];
 const c={beginPath(){},moveTo(){},lineTo(){},stroke(){}};
 const context={state:{frames:[{control:{throttle:.2}},{control:{}},{control:{throttle:.4}}],index:2},
  context:()=>({c,w:200,h:100}),path:(_c,points)=>{if(points.length>1)draws.push(points);}};
 vm.createContext(context);vm.runInContext(scene.slice(begin,end)+';drawControls();',context);
 assert.equal(draws.length,0);
});

test('task reset disables exports and removes previous task provenance tooltips',()=>{
 const begin=source.indexOf('function resetObservation()'),end=source.indexOf('async function loadRoutes()',begin);
 const nodes={},node=id=>nodes[id]||(nodes[id]={style:{},dataset:{},title:'previous task metadata',disabled:false,removeAttribute(){}});
 const context={state:{run:'new_task',route:null,routes:[]},$:node,drawAll:()=>{},window:{UsagePanel:{render:()=>{}}}};
 vm.createContext(context);vm.runInContext(source.slice(begin,end)+';resetObservation();',context);
 for(const id of ['exportBtn','saveTaskBtn','rawBtn'])assert.equal(node(id).disabled,true,id);
 for(const id of ['sensorName','navigationLabel','usageSummary'])assert.equal(node(id).title,'',id);
 assert.equal(node('benchmarkKind').textContent,'—','新任务加载时不能保留上一任务类型');
 assert.equal(node('storageValue').textContent,'—','新任务加载时不能保留上一任务容量');
 assert.equal(node('runSelect').title,'new_task','任务选择器提示必须与当前任务一致');
});

test('empty resource data clears GPU choices and provenance from the previous task',()=>{
 const nodes={},node=id=>nodes[id]||(nodes[id]={dataset:{},style:{},title:'old provenance',value:'1',replaceChildren(...children){this.options=children;this.value='';}});
 const context={window:{},document:{getElementById:node}};vm.createContext(context);
 vm.runInContext(fs.readFileSync(path.join(__dirname,'../GPU-CPU-usage-record/panel.js'),'utf8'),context);
 context.window.UsagePanel.render(null,null,'new_task');
 assert.equal(node('usageGpu').value,'');assert.equal(node('usageSummary').title,'');
});

test('resource panel selects an owned GPU with unknown memory and never labels N/A as zero',()=>{
 const nodes={},node=id=>nodes[id]||(nodes[id]={dataset:{},value:'',hidden:false,
  replaceChildren(...options){this.value=options[0]?.value??'';},getBoundingClientRect(){return {width:0,height:0};}});
 const context={window:{},document:{getElementById:node},Option:class{constructor(text,value){this.text=text;this.value=String(value);}}};
 vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,'../GPU-CPU-usage-record/panel.js'),'utf8'),context);
 const sample={recorded_at:'2026-12-03T00:00:00Z',process_cpu_percent:0,process_rss_mb:0,
  host_cpu_percent:0,host_memory_used_mb:0,host_memory_total_mb:1000,processes:[],gpus:[
   {index:0,owned_memory_mb:0,owned_processes:[]},
   {index:2,owned_memory_mb:null,owned_processes:[{pid:123,memory_mb:null}],device_memory_used_mb:null,device_memory_total_mb:null}]};
 context.window.UsagePanel.render({workers:[{worker_id:'own',samples:[sample],latest:sample}]},null,'task');
 assert.equal(node('usageGpu').value,'2');
 assert.equal(node('usageGpuMemory').textContent,'未记录');
 assert.match(node('usageSummary').textContent,/未记录/);
 assert.doesNotMatch(node('usageGpuNote').textContent,/0\.0/);
});
