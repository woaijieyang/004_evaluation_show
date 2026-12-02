/* 真实页面渲染逻辑的节点切换回归；不构造正式测评结果。 */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
function element(){return {dataset:{},children:[],textContent:'',replaceChildren(){this.children=[];},append(n){this.children.push(n);}};}
const nodes={},get=id=>nodes[id]||(nodes[id]=element());let render;
const context={document:{getElementById:get,querySelector:()=>get('panel'),createElement:element,hidden:false},
 window:{addEventListener:(name,fn)=>{render=fn;}},setInterval:()=>0,console,AbortController,setTimeout,clearTimeout};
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
