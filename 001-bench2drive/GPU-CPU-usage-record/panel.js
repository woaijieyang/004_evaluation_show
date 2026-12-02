'use strict';
// 资源板块独立于模型和回放实现；输入仅为当前任务的 worker 采样记录。
window.UsagePanel={
 data:null,at:null,task:null,
 render(data,at,task,preferredWorker){
  this.data=data;this.at=at;this.task=task;this.preferredWorker=preferredWorker;
  const $=id=>document.getElementById(id),select=$('usageWorker');if(!select)return;
  const workers=data?.workers||[],prior=select.value;
  if(select.dataset.task!==task){select.dataset.task=task;select.dataset.manual='false';}
  if(select.dataset.preferred!==String(preferredWorker||'')){select.dataset.preferred=String(preferredWorker||'');select.dataset.manual='false';}
  const signature=task+'|'+workers.map(x=>x.worker_id).join('|');
  if(select.dataset.signature!==signature){
   select.replaceChildren(...workers.map(w=>new Option(w.worker_id,w.worker_id)));
   select.dataset.signature=signature;
   if(workers.some(w=>w.worker_id===prior))select.value=prior;
  }
  if(select.dataset.manual!=='true'&&workers.length){
   const selected=workers.find(w=>w.worker_id===preferredWorker)||[...workers].sort((a,b)=>Number(Boolean(b.latest?.root_alive))-Number(Boolean(a.latest?.root_alive))||String(b.latest?.recorded_at||'').localeCompare(a.latest?.recorded_at||''))[0];
   select.value=selected.worker_id;
  }
  select.onchange=()=>{select.dataset.manual='true';window.dispatchEvent(new Event('e2e-usage-worker'));this.render(this.data,this.at,this.task,this.preferredWorker);};
  const worker=workers.find(w=>w.worker_id===select.value)||workers[0];
  const rows=(worker?.samples||[]).filter(s=>!at||s.recorded_at<=at).slice(-180);
  const sample=rows.at(-1);
  $('usageEmpty').hidden=Boolean(sample);$('usageContent').hidden=!sample;
  if(!sample){
   $('usageState').textContent=workers.length?'所选动作之前尚无资源采样':'本任务暂无资源记录';
   if($('usageSummary')){$('usageSummary').textContent='暂无采样';$('usageSummary').title='';}
   const gpu=$('usageGpu');gpu.replaceChildren();gpu.dataset.signature='';gpu.dataset.worker='';gpu.dataset.manual='false';
   return;
  }
  const num=(n,d=1)=>typeof n==='number'?n.toFixed(d):'—';
  const gib=(n,d=1)=>typeof n==='number'&&Number.isFinite(n)?num(n/1024,d)+' GiB':'未记录';
  $('usageState').textContent=(at?'动作时刻采样':'最近采样')+' · '+new Date(sample.recorded_at).toLocaleTimeString('zh-CN',{timeZone:'Asia/Singapore',hour12:false});
  $('usageCpu').textContent=num(sample.process_cpu_percent)+'%';
  $('usageRam').textContent=num(sample.process_rss_mb/1024,2)+' GiB';
  $('usageHost').textContent='整机 CPU '+num(sample.host_cpu_percent)+'% · 内存 '+num(sample.host_memory_used_mb/1024,1)+' / '+num(sample.host_memory_total_mb/1024,1)+' GiB';
  const gpuSelect=$('usageGpu');const gpuSignature=(sample.gpus||[]).map(g=>g.index).join('|');
  if(gpuSelect.dataset.signature!==gpuSignature){gpuSelect.replaceChildren(...(sample.gpus||[]).map(g=>new Option('GPU '+g.index,g.index)));gpuSelect.dataset.signature=gpuSignature;}
  if(gpuSelect.dataset.worker!==worker.worker_id){gpuSelect.dataset.worker=worker.worker_id;gpuSelect.dataset.manual='false';}
  // 某些驱动会在GPU0保留数MiB上下文；默认选择本worker实际占用最多的卡。
  if(gpuSelect.dataset.manual!=='true'){
   const own=[...(sample.gpus||[])].filter(g=>g.owned_processes?.length)
    .sort((a,b)=>(b.owned_memory_mb??-1)-(a.owned_memory_mb??-1))[0];
   if(own)gpuSelect.value=String(own.index);
  }
  gpuSelect.onchange=()=>{gpuSelect.dataset.manual='true';this.render(this.data,this.at,this.task,this.preferredWorker);};
  const gpu=sample.gpus?.find(g=>String(g.index)===gpuSelect.value);
  $('usageGpuUtil').textContent=num(gpu?.device_util_percent,0)+'%';
  $('usageGpuMemory').textContent=gpu?gib(gpu.owned_memory_mb,2):'—';
  if($('usageSummary')){
   $('usageSummary').textContent=(gpu?'GPU '+gpu.index+' · '+gib(gpu.owned_memory_mb,2):'GPU 未采样')+' · CPU '+num(sample.process_cpu_percent,0)+'%';
   $('usageSummary').title=worker.worker_id+' · '+sample.recorded_at;
  }
  $('usageGpuNote').textContent=sample.gpu_error||('GPU采样 '+(sample.gpu_sampled_at?new Date(sample.gpu_sampled_at).toLocaleTimeString('zh-CN',{timeZone:'Asia/Singapore',hour12:false}):'—')+' · 整卡显存 '+gib(gpu?.device_memory_used_mb)+' / '+gib(gpu?.device_memory_total_mb)+' · 可用 '+gib(gpu?.device_memory_free_mb)+' · 设备负载包含其他用户');
  const body=$('usageProcesses');body.replaceChildren();
  for(const p of sample.processes||[]){const tr=document.createElement('tr');for(const v of [p.pid,p.name,num(p.cpu_percent)+'%',num(p.rss_mb/1024,2)+' GiB']){const td=document.createElement('td');td.textContent=v;tr.appendChild(td);}body.appendChild(tr);}
  const canvas=$('usageChart'),rect=canvas.getBoundingClientRect();
  if(rect.width<2||rect.height<2)return;
  const ratio=devicePixelRatio||1,w=rect.width,h=110;
  canvas.width=w*ratio;canvas.height=h*ratio;const c=canvas.getContext('2d');c.scale(ratio,ratio);c.fillStyle='#fafbfd';c.fillRect(0,0,w,h);
  if(rows.length>1){const max=Math.max(100,...rows.map(r=>r.process_cpu_percent));c.strokeStyle='#6d91be';c.lineWidth=1.8;c.beginPath();rows.forEach((r,i)=>{const x=10+i*(w-20)/(rows.length-1),y=h-16-r.process_cpu_percent/max*(h-32);i?c.lineTo(x,y):c.moveTo(x,y);});c.stroke();c.fillStyle='#8895a7';c.font='11px sans-serif';c.fillText('CPU · 0—'+Math.ceil(max)+'% · '+rows.length+' 次采样',12,16);}
 }
};
