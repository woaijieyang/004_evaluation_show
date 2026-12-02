'use strict';
// 统一视图模块：消费标准frame/map/asset数据，不导入模型、不加载权重。
window.SceneViews={
 create({state,$,assetUrl,value}){
// 方向与角色由模拟器模块统一解释；视图层只消费数据描述。
const isBev=x=>x.camera?.role==='simulator_bev'||(!x.camera&&/(^bev$|bird.?eye|top.?down)/i.test(x.sensor_id));
const escapeLabel=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function cameraLabel(asset){return asset.camera?.label||asset.sensor_id+' · 方向未标注';}

function cameraAssets(){
 // 固定sensor ID顺序，让视角滑条在不同动作之间保持稳定。
 return [...(state.frame?.display_images||[])].filter(a=>!isBev(a)).sort((a,b)=>String(a.sensor_id).localeCompare(String(b.sensor_id),'en'));
}
const pendingImages={};
function viewImage(role,url){
 if(pendingImages[role]?.showUrl===url)return pendingImages[role];
 if(pendingImages[role]){pendingImages[role].cancelDecode?.();pendingImages[role].src='';}
 const image=new Image();image.showUrl=url;image.src=url;pendingImages[role]=image;return image;
}
async function decodeImage(image){
 let timer;
 try{await Promise.race([image.decode(),new Promise((_resolve,reject)=>{image.cancelDecode=()=>reject(new Error('已切换图像'));timer=setTimeout(()=>reject(new Error('图像加载超时')),8000);})]);return true;}
 catch{return false;}
 finally{clearTimeout(timer);image.cancelDecode=null;}
}
async function renderCameras(generation){
 const images=cameraAssets(),bev=(state.frame?.display_images||[]).find(isBev),displayedSeq=state.frame?.seq;
 state.cameraRetry=false;
 // 现有BEV相机与本车GT红框保持原样；模型内部BEV不属于这里的必需输入。
 if(bev){
  const view=viewImage('bev',assetUrl(bev,true));
  const loaded=await decodeImage(view);
  if(generation!==state.generation||displayedSeq!==state.frame?.seq)return;
  if(!loaded){
   state.cameraRetry=true;$('bevImage').hidden=true;$('bevEmpty').hidden=false;
   $('bevFrame').textContent='模拟器俯视图加载失败，正在重试';
   $('bevFrame').title=$('bevFrame').textContent;
   $('bevMeta').textContent='当前俯视图未加载';
  }
  if(loaded&&generation===state.generation&&displayedSeq===state.frame?.seq&&view.naturalWidth){
   $('bevImage').src=view.src;$('bevImage').hidden=false;$('bevEmpty').hidden=true;
   $('bevFrame').textContent=bev.sensor_id+' · sensor frame '+bev.sensor_frame+' · '+bev.width+'×'+bev.height+' 源图 · 本车红框 GT';
   $('bevFrame').title=$('bevFrame').textContent;
   $('bevMeta').textContent=bev.seq===state.frame.seq?'本动作观测':'观测来自动作 '+(bev.seq+1);
  }
 }else{
  $('bevImage').hidden=true;$('bevEmpty').hidden=false;
  const status=state.bevStatus;
  $('bevFrame').textContent=status?.error?'模拟器俯视相机不可用：'+status.error:status?.source==='dedicated_simulator_observer'?'等待模拟器俯视相机首帧':'该记录尚无模拟器俯视RGB，历史未采集的画面不能回补';
  // 回退到首帧之前时，同时清除后续动作的来源文字和悬浮提示。
  $('bevFrame').title=$('bevFrame').textContent;
  $('bevMeta').textContent='当前动作之前没有已记录俯视帧';
 }
 const slider=$('sensorSlider');slider.max=Math.max(1,images.length);slider.disabled=images.length<2;
 const select=$('sensorSelect');select.innerHTML=images.map(a=>'<option value="'+escapeLabel(a.sensor_id)+'" title="'+escapeLabel(JSON.stringify(state.sensorSpecs?.[a.sensor_id]||{}))+'">'+escapeLabel(cameraLabel(a))+'</option>').join('');select.disabled=images.length<2;
 if(!images.length){$('heroImage').hidden=true;$('cameraEmpty').hidden=false;$('sensorPosition').textContent='0 / 0';$('cameraMeta').textContent='当前动作之前没有已记录相机帧';return;}
 if(!images.some(a=>a.sensor_id===state.sensor))state.sensor=images.find(a=>/front|rgb$/i.test(a.sensor_id))?.sensor_id||images[0].sensor_id;
 const index=images.findIndex(a=>a.sensor_id===state.sensor),asset=images[index];
 slider.value=index+1;slider.title=images.map((a,i)=>(i+1)+'. '+cameraLabel(a)).join('\n');select.value=asset.sensor_id;
 $('sensorPosition').textContent=(index+1)+' / '+images.length;$('sensorName').textContent=cameraLabel(asset);
 $('sensorName').title=JSON.stringify(state.sensorSpecs?.[asset.sensor_id]||{});
 const image=viewImage('main',assetUrl(asset));
 const loaded=await decodeImage(image);
 if(!loaded){
  if(generation===state.generation&&asset.sensor_id===state.sensor&&displayedSeq===state.frame?.seq){state.cameraRetry=true;$('heroImage').hidden=true;$('cameraEmpty').hidden=false;$('cameraMeta').textContent='相机图像加载失败，正在重试 · '+asset.sensor_id;}
  return;
 }
 if(generation!==state.generation||asset.sensor_id!==state.sensor||displayedSeq!==state.frame?.seq)return;
 $('heroImage').src=image.src;$('heroImage').hidden=false;$('cameraEmpty').hidden=true;
 $('sensorFrame').textContent='sensor frame '+asset.sensor_frame;
 $('cameraMeta').textContent=asset.seq===state.frame.seq?'观测与记录对应 · '+asset.width+' × '+asset.height:'复用已采集观测 seq '+asset.seq+' · 当前 seq '+state.frame.seq;
 $('cameraMeta').title=$('cameraMeta').textContent;
}
function context(id){const canvas=$(id),rect=canvas.getBoundingClientRect(),ratio=Math.min(2,devicePixelRatio||1);if(!rect.width||!rect.height)return null;const w=Math.floor(rect.width),h=Math.floor(rect.height);if(canvas.width!==w*ratio||canvas.height!==h*ratio){canvas.width=w*ratio;canvas.height=h*ratio;}const c=canvas.getContext('2d');c.setTransform(ratio,0,0,ratio,0,0);c.clearRect(0,0,w,h);return {c,w,h};}
function path(c,points,xy,color,width,dashed=false){if(points.length<2)return;c.beginPath();c.setLineDash(dashed?[5,6]:[]);points.forEach((p,i)=>{const [x,y]=xy(p);i?c.lineTo(x,y):c.moveTo(x,y);});c.strokeStyle=color;c.lineWidth=width;c.lineCap='round';c.lineJoin='round';c.stroke();c.setLineDash([]);}
function drawMap(){const view=context('mapCanvas');if(!view)return;const {c,w,h}=view;c.fillStyle='#fcfdfe';c.fillRect(0,0,w,h);const ref=(state.map.reference_route||[]).map(x=>x.xyz),trajectory=state.trajectory?state.trajectory.filter(f=>f.seq<=(state.frame?.seq??-1)).map(f=>f.xyz):state.frames.slice(0,state.index+1).filter(f=>f.pose).map(f=>f.pose.xyz),ego=state.frame?.pose;let center=[0,0],span=80/state.zoom;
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
 if(!paths.length){c.fillStyle='#9caebb';c.textAlign='center';c.font='14px sans-serif';c.fillText('本次动作未发布轨迹',w/2,h/2);return;}
 const pts=paths.flatMap(x=>x.points).concat([[0,0]]),xs=pts.map(p=>p[0]),ys=pts.map(p=>p[1]);const xmin=Math.min(...xs)-2,xmax=Math.max(...xs)+2,ymin=Math.min(...ys)-2,ymax=Math.max(...ys)+2,scale=Math.min((w-60)/(xmax-xmin),(h-35)/(ymax-ymin));const xy=p=>[w/2+(p[0]-(xmin+xmax)/2)*scale,h/2-(p[1]-(ymin+ymax)/2)*scale];
 c.strokeStyle='#e8eef3';c.beginPath();const [zx,zy]=xy([0,0]);c.moveTo(25,zy);c.lineTo(w-15,zy);c.moveTo(zx,10);c.lineTo(zx,h-15);c.stroke();
 paths.forEach((p,i)=>path(c,p.points,xy,['#e78749','#168b91','#6089c7','#a784b8','#b3a55e','#d27c94'][i%6],2));c.beginPath();c.arc(zx,zy,3,0,7);c.fillStyle='#243f53';c.fill();c.font='12px sans-serif';c.fillStyle='#8ba0af';c.textAlign='left';c.fillText('axis1 ↑',8,15);c.fillText('axis0 →',w-60,h-6);
}
function drawControls(){
 const view=context('controlChart');if(!view)return;const {c,w,h}=view;
 const rows=state.frames.slice(Math.max(0,state.index-200),state.index+1);
 c.strokeStyle='#edf1f5';for(const y of [15,h/2,h-15]){c.beginPath();c.moveTo(17,y);c.lineTo(w-17,y);c.stroke();}
 if(rows.length<2)return;
 for(const [key,color] of [['throttle','#008f85'],['brake','#d45e6c'],['steer','#e78749']]){
  let segment=[];
  const flush=()=>{if(segment.length>1)path(c,segment,p=>[17+p[0]*(w-34)/(rows.length-1),h-15-p[1]*(h-30)],color,1.7);segment=[];};
  rows.forEach((frame,i)=>{const value=frame.control?.[key];if(typeof value!=='number'||!Number.isFinite(value)){flush();return;}segment.push([i,key==='steer'?(value+1)/2:value]);});
  flush();
 }
}
function drawAll(){drawMap();drawPred();drawControls();}

 $('sensorSlider').oninput=event=>{
  const cameras=cameraAssets(),index=Math.max(0,Math.min(cameras.length-1,Number(event.target.value)-1));
  if(!cameras[index])return;
  state.sensor=cameras[index].sensor_id;return renderCameras(state.generation);
 };
 $('sensorSelect').onchange=event=>{
  if(!cameraAssets().some(a=>a.sensor_id===event.target.value))return;
  state.sensor=event.target.value;return renderCameras(state.generation);
 };
 return {drawAll,drawMap,renderCameras};
 }
};
