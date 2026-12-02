/* 真实页面渲染逻辑的节点切换回归；不构造正式测评结果。 */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
function element(){return {dataset:{},children:[],textContent:'',replaceChildren(){this.children=[];},append(n){this.children.push(n);}};}
const nodes={},get=id=>nodes[id]||(nodes[id]=element());let render,progress;
const context={document:{getElementById:get,querySelector:()=>get('panel'),createElement:element,hidden:false},
 window:{addEventListener:(name,fn)=>{render=fn;}},setInterval:fn=>{progress=fn;return 0;},console,AbortController,setTimeout,clearTimeout};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../web/vl.js'),'utf8'),context);
const vl={question_id:50,question:'action question',answer:'model answer',latency_ms:598.3,latency_scope:'question_to_answer',
 pipeline:{active_node:'50',nodes:[{id:'24',label:'Q24',reference:true},{id:'50',label:'Q50'}],edges:[]},
 reasoning_nodes:[{question_id:24,question:'reference question',answer:'reference answer',gt_reference:true,latency_ms:1.2},
 {question_id:50,question:'action question',answer:'model answer',gt_reference:false,latency_ms:598.3}]};
const frame={run_id:'task_a',route_id:'route_a',vl};
render({detail:frame});assert.equal(get('decisionLatency').textContent,'598.3 ms');
get('decisionChain').children[0].onclick();
assert.equal(get('decisionLatency').textContent,'1.2 ms');
assert.match(get('decisionAnswerType').textContent,/GT/);
render({detail:{...frame,carla_frame:101}});
assert.equal(get('decisionQuestion').textContent,'reference question','轮询不能重置所选节点');
delete vl.reasoning_nodes[0].latency_ms;render({detail:frame});
assert.equal(get('decisionLatency').textContent,'—','历史未记录节点耗时不能借用最后一题');
render({detail:{...frame,route_id:'route_b'}});
assert.equal(get('decisionQuestion').textContent,'action question','切换路线清空选择');
render({detail:{...frame,vl_attached:true,vl_attachment_provenance:{source:'native.jsonl',sha256:'a'.repeat(64),alignment:'verified'}}});
assert.match(get('decisionClock').textContent,/历史公开日志附件/);
assert.match(get('decisionSource').textContent,/native.jsonl/);
assert.match(get('decisionSource').textContent,/SHA256/);
console.log('VL node timing, selection persistence and route isolation PASS');

render({detail:{run_id:'task_b',route_id:'direct',vl:{language_generated:false,answer:null,gate:{activated:false,score:.29296875,threshold:.66},latency_ms:.3,latency_scope:'gate_mlp_only_cuda_synchronized'}}});
assert.equal(get('decisionQuestionBox').hidden,true,'直接动作分支不应显示空问题卡片');
assert.equal(get('decisionAnswerBox').hidden,true,'没有语言时不应保留大幅空回答卡片');
assert.equal(get('decisionDirectNote').hidden,false);
assert.match(get('decisionDirectNote').textContent,/未生成语言/);
assert.equal(get('decisionGate').textContent,'p=0.293 · threshold=0.660');
assert.match(get('decisionLatencyScope').textContent,/gate MLP/);
render({detail:{run_id:'task_b',route_id:'generated',vl:{language_generated:true,answer:'actual language'}}});
assert.equal(get('decisionQuestionBox').hidden,true,'未发布问题时不生成空白问题占位');
assert.equal(get('decisionAnswerBox').hidden,false);
assert.equal(get('decisionDirectNote').hidden,true);
assert.equal(get('decisionAnswer').textContent,'actual language');
render({detail:{run_id:'task_b',route_id:'question',vl:{question:'actual question',answer:'actual answer'}}});
assert.equal(get('decisionQuestionBox').hidden,false,'切回问答必须恢复真实问题');
assert.equal(get('decisionAnswerBox').hidden,false);
console.log('VL compact direct-action and question/answer transition PASS');

render({detail:{run_id:'task_b',route_id:'warmup',vl:{}}});
assert.equal(get('decisionDirectNote').hidden,true,'没有语言事件时不显示不存在的详情入口提示');
get('workPhase').textContent='previous task ended';
render({detail:{run_id:'new_task',route_id:null,vl:null,loading:true}});
assert.match(get('workPhase').textContent,/加载当前任务/,'加载期立即清除上一任务阶段');

async function verifyWorkerProgress(){
 context.fetch=async()=>({ok:true,json:async()=>({workers:[
  {worker_id:'worker_one',process_alive:true,progress:{route_id:null,status:'ready',detail:'other worker stage'}},
  {worker_id:'worker_two',process_alive:true,progress:{route_id:null,status:'ready',detail:'selected worker stage'}}]})});
 render({detail:{run_id:'parallel_task',route_id:'route_two',worker_id:'worker_two',route_status:'running',live:true}});
 await progress();assert.equal(get('workPhase').textContent,'selected worker stage','SDK阶段不能误用其他worker');
 render({detail:{run_id:'parallel_task',route_id:'legacy_unknown',route_status:'running',live:true}});
 await progress();assert.match(get('workPhase').textContent,/暂无活动阶段/,'多个未知归属阶段不能任取第一项');
 console.log('VL concurrent-worker progress attribution PASS');
}
verifyWorkerProgress().catch(error=>{console.error(error);process.exitCode=1;});
