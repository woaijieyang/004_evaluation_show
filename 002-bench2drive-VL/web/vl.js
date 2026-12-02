/* 只展示公开协议快照；不访问模型、控制器或核心可变state。 */
(() => {
  const byId=id=>document.getElementById(id);
  let snapshot=null,selectedNode=null,selectionContext=null;
  const text=(id,value)=>{const n=byId(id);if(n)n.textContent=value??'—';};
  const asText=value=>typeof value==='string'?value:JSON.stringify(value,null,2);
  function answer(data){
    const question=asText(data.question||snapshot?.vl?.question||snapshot?.vl?.instruction||'').trim();
    const output=data.answer==null?'':asText(data.answer).trim();
    const vl=snapshot?.vl;
    const direct=vl?.gate?.activated===false||vl?.language_generated===false;
    text('decisionQuestion',question);text('decisionAnswer',output);
    byId('decisionQuestionBox').hidden=!question;
    byId('decisionAnswerBox').hidden=!output;
    byId('decisionBody').dataset.single=String(!question||!output);
    byId('decisionBody').hidden=!question&&!output;
    const note=byId('decisionDirectNote');note.hidden=Boolean(question||output||!vl||!Object.keys(vl).length);
    note.textContent=direct?'当前为直接动作分支，未生成语言；车辆控制见上方动作栏。':'本动作未发布文本问题或回答；数据来源与其他公开字段可在下方展开查看。';
    byId('decisionAnswerBox').dataset.reference=String(data.gt_reference===true);
    text('decisionAnswerType',data.gt_reference?'Benchmark reference · GT替代':'公开输出');
    text('decisionLatency',typeof data.latency_ms==='number'?data.latency_ms.toFixed(1)+' ms':'—');
    const scope=data.latency_scope;
    const scopes=new Map([['gate_mlp_only_cuda_synchronized','仅 gate MLP · CUDA 同步计时'],
      ['question_to_answer','问答请求：问题发出 → 回答返回'],
      ['所选节点 question_to_answer','所选节点问答请求耗时'],
      ['所选节点 question_to_answer 合计','所选节点问答请求耗时合计']]);
    text('decisionLatencyScope',scopes.get(scope)||scope||'所选节点未单独记录耗时');
    byId('decisionLatencyScope').title=scope||'';
  }
  function render(detail){
    snapshot=detail;const vl=detail?.vl;const present=vl&&Object.keys(vl).length>0;
    if(detail?.loading)text('workPhase','正在加载当前任务与观测');
    const context=(detail?.run_id||'')+'/'+(detail?.route_id||'');
    if(context!==selectionContext){selectionContext=context;selectedNode=null;}
    document.querySelector('.decisionPanel').dataset.empty=String(!present);
    const gate=vl?.gate;const direct=gate?.activated===false||vl?.language_generated===false;
    text('decisionBranch',!present?'当前动作无语言事件':direct?'直接动作分支':gate?.activated?'语言生成分支':vl.gt_reference?'GT参考节点':'模型问答');
    byId('decisionBranch').dataset.branch=direct?'direct':vl?.gt_reference?'reference':'language';
    text('decisionClock',present?(detail.vl_attached?'历史公开日志附件 · ':detail.vl_is_reused?'复用决策 · 首次记录帧 '+detail.vl_recorded_carla_frame+' · ':'新决策 · ')+(vl.clock_domain||'未声明时钟域')+' '+(vl.source_frame??'—')+' · 当前CARLA '+(detail.carla_frame??'—'):'当前动作尚无语言记录');
    const proof=detail?.vl_attachment_provenance;
    text('decisionSource',(vl?.source||'本动作未发布；可通过SDK或框架adapter接入')+
      (proof?'\n原生文件：'+proof.source+'\nSHA256：'+proof.sha256+'\n对齐依据：'+proof.alignment:''));
    const probability=value=>typeof value==='number'&&Number.isFinite(value)?value.toFixed(3):'—';
    text('decisionGate',gate?'p='+probability(gate.score)+' · threshold='+probability(gate.threshold):'本方法未发布gate');
    const chain=byId('decisionChain');chain.replaceChildren();
    const nodes=vl?.pipeline?.nodes||[],answers=vl?.reasoning_nodes;
    if(!nodes.length){
      const n=document.createElement('p');n.className='muted';
      n.textContent=gate?'观测 → gate判断 → '+(direct?'轨迹/控制':'语言 → 轨迹/控制'):'未提供节点依赖';chain.append(n);
    }
    function select(node){
      const rows=Array.isArray(answers)?answers.filter(a=>String(a.question_id)===String(node.id)):[];
      if(!rows.length)return false;
      selectedNode=String(node.id);
      for(const button of chain.children)button.dataset.active=String(button.dataset.node===selectedNode);
      const times=rows.map(a=>a.latency_ms);
      answer({question:rows.map(a=>a.question||'Q'+a.question_id).join('\n\n'),
              answer:rows.map(a=>asText(a.answer)).join('\n\n'),gt_reference:rows.every(a=>a.gt_reference),
              latency_ms:times.every(x=>typeof x==='number')?times.reduce((a,b)=>a+b,0):null,
              latency_scope:times.every(x=>typeof x==='number')?'所选节点 question_to_answer'+(rows.length>1?' 合计':''):null});
      return true;
    }
    for(const node of nodes.slice(0,64)){
      const b=document.createElement('button');b.type='button';b.textContent=node.label||node.id;
      b.dataset.reference=String(node.reference===true);b.dataset.active=String(String(node.id)===String(vl.pipeline.active_node));
      b.dataset.node=String(node.id);
      b.title=(node.reference?'GT参考节点；':'')+'点击查看本动作已记录的节点回答';
      b.onclick=()=>{
        select(node);
      };chain.append(b);
    }
    if(nodes.length>64){const n=document.createElement('span');n.textContent='其余'+(nodes.length-64)+'个节点见原始记录';chain.append(n);}
    answer(vl||{});
    if(selectedNode!==null){const node=nodes.find(n=>String(n.id)===selectedNode);if(node)select(node);}
    text('decisionDependencies',vl?.pipeline?.edges?.length?vl.pipeline.edges.map(e=>e.from+' → '+e.to).join(' · '):'未提供节点依赖');
    text('decisionInputs',vl?.input_refs?.length?vl.input_refs.map(x=>(x.sensor_id??x.asset_id??'未命名')+' ['+(x.role||'input')+']').join(' · '):'未发布输入引用；上方中间窗口展示Agent实际相机');
  }
  window.addEventListener('e2e-show-frame',event=>render(event.detail));render(null);
  let progressRequest=false;
  async function progress(){
    if(window.E2E_OFFLINE){text('workPhase','离线回放');return;}
    if(progressRequest||!snapshot?.run_id||snapshot.loading||document.hidden)return;
    if(snapshot.route_status&&!['starting','running'].includes(snapshot.route_status)){
      text('workPhase','当前路线已封存 · 可回放已记录动作');return;
    }
    const run=snapshot.run_id,route=snapshot.route_id;
    const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),5000);
    progressRequest=true;
    try{
      const response=await fetch('/api/runs/'+encodeURIComponent(run)+'/progress',{signal:controller.signal,cache:'no-store'});
      if(!response.ok)throw new Error('progress unavailable');
      const data=await response.json();if(run!==snapshot?.run_id||route!==snapshot?.route_id)return;
      const active=data.workers.filter(w=>w.process_alive);
      if(!active.length){text('workPhase','任务进程已结束 · 可回放已记录动作');return;}
      if(snapshot.live===false){text('workPhase','历史回放 · 后台任务仍在执行');return;}
      const worker=snapshot.worker_id;
      const current=active.find(w=>w.progress.route_id===route&&(!worker||w.worker_id===worker))||
        active.find(w=>!w.progress.route_id&&(worker?w.worker_id===worker:active.length===1));
      if(!current){text('workPhase','所选路线暂无活动阶段 · 其他路线仍在运行');return;}
      const p=current.progress;
      const age=p.status==='running'&&current.seconds_since_update!=null?' · '+Math.floor(current.seconds_since_update)+' 秒':'';
      text('workPhase',p.detail?p.detail+age:'进程运行中 · 等待下一次控制观测');
    }catch(error){if(run===snapshot?.run_id)text('workPhase','阶段信息暂不可用；连接恢复后自动重试');}
    finally{clearTimeout(timer);progressRequest=false;}
  }
  setInterval(progress,2000);
})();
