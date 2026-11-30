'use strict';
// 纯数据逻辑测试，不打开浏览器，不把合成数据当作正式测评。
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../web/app.js'),'utf8');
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
   if(url.endsWith('/resources')){resourceReady();return new Promise(r=>resolveResource=r);}
   throw new Error('unexpected API '+url);
  }};
 const pending=routesHelper(context)();await ready;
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
 const route=(name,status,score,invalidated=false)=>({route_id:name,route_name:name,status:'ended',invalidated,result:{official_result:{status,scores:{score_composed:score,score_route:score,score_penalty:1}}}});
 const context={Map,Number,String,$:id=>nodes[id]||(nodes[id]={}),value:(v,d)=>v.toFixed(d)};
 vm.createContext(context);vm.runInContext(match[0]+';this.render=renderBenchmark;',context);
 context.render({run:{expected_routes:3,kind:'evaluation'},routes:[route('a','Perfect',100),route('b','Completed',50),route('c','Failed - Agent got blocked',0),route('invalid','Perfect',100,true)]});
 assert.equal(nodes.benchmarkDone.textContent,'3 / 3');
 assert.match(nodes.benchmarkReceipt.textContent,/车辆完成路线 2 条/);
 assert.equal(nodes.benchmarkDs.textContent,'50.00');
});
