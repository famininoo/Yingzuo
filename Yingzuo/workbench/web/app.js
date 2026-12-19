import {firstActions} from './first.js';
import {cardActions} from './cards.js';
import {reviewActions} from './review.js';
import {escape as e,icon,button,seedButton,pickerImages,field,recipeFields,parameterSummary,pages,nav,renderPage,currentShot,currentTake,mediaById,recipeById,assetMediaId,editableName,audioPlayer,url,jobs} from './ui.js';
import {EditQueue,placeReferences,compatibleParameters,retakeNeighbors,formalizeParameters,isCharacter} from './editing.js';
import {queueLabel,queueBody} from './queue.js';

const $=id=>document.getElementById(id);
const S={data:{projects:[],recipes:[],media:[],jobs:[],project:null,engine:{}},projectId:localStorage.getItem('yingzuo-project')||'',
  page:location.hash.slice(1)||'projects',shotId:localStorage.getItem('yingzuo-shot')||'',takeId:null,candidateView:'all',showRejected:false,previewId:null,assetFilter:'全部',assetSearch:'',assetTrash:false,schemeFilter:'全部',exportSize:localStorage.getItem('yingzuo-export-size')||'native',hiddenJobs:new Set(),upload:null,picker:null,imageForm:null,renaming:null};
let saveTimer=null,toastTimer,dragged=null,loading=null,contextSaving=Promise.resolve(),lastContext='',saveError=false;
let queueData=null,queueLoading=false,queueCancelling=false,queueLast=0;
const detailsState=new Map(),imageDrafts=new Map(),generationRequests=new Map();
const edits=new EditQueue(async entry=>{await api('/api/shot/save',entry);},entries=>{
  try {localStorage.setItem('yingzuo-unsaved',JSON.stringify(entries));}catch {}
  paintSaveState();
});
try {for(const entry of JSON.parse(localStorage.getItem('yingzuo-unsaved')||'[]'))if(entry.project&&entry.shot&&entry.values)edits.queue(entry.project,entry.shot,entry.values);}catch {}
try {for(const [key,value] of JSON.parse(localStorage.getItem('yingzuo-folds')||'[]'))detailsState.set(key,value);}catch {}
for(const key of [...detailsState.keys()])if(key==='shot-parameters'||key==='image-parameters'||key.endsWith('advanced'))detailsState.delete(key);
try {for(const [key,value] of JSON.parse(localStorage.getItem('yingzuo-image-drafts')||'[]'))imageDrafts.set(key,value);}catch {}
try {for(const [key,value] of JSON.parse(localStorage.getItem('yingzuo-generation-requests')||'[]'))generationRequests.set(key,value);}catch {}
try {for(const id of JSON.parse(localStorage.getItem('yingzuo-hidden-jobs')||'[]'))if(typeof id==='string')S.hiddenJobs.add(id);}catch {}
function rememberRequests(){try{localStorage.setItem('yingzuo-generation-requests',JSON.stringify([...generationRequests]));}catch {}}

async function api(path,body) {
  let response;
  try {response=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Workbench':'1'},body:JSON.stringify(body)}:{cache:'no-store'});}
  catch {throw Error('暂时连接不上工作台，请稍后重试。');}
  const value=await response.json();
  if(!response.ok){const error=Error(value.error||'操作未完成，请重试。');error.status=response.status;throw error;}
  return value;
}
function toast(text,error=false,seeds=[]) {clearTimeout(toastTimer);const appendSeeds=el=>seeds.forEach(seed=>{const b=document.createElement('button');b.className='seed-copy';b.dataset.action='copy-seed';b.dataset.seed=String(seed);b.title='点击复制种子';b.setAttribute('aria-label','复制种子 '+seed);b.textContent='种子 '+seed;el.append(' ',b);});if($('dialog').open&&$('dialog-toast')){const notice=$('dialog-toast');notice.textContent=text;appendSeeds(notice);notice.hidden=false;notice.className='dialog-notice'+(error?' error':'');$('toast').classList.remove('show');return;}$('toast').textContent=text;appendSeeds($('toast'));$('toast').className='toast show'+(error?' error':'');toastTimer=setTimeout(()=>$('toast').classList.remove('show'),error?8000:4200);}
function remember(){localStorage.setItem('yingzuo-project',S.projectId||'');localStorage.setItem('yingzuo-shot',S.shotId||'');const key=S.projectId+'/'+S.shotId;if(S.projectId&&S.shotId&&key!==lastContext){lastContext=key;const body={project:S.projectId,shot:S.shotId};contextSaving=contextSaving.catch(()=>{}).then(()=>api('/api/context/select',body)).catch(()=>{lastContext='';});}}
function typing(){const a=document.activeElement;return a&&['INPUT','TEXTAREA','SELECT'].includes(a.tagName);}
function watching(){return [...document.querySelectorAll('video,audio')].some(m=>!m.paused);}
function paintConnection(){
  const q=queueData||{...S.data.engine,running:[],pending:[],recent:[]},label=queueLabel(q);
  $('queue-title').textContent=label.title;$('queue-detail').textContent=label.detail;
  $('connection').classList.toggle('offline',!q.connected);
  if(!$('queue-panel').hidden&&!queueCancelling){const body=$('queue-body'),scroll=body.scrollTop,history=body.querySelector('details')?.open;const focused=body.contains(document.activeElement)?document.activeElement:null,id=focused?.dataset.id;body.innerHTML=queueBody(q);if(history&&body.querySelector('details'))body.querySelector('details').open=true;body.scrollTop=scroll;if(id)[...body.querySelectorAll('[data-id]')].find(x=>x.dataset.id===id)?.focus({preventScroll:true});}
}
async function pollQueue(){
  if(queueLoading||document.hidden)return;queueLoading=true;
  try{queueData=await api('/api/queue');queueLast=Date.now();paintConnection();}
  catch {if(queueData){queueData={...queueData,connected:false};paintConnection();}}
  finally{queueLoading=false;}
}
function closeQueue(){if($('queue-panel').hidden)return;$('queue-panel').hidden=true;$('connection').setAttribute('aria-expanded','false');}
function paintSaveState(){if($('save-state'))$('save-state').innerHTML=saveError?button('未保存 · 重试','retry-save','text-button small'):edits.pending?'正在保存…':'已保存';}
function restoreDetails(root=document){root.querySelectorAll('[data-detail]').forEach(el=>{if(detailsState.has(el.dataset.detail))el.open=detailsState.get(el.dataset.detail);});}
function mergeDrafts(data){for(const entry of edits.snapshot())if(data.project?.id===entry.project){const v=data.project.shots.find(v=>v.id===entry.shot);if(v)Object.assign(v,entry.values);}return data;}
function render(){
  $('nav').innerHTML=nav(S.page);
  $('breadcrumb').innerHTML=`<span>创作空间</span><span>／</span><strong>${e(S.data.project&&S.page!=='projects'?S.data.project.title:pages.find(([id])=>id===S.page)?.[1]||'我的作品')}</strong>`;
  $('main').innerHTML=renderPage(S);restoreDetails($('main'));paintConnection();paintSaveState();
  if(S.page==='studio'&&currentShot(S)?.resume_sampling){
    $('shot-settings').querySelectorAll('input,textarea,select,button').forEach(el=>{if(el.id!=='recipe'&&el.dataset.action!=='sampling-redraft')el.disabled=true;});
    $('main').querySelectorAll('[data-field="seed"],[data-field="randomize"]').forEach(el=>el.disabled=true);
  }
  $('import-button').textContent=S.data.profile==='portable'?'导入镜头包':'导入剧本 / 提示词';
  $('import-button').dataset.action=S.data.profile==='portable'?'cards-open':'import';
  $('import-button').disabled=!S.projectId;$('import-button').title=S.projectId?'查看原文与分镜，勾选需要的镜头':'先新建或打开作品';
  document.title=(S.data.project?S.data.project.title+' · ':'')+'映作 · 视频制作工作台';
}
async function load(force=true){
  if(loading){if(force){await loading;return load(true);}return;}
  const project=S.projectId;
  let finish;loading=new Promise(resolve=>finish=resolve);
  try{
    let data;
    try{data=await api('/api/state'+(project?'?project='+project:''));}
    catch(error){if(!project||!error.message.includes('作品不存在'))throw error;S.projectId='';data=await api('/api/state');remember();}
    if(project&&project!==S.projectId&&data.project)return;
    data.jobs=data.jobs.filter(j=>j.status!=='failed'||!S.hiddenJobs.has(j.id));
    for(const [key,value] of generationRequests)if(data.jobs.some(j=>j.request_key===value.request_key)){generationRequests.delete(key);rememberRequests();}
    const liveAsset=$('dialog').open&&S.dialogMode==='asset'&&!$('dialog').querySelector('[data-detail="asset-definition"]')?.open;
    if(!force&&(typing()||S.renaming||watching()||$('dialog').open&&!liveAsset||edits.pending)){S.data.engine=data.engine;S.data.jobs=data.jobs;paintConnection();if($('jobs-region'))$('jobs-region').innerHTML=jobs(S);return;}
    mergeDrafts(data);const unchanged=JSON.stringify(data)===JSON.stringify(S.data);S.data=data;
    if(S.data.project&&!S.data.project.shots.some(v=>v.id===S.shotId)){S.shotId=S.data.project.shots[0]?.id;S.takeId=null;S.candidateView='all';S.showRejected=false;}
    remember();
    if(force||!unchanged){render();if(!force&&liveAsset)assetDetail(S.assetDetailId);}
  }catch(error){if(force){$('main').innerHTML=`<div class="error-screen"><h2>暂时没有连接上工作台。</h2><p>${e(error.message)}</p>${button('重新连接','reload','quiet','style="margin-top:16px"')}</div>`;}else paintConnection();}
  finally{loading=null;finish();}
}
async function openProject(id,page='studio'){await finishActiveRename();await flush();S.projectId=id;S.page=page;S.shotId='';S.takeId=null;S.candidateView='all';S.showRejected=false;S.previewId=null;remember();location.hash=page;await load();window.scrollTo({top:0,behavior:'instant'});}
async function navigate(page){await finishActiveRename();await flush();S.page=page;S.previewId=null;location.hash=page;remember();render();window.scrollTo({top:0,behavior:'instant'});}
function queueSave(values){
  const v=currentShot(S);if(!v)return;
  if(values.prompt!==undefined){v.prompt_stale=false;delete v.prompt_reference_signature;}
  else if(v.prompt_reference_signature&&Object.keys(values).some(k=>['references','reference_roles','first_frame','last_frame','recipe'].includes(k)))v.prompt_stale=true;
  Object.assign(v,values);saveError=false;edits.queue(S.projectId,v.id,values);
  clearTimeout(saveTimer);saveTimer=setTimeout(()=>flush().catch(error=>toast('保存未完成，草稿已留在本机。'+error.message,true)),650);
}
function anchorValues(value,anchor,id){const values={[anchor]:id,retake_anchors:[]};if(anchor==='first_frame'&&value.transition!=='continue')Object.assign(values,{transition:id?'reframe':'cut',dependency:null});return values;}
async function flush(){
  clearTimeout(saveTimer);
  try{await edits.flush();saveError=false;paintSaveState();}
  catch(error){saveError=true;paintSaveState();throw error;}
}
function modal(title,body,footer='',wide=false){S.dialogMode='other';$('dialog').classList.toggle('wide-dialog',wide);$('dialog-content').innerHTML=`<div class="dialog-head"><h2>${title}</h2><button class="dialog-close" data-action="close-dialog" aria-label="关闭">×</button></div><div class="dialog-body">${body}</div><div id="dialog-toast" class="dialog-notice" role="status" aria-live="polite" hidden></div>${footer?`<div class="dialog-footer">${footer}</div>`:''}`;restoreDetails($('dialog'));if(!$('dialog').open)$('dialog').showModal();}
function close(){readImageForm();$('dialog').querySelectorAll('video,audio').forEach(m=>m.pause());if($('dialog').open)$('dialog').close();S.picker=null;}
async function generateFor(project,shotId,count){
  const owner=project+'/'+shotId,pending=generationRequests.get(owner)||{request_key:crypto.randomUUID(),count};
  generationRequests.set(owner,pending);rememberRequests();
  let result;
  try{result=await api('/api/generate',{project,shot:shotId,...pending});}
  catch(error){if(error.status>=400&&error.status<500){generationRequests.delete(owner);rememberRequests();}throw error;}
  generationRequests.delete(owner);rememberRequests();
  const values=result.jobs||[result];if(S.projectId===project&&currentShot(S)?.id===shotId){S.takeId=null;S.candidateView='latest';S.showRejected=false;}
  await load();await pollQueue();toast('已提交 '+values.length+' 个新候选。原采用版保留，审阅后再决定替换。',false,values.map(j=>j.payload.settings.seed));
}
async function beginRename(el){
  await finishActiveRename();
  const kind=el.dataset.kind,id=el.dataset.id,record=kind==='asset'?S.data.project.assets.find(a=>a.id===id):mediaById(S,id),parent=el.closest('.inline-name');
  if(!record||!parent)return;
  parent.innerHTML=`<input class="inline-name-input" aria-label="${kind==='asset'?'新素材名称':'新图片名称'}" maxlength="100" value="${e(record.title)}" data-inline-rename>`;
  const input=parent.querySelector('input');S.renaming={project:S.projectId,kind,id,title:record.title,input,parent};input.focus();input.select();
}
async function finishActiveRename(){if(S.renaming)await finishRename(S.renaming.input);}
async function finishRename(input,cancel=false){
  const f=S.renaming;if(!f||f.input!==input)return;if(f.promise)return f.promise;
  const title=input.value.trim();
  if(cancel||title===f.title){S.renaming=null;f.parent.innerHTML=editableName(f.title,f.kind,f.id);return;}
  if(!title){input.focus();throw Error('名称不能为空。输入新名称，或按 Esc 取消。');}
  input.readOnly=true;
  f.promise=(async()=>{
    try{
      if(f.kind==='asset')await api('/api/asset/save',{project:f.project,asset:f.id,values:{title}});
      else await api('/api/media/save',{project:f.project,media:f.id,title});
      if(S.projectId===f.project){const record=f.kind==='asset'?S.data.project.assets.find(a=>a.id===f.id):mediaById(S,f.id);if(record)record.title=title;}
      f.parent.innerHTML=editableName(title,f.kind,f.id);S.renaming=null;toast('名称已保存。');
    }catch(error){delete f.promise;input.readOnly=false;if(input.isConnected)input.focus();else S.renaming=null;throw error;}
  })();
  return f.promise;
}
function download(value,name){const blob=new Blob([typeof value==='string'?value:JSON.stringify(value,null,2)],{type:typeof value==='string'?'text/plain;charset=utf-8':'application/json;charset=utf-8'});const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);}
function uploadDialog(context={purpose:'asset'}){if(!S.projectId){toast('先新建或打开一个作品。');return;}S.upload={project:S.projectId,shot:currentShot(S)?.id,...context};$('upload-input').multiple=!context.anchor&&!context.voice;$('upload-input').accept=context.voice?'.wav,.mp3,.flac,.m4a,.ogg,.aac':context.purpose==='candidate'?'video/mp4,video/quicktime,video/webm':context.slot!==undefined||context.anchor||context.image||context.asset?'image/png,image/jpeg,image/webp':'image/png,image/jpeg,image/webp,video/mp4,video/quicktime,video/webm,.wav,.mp3,.flac,.m4a,.ogg,.aac';$('upload-input').click();}
async function uploadFiles(files,context){
  if(!S.projectId)return;
  await flush();const project=context.project||S.projectId,key=context.shot||currentShot(S)?.id;
  const document=await api('/api/state?project='+project),target=document.project.shots.find(v=>v.id===key),form=context.image?S.imageForm:null,results=[];
  if(context.slot!==undefined)placeReferences(target.references,files.map(f=>f.name),context.slot,recipeById(S,target.recipe)?.capabilities.references||0);
  if(context.image&&form.refs.length+files.length>(recipeById(S,form.recipe)?.capabilities.references||0))throw Error('来源参考图数量超过当前生图方案的上限。');
  if(context.anchor&&files.length!==1)throw Error('首帧或尾帧一次请选择一张图片。');
  if(context.voice&&files.length!==1)throw Error('角色声音参考一次请选择一个音频文件。');
  for(const file of files){
    if(context.voice&&!/\.(wav|mp3|flac|m4a|ogg|aac)$/i.test(file.name))throw Error('角色声音参考需要 WAV、MP3、FLAC、M4A、OGG 或 AAC 音频。');
    if(context.purpose==='candidate'&&!file.type.startsWith('video/'))throw Error('这里需要视频文件。图片请放入素材库或参考槽。');
    if((context.slot!==undefined||context.anchor)&&!file.type.startsWith('image/'))throw Error('参考槽需要图片。视频请导入候选。');
    toast('正在导入 '+file.name+'…');
    const response=await fetch('/api/upload',{method:'POST',headers:{'X-Workbench':'1','X-Project':project,'X-Purpose':context.purpose||'asset','X-File-Name':encodeURIComponent(file.name),
      'X-Shot':key||'','X-Asset':context.voice?'':context.asset||'','X-View':context.view||'default'},body:file});
    const result=await response.json();if(!response.ok)throw Error(result.error);
    results.push(result.id);
  }
  if(context.slot!==undefined){await flush();const latest=(await api('/api/state?project='+project)).project.shots.find(v=>v.id===key);await api('/api/shot/save',{project,shot:key,values:{references:placeReferences(latest.references,results,context.slot,recipeById(S,latest.recipe).capabilities.references)}});}
  if(context.anchor){const latest=(await api('/api/state?project='+project)).project.shots.find(v=>v.id===key);await api('/api/shot/save',{project,shot:key,values:anchorValues(latest,context.anchor,results[0])});}
  if(form){form.refs.push(...results);saveImageDraft(form);}
  if(context.voice)await api('/api/asset/voice',{project,asset:context.asset,media:results[0]});
  await load();if(form&&project===S.projectId)imageForm(form.asset,form.view,true);if(context.voice&&project===S.projectId)assetDetail(context.asset);toast(`已导入 ${results.length} 份素材${context.voice?'，已绑定角色声音':context.slot!==undefined?'，按顺序加入原镜头参考':''}。`);
}
function picker(context){
  S.picker={project:S.projectId,shot:currentShot(S)?.id,...context};
  const pictures=pickerImages(S,context),first=context.anchor==='first_frame';
  modal(context.anchor==='first_frame'?'选择首帧':context.anchor==='last_frame'?'选择尾帧':'选择参考图片',
    `<p>点击图片填入${context.image?'生图参考':e(currentShot(S).title)}。${first?'可选上一段首帧、素材库或上传图片。':context.anchor?'也可以选择已有片段的真实首末帧。':'输入顺序对应 Picture 编号。'}</p><div class="filter-row">${button('素材库图片','picker-assets','small quiet')}${first?'':button('包含片段首末帧','picker-all','small quiet')}${button('上传新图片','picker-upload','small primary')}</div><input class="input picker-search" id="picker-search" aria-label="搜索参考图片" placeholder="按图片名称搜索…" value="${e(context.query||'')}">${pictures.length?`<div class="picker-grid">${pictures.map(m=>`<button class="picker-item" data-action="choose-image" data-id="${m.id}"><img src="${m.url}" alt="${e(m.title)}"><span>${e(m.title)}</span></button>`).join('')}</div>`:'<div class="empty"><h3>没有找到图片。</h3><p>可调整搜索、上传图片，或在素材库生成。</p></div>'}`,button('取消','close-dialog','quiet'),true);
}
function referenceDetail(slot){
  const v=currentShot(S),id=v.references[slot],m=mediaById(S,id);if(!m)return;
  S.referenceSlot=slot;
  modal(`Picture ${slot+1} · 参考图`, `<img class="reference-preview" src="${m.url}" alt="${e(m.title)}">${field('图片名称','reference-title',m.title,{data:false,attrs:'maxlength="100"'})}${field('这张图约束什么','reference-role',v.reference_roles?.[id]||'',{data:false,help:'例如：主角的身份和服装；可以是一张普通照片或一张组合图。'})}<div class="plain-row">${button('前移一位','move-reference','quiet small',`data-slot="${slot}" data-direction="-1" ${slot===0?'disabled':''}`)}${button('后移一位','move-reference','quiet small',`data-slot="${slot}" data-direction="1" ${slot===v.references.length-1?'disabled':''}`)}${button('替换图片','replace-reference','quiet small',`data-slot="${slot}"`)}</div><p class="field-hint">调顺序后 Picture 编号会变化。移出镜头保留素材库图片；删除到回收站仍可恢复。</p>`,button('移出本镜头','remove-reference','quiet',`data-slot="${slot}"`)+button('删除到回收站','archive-media','quiet',`data-id="${id}" data-remove-slot="${slot}"`)+button('保存名称与用途','save-reference','primary'),true);
}
const viewNames={portrait:'人像特写',front:'正面',side:'侧面',back:'背面',default:'主参考图'};
const viewGuides={
  portrait:'标准高清人像特写，面部正对镜头，清楚展示脸型、五官、肤色、发型与发际线。均匀柔和光线，中性表情，简单浅灰背景，无配饰遮挡脸部。单人单张，不要拼图、文字或水印。',
  front:'服装与身体正面参考，身体正对镜头，双臂自然略离躯干，保持同一服装、材质、配饰和身体比例，完整展示衣服、双腿与鞋子。简单中性背景、均匀照明，不要文字或水印。',
  side:'服装与身体严格侧面参考，身体朝向画面左侧，保持同一服饰和身体比例，完整展示侧面轮廓、配件与鞋子。简单中性背景、均匀照明，不要文字或水印。',
  back:'服装与身体背面参考，身体背对镜头，保持同一服装和身体比例，清楚展示背部纹样、配件与鞋子。简单中性背景、均匀照明，不要文字或水印。',
  composite:'一张完整的人物参考组合图，包含四个清晰区域：一幅高清人像特写，以及同一人物、同一服装和比例的正面、侧面、背面三视图。特写清楚展示五官与发型，三视图完整展示服装和鞋子，均匀柔和光线、简单中性背景。各区域呈现同一身份，不加入其他人物、文字标签或水印。',
  default:'一张清晰的参考照片或画面，完整展示需要保持的主体特征、材质和服饰，按需求保持风格、光照和背景。不要文字、水印或无关主体。'};
function assetDetail(id){
  const a=S.data.project.assets.find(a=>a.id===id);if(!a)return;
  S.assetDetailId=id;
  const mid=assetMediaId(S,a),m=mediaById(S,mid),candidates=a.candidates.filter(c=>mediaById(S,c.media)&&!mediaById(S,c.media).metadata.archived);
  if(m?.kind==='audio'){audioDetail(a,m);return;}
  const voice=mediaById(S,a.voice_media);
  const extras=[...new Set(Object.values(a.views))].filter(key=>key!==mid&&mediaById(S,key)&&!mediaById(S,key).metadata.archived);
  modal(e(a.title),`<div class="asset-detail-layout"><div>${m?m.kind==='image'?`<button class="image-button large-preview" data-action="preview-media" data-id="${mid}" data-return-asset="${id}" aria-label="放大主参考图"><img src="${m.url}" alt="${e(a.title)}"></button>`:`<video class="reference-preview" controls src="${m.url}"></video>`:'<div class="view-empty main-empty">等待上传参考图</div>'}</div><div><h3>主参考图</h3><div class="plain-row">${S.data.profile==='portable'?'':button('生成候选','image-form','primary',`data-id="${id}" data-view="default"`)}${button('上传 / 替换','upload-view','quiet',`data-id="${id}" data-view="default"`)}</div>${m?.kind==='image'?`<div class="plain-row" style="margin-top:12px">${button('用作镜头参考','use-asset','quiet',`data-media="${mid}"`)}${button('删除此图','archive-media','quiet small',`data-id="${mid}" data-return-asset="${id}"`)}</div>`:''}</div></div>
    ${isCharacter(a)&&m?.kind!=='video'?`<div class="voice-section"><h3>角色声音参考</h3><p class="field-hint">绑定一次；本镜使用这个角色的参考图时，自动带入声音。选择清晰的单人对白，建议 3 至 10 秒，只参考音色。</p>${voice?`${audioPlayer(voice)}<p class="field-hint">${e(voice.title)} · ${voice.metadata.duration.toFixed(2)} 秒${voice.metadata.archived?' · 已删除，请更换':''}</p>`:'<p class="field-hint">还没有绑定声音。</p>'}<div class="plain-row">${button(voice?'更换声音':'选择声音素材','pick-voice','quiet small',`data-asset="${id}"`)}${button('从视频提取','extract-voice','quiet small',`data-asset="${id}"`)}${button('上传声音','upload-voice','quiet small',`data-asset="${id}"`)}${voice?button('移除绑定','remove-voice','quiet small',`data-asset="${id}"`):''}</div></div>`:m?.kind==='video'&&m.metadata.audio?`<div class="voice-section">${button('提取声音参考','extract-voice','quiet',`data-media="${m.id}"`)}</div>`:''}
    <details class="details" data-detail="asset-definition"><summary>分类与生图默认提示词 · 按需填写</summary><div class="parameter-fields">${field('素材名称','edit-asset-title',a.title,{data:false,attrs:'maxlength="100"'})}${field('分类','edit-asset-type',a.type,{data:false,attrs:'list="asset-types"'})}<datalist id="asset-types">${['人物','场景','服装','道具','其他'].map(t=>`<option value="${t}">`).join('')}</datalist>${field('生图默认正向提示词（可选）','edit-asset-prompt',a.prompt,{data:false,area:true,help:'例如：年轻女子，青绿色长袍，柔和光线；新建生图草稿时带入。'})}${field('生图默认负向提示词（可选）','edit-asset-negative',a.negative,{data:false,area:true,help:'例如：模糊、文字、水印；实际作用取决于所选生图方案是否支持。'})}${button('保存素材信息','save-asset','primary small',`data-id="${id}"`)}</div></details>
    ${extras.length?`<details class="details" data-detail="asset-extra-views"><summary>已有补充视角 · ${extras.length} 张，可按需使用</summary><div class="picker-grid">${extras.map(key=>`<div class="view-card"><img src="${url(S,key)}" alt="${e(mediaById(S,key).title)}">${button('用作参考','use-asset','quiet small',`data-media="${key}"`)}</div>`).join('')}</div></details>`:''}
    ${S.data.jobs.some(j=>j.asset===id&&!['done','failed','cancelled'].includes(j.status))?'<div class="notice-inline">参考图生成中…</div>':''}
    ${candidates.length?`<div class="section-subhead"><h3>素材候选 · ${candidates.length} 版</h3><span class="muted"></span></div><div class="picker-grid">${candidates.map(c=>{const cm=mediaById(S,c.media);return `<div class="view-card">${cm.kind==='image'?`<button class="image-button" data-action="preview-media" data-id="${cm.id}" data-return-asset="${id}" aria-label="放大 ${e(cm.title)}"><img src="${cm.url}" alt="${e(cm.title)}"></button>`:`<video controls src="${cm.url}"></video>`}<h3>${editableName(cm.title,'media',cm.id)}</h3><div class="plain-row">${button(cm.id===mid?'✓ 主参考':'设为主参考','adopt-asset','small quiet',`data-asset="${id}" data-id="${c.id}" data-view="default"`)}${button('删除','archive-media','small quiet',`data-id="${cm.id}" data-return-asset="${id}"`)}</div></div>`;}).join('')}</div>`:''}`,button('完成','close-dialog','primary'),true);
  S.dialogMode='asset';
}
function voiceTargets(){return S.data.project.assets.filter(a=>!a.archived&&isCharacter(a)&&mediaById(S,assetMediaId(S,a))?.kind!=='audio');}
function voiceLibrary(){const archived=new Set(S.data.project.assets.filter(a=>a.archived&&a.type==='声音').flatMap(a=>Object.values(a.views)));return S.data.media.filter(m=>m.kind==='audio'&&!m.metadata.archived&&!archived.has(m.id));}
function audioDetail(a,m){
  const targets=voiceTargets(),bound=targets.filter(v=>v.voice_media===m.id);
  modal(e(a.title),`${audioPlayer(m)}<p class="field-hint">${m.metadata.duration.toFixed(2)} 秒 · ${m.metadata.source_media?'从视频选取的声音片段':'上传的声音参考'}。只选单人对白；提取会保留原有背景声，不会自动分离人声。</p>${bound.length?`<p>已绑定：${bound.map(a=>e(a.title)).join('、')}</p>`:''}${field('绑定到角色','voice-bind-asset',bound[0]?.id||targets[0]?.id||'',{data:false,options:targets.map(a=>({value:a.id,label:a.title}))})}<p class="field-hint">本镜使用角色参考图时自动带入声音；音色效果仍需审听。</p>`,button('完成','close-dialog','quiet')+button('绑定这个声音','bind-audio','primary',`data-media="${m.id}" ${!targets.length?'disabled':''}`),true);
}
function pickVoice(asset){
  S.voicePicker={project:S.projectId,asset};const voices=voiceLibrary();
  modal('选择角色声音参考',`<p>选一段清晰的单人对白；只参考音色，台词仍由本镜提示词决定。</p>${voices.length?voices.map(m=>`<div class="voice-choice"><strong>${e(m.title)}</strong>${audioPlayer(m)}${button('绑定这个声音','choose-voice','small primary',`data-media="${m.id}"`)}</div>`).join(''):'<p>素材库还没有声音参考。可以上传音频，或从已有视频提取。</p>'}`,button('返回角色','asset-back','quiet',`data-id="${asset}"`)+button('上传声音','upload-voice','quiet',`data-asset="${asset}"`)+button('从视频提取','extract-voice','primary',`data-asset="${asset}"`),true);
}
function voiceExtract(mediaId,assetId='',start=0){
  const videos=S.data.media.filter(m=>m.kind==='video'&&m.metadata.audio&&!m.metadata.archived),m=videos.find(m=>m.id===mediaId)||videos[0];
  if(!m)throw Error('当前作品还没有带音轨的视频。可先导入视频，或直接上传声音参考。');
  start=Math.max(0,Math.min(start,Math.max(0,m.metadata.duration-.25)));
  S.voiceExtract={project:S.projectId,media:m.id,asset:assetId};S.voicePreview=false;
  modal('提取角色声音参考',`${field('来源片段','voice-source',m.id,{data:false,options:videos.map(v=>({value:v.id,label:v.title+' · '+v.metadata.duration.toFixed(2)+' 秒'}))})}<video id="voice-video" class="reference-preview" controls playsinline preload="metadata" src="${m.url}"></video><p class="field-hint">听到喜欢的对白后，用播放位置设起止点，或直接填秒数。建议选 3 至 10 秒的单人对白；背景音乐和其他人声也会一起保留。</p><div class="fields-row">${field('开始时间（秒）','voice-start',start.toFixed(2),{type:'number',data:false,attrs:`min="0" max="${m.metadata.duration}" step="0.01"`})}${field('结束时间（秒）','voice-end',Math.min(start+5,m.metadata.duration).toFixed(2),{type:'number',data:false,attrs:`min="0" max="${m.metadata.duration}" step="0.01"`})}</div><div class="plain-row">${button('当前位置设为开始','voice-mark','quiet small','data-edge="start"')}${button('当前位置设为结束','voice-mark','quiet small','data-edge="end"')}${button('试听所选区间','voice-preview','quiet small')}</div>${field('声音素材名称','voice-title',(S.data.project.assets.find(a=>a.id===assetId)?.title||m.title)+' · 声音参考',{data:false,attrs:'maxlength="100"'})}${field('同时绑定到角色','voice-target',assetId,{data:false,options:[{value:'',label:'仅存入素材库，稍后绑定'},...voiceTargets().map(a=>({value:a.id,label:a.title}))]})}`,button('取消','close-dialog','quiet')+button('提取并保存','save-voice-extract','primary'),true);
  $('voice-video').addEventListener('timeupdate',()=>{if(S.voicePreview&&$('voice-video').currentTime>=Number($('voice-end').value)){$('voice-video').pause();S.voicePreview=false;}});
}
function imageDraftKey(f){return (f.project||S.projectId)+'/'+f.asset+'/'+f.view;}
function saveImageDraft(f){if(!f)return;imageDrafts.set(imageDraftKey(f),structuredClone(f));try{localStorage.setItem('yingzuo-image-drafts',JSON.stringify([...imageDrafts]));}catch {}}
function imageForm(id,view='default',preserve=false){
  const a=S.data.project.assets.find(a=>a.id===id);if(!a)return;
  if(!preserve){
    const saved=imageDrafts.get(S.projectId+'/'+id+'/'+view),mid=assetMediaId(S,a),images=S.data.recipes.filter(r=>r.kind==='image');
    const preferred=images.find(r=>r.readiness.ready&&!!r.capabilities.references===!!mid)||images.find(r=>!!r.capabilities.references===!!mid)||images[0];
    if(!preferred)throw Error('请先在生成方案中接入一个生图方案。');
    S.imageForm=saved&&recipeById(S,saved.recipe)?structuredClone(saved):{project:S.projectId,asset:id,view,recipe:preferred.id,refs:mid&&preferred.capabilities.references?[mid]:[],refReserve:[],profiles:{},layout:'default',headless:false,
      prompt:[a.prompt,viewGuides[view]||viewGuides.default].filter(Boolean).join('\n'),negative:a.negative||'',params:{width:768,height:a.type==='人物'?1024:768},seed:42,randomize:true};
  }
  const f=S.imageForm,r=recipeById(S,f.recipe),specs=S.data.recipes.filter(r=>r.kind==='image');
  modal(`生成 ${e(a.title)} · ${viewNames[view]||'参考图'}`,`<p>下面是本次生图提示词，${r.capabilities.negative?'正向写想画什么，负向写要避免什么。':'当前方案未提供有效独立负向引导，排除要求请写进正向。'}</p>${button('重新带入素材默认提示词','image-use-defaults','quiet small')}
    ${field('生图方案','image-recipe',f.recipe,{data:false,options:specs.map(r=>({value:r.id,label:r.name}))})}
    ${a.type==='人物'?`<details class="details" data-detail="character-layout"><summary>人物构图模板（可选）</summary>${field('构图模板','image-layout',f.layout||'default',{data:false,options:[{value:'default',label:'普通单图'},{value:'composite',label:'单张组合图 · 高清特写 + 正侧背三视图'},{value:'portrait',label:'只做人像特写'},{value:'front',label:'只做正面'},{value:'side',label:'只做侧面'},{value:'back',label:'只做背面'}]})}<label class="checkbox-row"><input id="image-headless" type="checkbox" ${f.headless?'checked':''}>三视图从颈部裁切（可选，特写保留完整头部）</label><p class="field-hint">组合图只占一个参考槽。</p>${button('应用构图模板','apply-image-layout','quiet small')}</details>`:''}
    ${field('正向提示词','image-prompt',f.prompt,{data:false,area:true})}${field('负向提示词','image-negative',f.negative,{data:false,area:true,attrs:`style="min-height:85px" ${r.capabilities.negative?'':'readonly'}`,help:r.capabilities.negative?'仅作用于本次生成的参考图，不自动传给生视频。':'已保留给其他生图方案；当前方案不提供独立负向引导。'})}
    ${r.capabilities.references?`<div class="field"><div class="field-label">来源参考图 <small>${f.refs.length} / ${r.capabilities.references}</small></div><div class="plain-row">${f.refs.map((id,i)=>`<button class="anchor" data-action="image-remove-ref" data-id="${id}" aria-label="移除来源图 ${i+1}"><img src="${url(S,id)}" alt="来源图 ${i+1}">×</button>`).join('')}${button('＋ 添加参考','image-add-ref','quiet small',f.refs.length>=r.capabilities.references?'disabled':'')}</div></div>`:''}
    ${f.refReserve?.length?`<p class="field-hint">${f.refReserve.length} 张来源图暂存，切回支持的方案会恢复。</p>`:''}
    <details class="details" data-detail="image-parameters"><summary>尺寸、步数、种子与更多参数</summary><div class="parameter-fields">${recipeFields(r,f.params,'imageparam:')}</div><div class="fields-row">${field('种子','image-seed',f.seed,{type:'number',data:false})}${button('复制','copy-seed','seed-copy','data-seed-input="#image-seed" aria-label="复制当前生图种子"')}<label class="checkbox-row"><input id="image-randomize" type="checkbox" ${f.randomize?'checked':''}>每次换一个</label></div></details>`,button('返回素材','asset-back','quiet',`data-id="${id}"`)+button('检查输入','image-preflight','quiet')+button(S.data.engine.offline?'离线审阅':'生成一个候选','image-generate','primary',S.data.engine.offline?'disabled':''));
  S.dialogMode='image';
}
function readImageForm(){const f=S.imageForm;if(!f||!$('image-prompt'))return;f.prompt=$('image-prompt').value;f.negative=$('image-negative').value;f.seed=Number($('image-seed').value);f.randomize=$('image-randomize').checked;if($('image-layout'))f.layout=$('image-layout').value;if($('image-headless'))f.headless=$('image-headless').checked;document.querySelectorAll('[data-field^="imageparam:"]').forEach(x=>f.params[x.dataset.field.split(':')[1]]=x.type==='checkbox'?x.checked:x.type==='number'?Number(x.value):x.value);saveImageDraft(f);}
function importModal(){
  modal('导入剧本与镜头',`<p>${button('审阅镜头包 · 选择镜头与版本','cards-open','primary')} </p><p>也可以粘贴旧版制作包，直接追加镜头。</p><div class="plain-row" style="margin-bottom:18px">${button('下载示例格式','production-template','quiet small')}${button('复制给 AI 的要求','ai-instructions','quiet small')}${button('选择文件','import-file','quiet small')}</div>${field('制作包内容','production-json','',{area:true,data:false,attrs:'placeholder="{ &quot;script&quot;: &quot;…&quot;, &quot;shots&quot;: […] }" style="min-height:240px"'})}`,button('取消','close-dialog','quiet')+button('导入到当前作品','import-submit','primary'));
}
async function aiPrompt(){
  await flush();const packet=await api('/api/context?project='+S.projectId+'&shot='+currentShot(S).id);S.aiPacket=packet;
  modal('让 AI 按当前参考图写提示词',`<p>填写需求，把说明与参考图交给 AI。</p>${field('这一段想拍什么','ai-request',packet.request,{area:true,data:false,attrs:'placeholder="例如：两人发现红囊产生误会；保留台词与克制的表情…"'})}<div class="plain-row" style="margin-bottom:18px">${button('复制说明 + 下载图册','ai-copy-sheet','primary')}${button('只复制说明','ai-copy','quiet')}${button('下载完整参考包','ai-bundle','quiet small')}</div>${packet.pictures.length||packet.anchors.length?`<img class="ai-reference-sheet" src="${packet.sheet_url}" alt="按当前Picture编号排列的参考图总览">`:''}<details class="details" data-detail="ai-roles"><summary>参考图用途</summary><div style="margin-top:15px">${packet.pictures.map(p=>field(e(p.label+' · '+p.title),'ai-role-'+p.media_id,p.role,{data:false})).join('')}<p class="field-hint">首帧、尾帧单独交接，不占 Picture 编号。改变图片顺序后，需要使用新的说明。</p></div></details><details class="details" data-detail="ai-instructions"><summary>给 AI 的说明预览</summary>${field('说明内容','ai-instructions-preview',packet.instructions,{area:true,data:false,attrs:'readonly'})}</details><div class="section-subhead"><h3>粘贴 AI 返回的结果</h3></div>${field('AI结果 JSON','ai-reply',localStorage.getItem('yingzuo-ai-reply/'+S.projectId+'/'+packet.shot_id)||'',{area:true,data:false,attrs:'placeholder="把 AI 返回的完整 JSON 粘贴到这里…"'})}`,button('关闭','close-dialog','quiet')+button('回填到当前镜头','ai-apply','primary'),true);
}
async function prepareAI(){const packet=S.aiPacket,roles={...currentShot(S).reference_roles};for(const p of packet.pictures)roles[p.media_id]=$('ai-role-'+p.media_id).value;queueSave({ai_request:$('ai-request').value,reference_roles:roles});await flush();S.aiPacket=await api('/api/context?project='+S.projectId+'&shot='+currentShot(S).id);$('ai-instructions-preview').value=S.aiPacket.instructions;return S.aiPacket;}
function downloadURL(href){const a=document.createElement('a');a.href=href+(href.includes('?')?'&':'?')+'download=1';a.download='';a.click();}
async function moveShot(id,direction){const order=S.data.project.shots.map(s=>s.id),i=order.indexOf(id),j=i+direction;if(j<0||j>=order.length)return;[order[i],order[j]]=[order[j],order[i]];await api('/api/shot/order',{project:S.projectId,order});await load();}
async function switchScheme(id){await flush();const result=await api('/api/shot/scheme',{project:S.projectId,shot:currentShot(S).id,recipe:id});S.data.project=result.project;render();return result;}
async function saveReference(){const slot=S.referenceSlot,id=currentShot(S).references[slot];if(!$('reference-title')||!id)return;await api('/api/media/save',{project:S.projectId,media:id,title:$('reference-title').value});queueSave({reference_roles:{...currentShot(S).reference_roles,[id]:$('reference-role').value}});await flush();}

const actions={
  ...firstActions({S,api,modal,close,flush,openProject,toast,download}),
  ...cardActions({S,api,modal,close,flush,load,navigate,toast,download,downloadURL}),
  ...reviewActions({S,api,modal,close,flush,load,toast,render}),
  'queue-toggle':async()=>{const open=$('queue-panel').hidden;$('queue-panel').hidden=!open;$('connection').setAttribute('aria-expanded',String(open));if(open){paintConnection();await pollQueue();}},
  'queue-close':()=>{closeQueue();$('connection').focus();},
  'queue-cancel':async el=>{queueCancelling=true;try{const result=await api('/api/queue/cancel',{id:el.dataset.id,source:el.dataset.source});toast(result.cancelled?'已取消这项任务；完成的候选仍保留。':'这项任务已经结束，正在收取结果。');}finally{queueCancelling=false;queueLast=0;await pollQueue();await load(false);}},
  'rename-shot':()=>{$('shot-title').focus();$('shot-title').select();},
  'delete-shot':async()=>{await flush();const v=currentShot(S);S.deleteShot={project:S.projectId,id:v.id};modal('删除“'+e(v.title)+'”？','<p>这个镜头会从制作列表与粗剪中移除，放入镜头回收站。提示词、参数、候选和采用记录都保留，可以随时恢复。</p>',button('返回','close-dialog','quiet')+button('移到镜头回收站','delete-shot-apply','danger'));},
  'delete-shot-apply':async()=>{const target=S.deleteShot;await api('/api/shot/archive',{project:target.project,shot:target.id});close();S.shotId='';S.takeId=null;S.previewId=null;await load();await pollQueue();toast('镜头已移到回收站，随时可以恢复。');},
  'shot-trash':()=>{const values=S.data.project.archived_shots||[];modal('镜头回收站',`<p>恢复后回到原位置，并保留原来的参数、参考图和候选。</p>${values.map(v=>`<div class="trash-shot"><div><strong>${e(v.shot.title)}</strong><small>${v.shot.takes.length} 个候选${v.shot.adopted?' · 已采用一版':''}</small></div>${button('恢复镜头','restore-shot','quiet small',`data-id="${v.shot.id}" aria-label="恢复 ${e(v.shot.title)}"`)}</div>`).join('')||'<p class="field-hint">回收站是空的。</p>'}`,button('完成','close-dialog','primary'));},
  'restore-shot':async el=>{await api('/api/shot/archive',{project:S.projectId,shot:el.dataset.id,restore:true});S.shotId=el.dataset.id;S.takeId=null;S.candidateView='all';S.showRejected=false;close();await load();await pollQueue();toast('镜头已恢复。');},
  'retake-fixed':async()=>{await flush();const v=currentShot(S),[before,after]=retakeNeighbors(S.data.project.shots,v.id);if(!before?.adopted||!after?.adopted)throw Error('请先采用前后镜头各一个候选。');if(generationRequests.has(S.projectId+'/'+v.id))throw Error('上次生成请求还在核对，请先查看右上角队列。');const choices=S.data.recipes.filter(r=>r.kind==='video'&&r.capabilities.first_frame&&r.capabilities.last_frame);if(!choices.length)throw Error('请先接入支持首末帧的生成方案。');S.retake={project:S.projectId,shot:v.id};modal('重拍（固定首末帧）',`<p><strong>首帧：</strong>“${e(before.title)}”采用区间的末帧。<br><strong>尾帧：</strong>“${e(after.title)}”采用区间的首帧。</p><p>自动按实际裁切位置取帧。沿用本镜提示词、参考图和常用参数，本次只准备重拍。可先检查输入，再单独生成，原采用版保留。</p>${field('重拍生成方案','retake-recipe',choices.some(r=>r.id===v.recipe)?v.recipe:choices[0].id,{data:false,options:choices.map(r=>({value:r.id,label:r.name}))})}<p class="field-hint">当前参数：${e(parameterSummary(recipeById(S,v.recipe),v.params))}。需要修改时可先返回制作页调参。</p>`,button('返回','close-dialog','quiet')+button('仅准备首末帧','retake-apply','primary'));},
  'retake-apply':async()=>{const owner=S.retake,id=$('retake-recipe').value;await api('/api/shot/scheme',{project:owner.project,shot:owner.shot,recipe:id});await api('/api/shot/retake',{project:owner.project,shot:owner.shot});close();await load();toast('已固定前后帧，未提交任务。可先检查输入或撤销重拍准备。');},
  'retry-save':async()=>{await flush();await load();toast('草稿已保存。');},
  'reset-shot-params':async()=>{queueSave({params:Object.fromEntries(recipeById(S,currentShot(S).recipe).fields.map(f=>[f.id,f.default]))});await flush();render();toast('已恢复当前方案默认参数，参考图和提示词保留。');},
  'ai-prompt':()=>aiPrompt(),
  'ai-copy':async()=>{const p=await prepareAI();await navigator.clipboard.writeText(p.instructions);toast('说明已复制；外部AI还需要看到参考图册。');},
  'ai-copy-sheet':async()=>{const p=await prepareAI();await navigator.clipboard.writeText(p.instructions);downloadURL(p.sheet_url);toast('说明已复制、图册已下载。把两者交给AI，再粘贴返回结果。');},
  'ai-bundle':async()=>{const p=await prepareAI();downloadURL(p.bundle_url);toast('参考包包含原图、图册、顺序说明和镜头数据。');},
  'ai-apply':async()=>{await flush();let value;try{value=JSON.parse($('ai-reply').value);}catch{throw Error('请粘贴AI返回的完整JSON。');}await api('/api/ai/apply',{project:S.projectId,shot:currentShot(S).id,package:value});localStorage.removeItem('yingzuo-ai-reply/'+S.projectId+'/'+currentShot(S).id);close();await load();toast('提示词已回填，参考图对应关系检查通过。');},
  'start-engine':async()=>{const result=await api('/api/engine/start',{});toast(result.message);await load();},
  'navigate':async el=>navigate(el.dataset.page), 'reload':async()=>load(),
  'new-project':()=>modal('开始一部新作品',`${field('作品名称','new-title','',{data:false,attrs:'placeholder="例如：月夜归途" maxlength="100" autofocus'})}`,button('取消','close-dialog','quiet')+button('开始制作 '+icon('arrow'),'create-project','primary')),
  'create-project':async()=>{const value=await api('/api/projects',{title:$('new-title').value});close();await openProject(value.id);toast('作品已创建，可以导入提示词或直接开始。');},
  'open-project':async el=>openProject(el.dataset.id),
  'close-dialog':async()=>{await finishActiveRename();close();},
  'help':()=>modal('第一次使用，从这五件事开始。',`<div class="help-steps">${[['1','新建或打开作品','新建作品后，先在候选版本区导入一段自己的视频。'],['2','准备素材与提示词','选择“审阅镜头包”，先对照原文、图号和声音，再勾选需要的镜头。'],['3','重抽与看片',S.data.profile==='portable'?'小样与正式片段分别采样。确认生成前，可展开生成参数查看尺寸和时长。':'快速抽卡可以保留中间状态。正式续采前检查参考和声音。'],['4','采用并继续','采用喜欢的版本，选择固定首帧或换场景。固定首末帧重拍只准备画面，不自动提交。'],['5','检查与导出','在剪辑页核对接缝和顺序。要做声音或字幕，点“新建后期副本”。']].map(([n,t,d])=>`<div class="help-step"><span>${n}</span><div><strong>${t}</strong><p>${d}</p></div></div>`).join('')}</div>`,button('知道了','close-dialog','primary')),
  'new-shot':async()=>{await flush();const result=await api('/api/shot/add',{project:S.projectId});S.shotId=result.shot;S.takeId=null;remember();await load();},
  'copy-shot':async()=>{await flush();const result=await api('/api/shot/add',{project:S.projectId,copy:currentShot(S).id});S.shotId=result.shot;S.takeId=null;remember();await load();toast('镜头已复制，候选与采用状态单独记录。');},
  'select-shot':async el=>{await flush();S.shotId=el.dataset.id;S.takeId=null;S.candidateView='all';S.showRejected=false;remember();render();},
  'edit-shot':async el=>{await flush();S.shotId=el.dataset.id;S.takeId=null;S.candidateView='all';S.showRejected=false;await navigate('studio');},
  'select-take':el=>{S.takeId=el.dataset.id;render();},
  'adopt':async el=>{await flush();await api('/api/adopt',{project:S.projectId,shot:currentShot(S).id,take:el.dataset.id});await load();toast('这一版已采用，后台正在更新粗剪。');},
  'unadopt':async()=>{await flush();await api('/api/adopt',{project:S.projectId,shot:currentShot(S).id,take:null});await load();toast('已撤销采用，候选仍然保留。');},
  'continue':async el=>{
    await flush();const mode=el.dataset.mode,t=currentShot(S).takes.find(t=>t.id===currentShot(S).adopted);
    if(mode==='continue'&&!t?.context_latent){modal('这一版可以固定首帧衔接。','<p>当前采用片段没有完整的动作与声音续接数据。固定首帧会自动取出上一段的末帧图片，用作下一镜起始画面；接下来也可以切到快速抽卡。</p>',button('返回','close-dialog','quiet')+button('下一镜（固定首帧）','continue','primary','data-mode="reframe"'));return;}
    const result=await api('/api/continue',{project:S.projectId,shot:currentShot(S).id,mode});close();S.shotId=result.shot;S.takeId=null;
    const v=result.project.shots.find(v=>v.id===result.shot),r=recipeById(S,v.recipe);
    const quick=S.data.recipes.find(r=>r.id==='h3-draft'&&r.capabilities.sampling_checkpoint);
    if(mode==='continue'&&quick){await api('/api/shot/scheme',{project:S.projectId,shot:v.id,recipe:quick.id});}
    else if(mode==='continue'&&!r?.capabilities.motion_context){const choices=S.data.recipes.filter(r=>r.kind==='video'&&r.capabilities.motion_context),next=choices.find(r=>r.id===t.snapshot.recipe)||choices[0];if(next){await api('/api/shot/scheme',{project:S.projectId,shot:v.id,recipe:next.id});await api('/api/shot/save',{project:S.projectId,shot:v.id,values:{params:compatibleParameters(next,t.snapshot.params||{}),transition:'continue'}});}}
    else if(mode!=='cut'&&!r?.capabilities.first_frame){const choices=S.data.recipes.filter(r=>r.kind==='video'&&r.capabilities.first_frame),target=recipeById(S,t.snapshot.recipe)?.preview_targets?.[t.snapshot.params?.resolution],next=choices.find(r=>r.id===target?.recipe)||choices.find(r=>r.readiness.ready)||choices[0];if(next)await api('/api/shot/scheme',{project:S.projectId,shot:v.id,recipe:next.id});}
    remember();await load();toast(mode==='cut'?'下一镜已准备，起始画面自由设计。':mode==='continue'?'已准备延续动作与声音的下一镜。':'已固定上段末帧。请复核新镜头的参考图及声音。');
  },
  'formalize':async()=>{await flush();const t=currentTake(S);if(t.sampling_checkpoint){await api('/api/shot/second-pass',{project:S.projectId,shot:currentShot(S).id,take:t.id});await load();toast('已准备二采。');return;}const target=recipeById(S,t.snapshot.recipe)?.preview_targets?.[t.snapshot.params?.resolution],choices=S.data.recipes.filter(r=>r.kind==='video'&&r.id!==currentShot(S).recipe);if(!choices.length)throw Error('请先接入其他视频方案。');modal('选择下一次生成方案',`<p>沿用当前候选的种子、提示词与参考图。${target?'根据抽卡规格优先选择成片'+e(target.label)+'；':''}可以选择其他方案，再继续调参数。</p>${field('要使用的方案','formal-recipe',choices.find(r=>r.id===target?.recipe)?.id||choices[0].id,{data:false,options:choices.map(r=>({value:r.id,label:r.name}))})}`,button('返回','close-dialog','quiet')+button('准备这个方案','formalize-apply','primary'));},
  'formalize-apply':async()=>{const t=currentTake(S),id=$('formal-recipe').value,target=recipeById(S,t.snapshot.recipe)?.preview_targets?.[t.snapshot.params?.resolution];await switchScheme(id);const values={seed:t.snapshot.seed??currentShot(S).seed,randomize:false,prompt:t.snapshot.prompt??currentShot(S).prompt,negative:t.snapshot.negative??currentShot(S).negative,references:t.snapshot.references||currentShot(S).references};for(const key of ['first_frame','last_frame','transition','dependency','retake_anchors'])if(Object.hasOwn(t.snapshot,key))values[key]=t.snapshot[key];values.params=S.data.profile==='portable'?{...currentShot(S).params,...Object.fromEntries(['steps','steps_high','duration'].filter(k=>t.snapshot.params?.[k]!=null).map(k=>[k,t.snapshot.params[k]]))}:formalizeParameters(currentShot(S).params,t.snapshot.params,target?.recipe===id?target:null);queueSave(values);await flush();close();render();toast('已准备 '+recipeById(S,id).name+'，沿用选中候选的种子、首末帧与内容，可展开参数再生成。');},
  'sampling-redraft':async()=>{await switchScheme('h3-draft');toast('已取消二采，可修改输入。');},
  'generate':async()=>{
    const project=S.projectId,v=currentShot(S),r=recipeById(S,v.recipe),count=r.capabilities.batch_max>1?Math.min(r.capabilities.batch_max,v.batch_count||1):1;
    await flush();
    await generateFor(project,v.id,count);
  },
  'candidate-view':el=>{S.candidateView=el.dataset.view;S.takeId=null;render();},
  'archive-candidate':async el=>{const project=S.projectId,shot=currentShot(S).id,id=el.dataset.id;await flush();await api('/api/candidate/archive',{project,shot,take:id});if(S.takeId===id)S.takeId=null;await load();toast('已删除，可从候选回收站恢复。');},
  'candidate-trash':()=>{const v=currentShot(S);S.candidateTrash={project:S.projectId,shot:v.id};const values=v.takes.filter(t=>t.archived);modal('候选回收站',values.map(t=>`<div class="trash-shot"><div><strong>版本 ${String(v.takes.indexOf(t)+1).padStart(2,'0')}</strong><small>${t.snapshot.seed!==undefined?seedButton(t.snapshot.seed):e(mediaById(S,t.media)?.title||'视频')}</small></div>${button('恢复','restore-candidate','quiet small',`data-id="${t.id}"`)}</div>`).join('')||'<p>回收站是空的。</p>',button('关闭','close-dialog','quiet'));},
  'restore-candidate':async el=>{const owner=S.candidateTrash;await api('/api/candidate/archive',{...owner,take:el.dataset.id,archived:false});close();S.candidateView='all';S.showRejected=true;await load();toast('候选已恢复。');},
  'toggle-rejected':()=>{S.showRejected=!S.showRejected;if(S.showRejected)S.candidateView='all';S.takeId=null;render();},
  'reject-batch':async el=>{await flush();await api('/api/candidates/reject-batch',{project:S.projectId,shot:currentShot(S).id,batch:el.dataset.id});S.takeId=null;S.showRejected=false;await load();toast('本轮已放弃。可以修改提示词和参数再抽；结果仍可在“查看已放弃”找回。');},
  'cancel-batch':async el=>{await api('/api/jobs/cancel-batch',{project:S.projectId,shot:currentShot(S).id,batch:el.dataset.id});await load();await pollQueue();toast('已停止剩余连抽，完成的候选保留供你挑选。');},
  'preflight':async()=>{await flush();const result=await api('/api/preflight',{project:S.projectId,shot:currentShot(S).id});toast((result.offline?'仅结构检查通过 · 未连接引擎 · ':'输入通过 · ')+result.recipe+(result.actual.width?' · '+result.actual.width+'×'+result.actual.height:'')+(result.actual.steps?' · '+result.actual.steps+'步':'')+(result.actual.duration?' · 约 '+result.actual.duration.toFixed(2)+' 秒':''));},
  'cancel-job':async el=>{await api('/api/jobs/cancel',{job:el.dataset.id});await load();toast('任务已取消。');},
  'dismiss-job':el=>{S.hiddenJobs.add(el.dataset.id);try{localStorage.setItem('yingzuo-hidden-jobs',JSON.stringify([...S.hiddenJobs]));}catch {}S.data.jobs=S.data.jobs.filter(j=>j.status!=='failed'||j.id!==el.dataset.id);render();toast('已收起；刷新后不再显示，详情可在右上角任务队列的历史中查看。');},
  'pick-reference':el=>picker({slot:Number(el.dataset.slot)}),
  'manage-reference':el=>referenceDetail(Number(el.dataset.slot)),
  'save-reference':async()=>{await saveReference();close();await load();toast('图片名称和用途已保存。');},
  'remove-reference':async el=>{const refs=[...currentShot(S).references];refs.splice(Number(el.dataset.slot),1);queueSave({references:refs});await flush();if($('reference-title'))close();render();toast('已移出本镜头，素材库仍保留图片。');},
  'move-reference':async el=>{await saveReference();const refs=[...currentShot(S).references],i=Number(el.dataset.slot),j=i+Number(el.dataset.direction);if(j<0||j>=refs.length)return;[refs[i],refs[j]]=[refs[j],refs[i]];queueSave({references:refs});await flush();await load();referenceDetail(j);toast('图片顺序已调整，请检查提示词中的 Picture 编号。');},
  'replace-reference':async el=>{await saveReference();picker({slot:Number(el.dataset.slot)});},
  'pick-anchor':el=>picker({anchor:el.dataset.anchor,all:el.dataset.anchor!=='first_frame'}),
  'clear-anchor':async el=>{queueSave(anchorValues(currentShot(S),el.dataset.anchor,null));await flush();render();},
  'picker-all':()=>picker({...S.picker,all:true}), 'picker-assets':()=>picker({...S.picker,all:false}),
  'picker-upload':()=>{const context={...S.picker,purpose:'asset'};close();uploadDialog(context);},
  'choose-image':async el=>{const context=S.picker;if(context.image){if(S.imageForm.refs.includes(el.dataset.id))throw Error('这张图片已经在来源参考中。');S.imageForm.refs=placeReferences(S.imageForm.refs,[el.dataset.id],S.imageForm.refs.length,recipeById(S,S.imageForm.recipe).capabilities.references);saveImageDraft(S.imageForm);close();imageForm(S.imageForm.asset,S.imageForm.view,true);return;}if(context.anchor)queueSave(anchorValues(currentShot(S),context.anchor,el.dataset.id));else queueSave({references:placeReferences(currentShot(S).references,[el.dataset.id],context.slot,recipeById(S,currentShot(S).recipe).capabilities.references)});await flush();close();render();},
  'upload-candidate':()=>uploadDialog({purpose:'candidate'}), 'upload-assets':()=>uploadDialog({purpose:'asset'}),
  'new-asset':()=>modal('准备一份新素材',`${field('素材名称','asset-title','',{data:false,attrs:'placeholder="例如：主角 · 工作服"'})}${field('素材类型','asset-type','人物',{data:false,attrs:'list="new-asset-types"'})}<datalist id="new-asset-types">${['人物','场景','道具','服装','其他'].map(v=>`<option value="${v}">`).join('')}</datalist>${field('生图默认正向提示词（可选）','asset-prompt','',{data:false,area:true,attrs:'placeholder="人物身份、外貌、服装，或场景与道具的关键细节…"'})}${field('生图默认负向提示词（可选）','asset-negative','',{data:false,area:true,attrs:'style="min-height:70px"',help:'是否生效取决于生图方案；直接上传图片时可以留空。'})}`,button('取消','close-dialog','quiet')+button('创建素材','create-asset','primary')),
  'create-asset':async()=>{const result=await api('/api/asset/add',{project:S.projectId,title:$('asset-title').value,type:$('asset-type').value,prompt:$('asset-prompt').value,negative:$('asset-negative').value});close();await load();assetDetail(result.asset);},
  'rename-inline':el=>beginRename(el),
  'asset-detail':async el=>{await finishActiveRename();assetDetail(el.dataset.id);}, 'asset-back':async el=>{await finishActiveRename();readImageForm();assetDetail(el.dataset.id);},
  'pick-voice':el=>pickVoice(el.dataset.asset),
  'upload-voice':el=>{close();uploadDialog({purpose:'asset',voice:true,asset:el.dataset.asset});},
  'remove-voice':async el=>{await api('/api/asset/voice',{project:S.projectId,asset:el.dataset.asset,media:null});await load();assetDetail(el.dataset.asset);toast('已移除角色绑定，声音素材仍保留。');},
  'choose-voice':async el=>{const f=S.voicePicker;await api('/api/asset/voice',{project:f.project,asset:f.asset,media:el.dataset.media});await load();assetDetail(f.asset);toast('角色声音已绑定。');},
  'bind-audio':async el=>{const id=$('voice-bind-asset').value;await api('/api/asset/voice',{project:S.projectId,asset:id,media:el.dataset.media});await load();assetDetail(id);toast('角色声音已绑定。');},
  'extract-voice':el=>{const main=$('main-video');voiceExtract(el.dataset.media,el.dataset.asset,main&&el.dataset.media===currentTake(S)?.media?main.currentTime:0);},
  'voice-mark':el=>{$('voice-'+el.dataset.edge).value=$('voice-video').currentTime.toFixed(2);S.voicePreview=false;},
  'voice-preview':async()=>{const start=Number($('voice-start').value),end=Number($('voice-end').value),video=$('voice-video');if(!Number.isFinite(start)||!Number.isFinite(end)||!(start>=0&&end>start&&end<=mediaById(S,S.voiceExtract.media).metadata.duration))throw Error('请填写有效的起止时间。');video.currentTime=start;S.voicePreview=true;await video.play();},
  'save-voice-extract':async()=>{const f=S.voiceExtract,asset=$('voice-target').value;await api('/api/voice/extract',{project:f.project,media:f.media,asset,start:Number($('voice-start').value),end:Number($('voice-end').value),title:$('voice-title').value});close();await load();if(asset&&S.projectId===f.project)assetDetail(asset);toast('声音片段已存入素材库'+(asset?'，并绑定到角色。':'。'));},
  'save-asset':async el=>{await api('/api/asset/save',{project:S.projectId,asset:el.dataset.id,values:{title:$('edit-asset-title').value,type:$('edit-asset-type').value,prompt:$('edit-asset-prompt').value,negative:$('edit-asset-negative').value}});await load();assetDetail(el.dataset.id);toast('素材信息已保存。');},
  'archive-asset':async el=>{await api('/api/asset/archive',{project:S.projectId,asset:el.dataset.id});await load();toast('素材已移到回收站，可随时恢复；已有镜头保留原图。');},
  'restore-asset':async el=>{await api('/api/asset/archive',{project:S.projectId,asset:el.dataset.id,archived:false});await load();toast('素材已恢复。');},
  'toggle-trash':()=>{S.assetTrash=!S.assetTrash;S.assetFilter='全部';render();},
  'archive-media':async el=>{await api('/api/media/archive',{project:S.projectId,media:el.dataset.id});if(el.dataset.removeSlot!==undefined){const refs=[...currentShot(S).references];refs.splice(Number(el.dataset.removeSlot),1);queueSave({references:refs});await flush();}close();await load();if(el.dataset.returnAsset)assetDetail(el.dataset.returnAsset);toast('图片已移到回收站，其他镜头和生成记录仍保留原图。');},
  'restore-media':async el=>{await api('/api/media/archive',{project:S.projectId,media:el.dataset.id,archived:false});await load();toast('素材文件已恢复。');},
  'preview-media':el=>{const m=mediaById(S,el.dataset.id);modal(e(m.title),`<img class="reference-preview full-preview" src="${m.url}" alt="${e(m.title)}">`,button('返回素材','asset-back','primary',`data-id="${el.dataset.returnAsset}"`),true);},
  'upload-view':el=>{close();uploadDialog({purpose:'asset',asset:el.dataset.id,view:el.dataset.view});},
  'adopt-asset':async el=>{await api('/api/asset/adopt',{project:S.projectId,asset:el.dataset.asset,candidate:el.dataset.id,view:el.dataset.view});await load();assetDetail(el.dataset.asset);toast('这张参考图已采用。');},
  'filter-assets':el=>{S.assetFilter=el.dataset.filter;render();},
  'use-asset':async el=>{const v=currentShot(S);if(!v)throw Error('请先在镜头制作页新建一个镜头。');const r=recipeById(S,v.recipe);if(!v.references.includes(el.dataset.media)){queueSave({references:placeReferences(v.references,[el.dataset.media],v.references.length,r.capabilities.references||0)});await flush();}close();await navigate('studio');toast('图片已加入“'+v.title+'” · Picture '+(v.references.indexOf(el.dataset.media)+1)+'。');},
  'use-video':async el=>{await api('/api/candidate/from-media',{project:S.projectId,shot:currentShot(S).id,media:el.dataset.media});await navigate('studio');await load();},
  'image-form':el=>imageForm(el.dataset.id,el.dataset.view),
  'image-use-defaults':()=>{readImageForm();const f=S.imageForm,a=S.data.project.assets.find(a=>a.id===f.asset);f.prompt=[a.prompt,f.layoutGuide||viewGuides[f.view]||viewGuides.default].filter(Boolean).join('\n');f.negative=a.negative||'';saveImageDraft(f);imageForm(f.asset,f.view,true);toast('已重新带入素材默认提示词，可以继续修改本次生图内容。');},
  'image-add-ref':()=>{readImageForm();picker({image:true});},
  'image-remove-ref':el=>{readImageForm();S.imageForm.refs=S.imageForm.refs.filter(id=>id!==el.dataset.id);saveImageDraft(S.imageForm);imageForm(S.imageForm.asset,S.imageForm.view,true);},
  'apply-image-layout':()=>{readImageForm();const f=S.imageForm;let guide=viewGuides[f.layout]||viewGuides.default;if(f.headless&&['composite','front','side','back'].includes(f.layout))guide+=' 三视图从颈部自然裁切，头部在画面外，衣服、双腿与鞋子完整；高清人像特写保留完整头部，不表现解剖缺失。';if(f.layoutGuide)f.prompt=f.prompt.replace(f.layoutGuide,'').trim();f.prompt=[f.prompt,guide].filter(Boolean).join('\n');f.layoutGuide=guide;if(f.layout==='composite')Object.assign(f.params,{width:1536,height:1024});saveImageDraft(f);imageForm(f.asset,f.view,true);},
  'image-preflight':async()=>{readImageForm();const f=S.imageForm;const result=await api('/api/preflight',{project:S.projectId,settings:{recipe:f.recipe,prompt:f.prompt,negative:f.negative,params:f.params,seed:f.seed,randomize:f.randomize,references:f.refs,transition:'cut'}});toast((result.offline?'生图仅结构检查通过 · ':'生图输入通过 · ')+result.recipe+' · '+result.actual.width+'×'+result.actual.height);},
  'image-generate':async()=>{readImageForm();const f=S.imageForm;await api('/api/generate',{project:S.projectId,asset:f.asset,view:f.view,request_key:crypto.randomUUID(),settings:{recipe:f.recipe,prompt:f.prompt,negative:f.negative,params:f.params,seed:f.seed,randomize:f.randomize,references:f.refs,transition:'cut'}});close();await load();assetDetail(f.asset);toast('已提交一张参考图候选；完成后会显示在这里。');},
  'preview':async()=>{const job=await api('/api/export',{project:S.projectId,mode:'preview'});if(job.status==='done'){S.previewId=job.result.media;render();toast('当前粗剪已是最新。');}else{await load();toast('正在更新整片预览。');}},
  'seam':async el=>{const job=await api('/api/export',{project:S.projectId,mode:'preview',seam:el.dataset.id});if(job.status==='done'){S.previewId=job.result.media;render();}else{S.waitingPreview=job.id;await load();toast('正在准备这个接缝的预览。');}},
  'move-shot':async el=>moveShot(el.dataset.id,Number(el.dataset.direction)),
  'final-export':async()=>{const value=$('export-size').value;await api('/api/export',{project:S.projectId,mode:'final',size:value==='native'?null:value.split('x').map(Number),request_key:crypto.randomUUID()});await load();toast('正在导出正式成片，可以继续使用工作台。');},
  'play-export':el=>{S.previewId=el.dataset.id;render();},
  'download-media':el=>{const link=document.createElement('a');link.href=url(S,el.dataset.id)+'?download=1';link.click();},
  'project-export':async()=>download(await api('/api/project/export?project='+S.projectId),S.data.project.title+'-制作资料.json'),
  'script':()=>modal('剧本与作品说明',`${field('作品名称','script-title',S.data.project.title,{data:false,attrs:'maxlength="100"'})}${field('作品说明','script-description',S.data.project.description,{data:false,area:true,attrs:'style="min-height:70px"'})}${field('剧本','script-text',S.data.project.script,{data:false,area:true,attrs:'style="min-height:300px" placeholder="粘贴 AI 写好的剧本…"'})}`,button('取消','close-dialog','quiet')+button('保存剧本','script-save','primary'),true),
  'script-save':async()=>{await api('/api/project/save',{project:S.projectId,title:$('script-title').value,script:$('script-text').value,description:$('script-description').value});close();await load();toast('作品名称与剧本已保存。');},
  'import':()=>importModal(), 'production-template':async()=>download(await api('/api/production-template'),'视频制作包示例.json'),
  'ai-instructions':async()=>{const specs=S.data.recipes.filter(r=>r.kind==='video').map(r=>({id:r.id,name:r.name,fields:r.fields,capabilities:r.capabilities}));const text=`请为我制作视频剧本和镜头提示词，并只输出一个合法 JSON 制作包。格式：${JSON.stringify(await api('/api/production-template'))}\n当前视频方案与实际限制：${JSON.stringify(specs)}\n要求：镜头时长按叙事与所选方案决定。每个镜头的 prompt 写完整画面、动作、机位与声音要求；notes 写入衔接意图，references 列出实际需要的素材名称与用途。人物一般只用一张参考图，普通照片即可。可选用同一张组合图包含高清人像特写和正面、侧面、背面三视图；四个部分同在一张图中，只占一个参考槽，三视图保留头部或从颈部裁切均可，不强制另做四张图。生图正向与负向分开，根据具体方案能力使用。H3 视频关键排除要求编入正向。当前镜头已有实际参考图时，请使用“让 AI 写提示词”交接真实图片与 Picture 编号。无需替我提交生成任务。`;await navigator.clipboard.writeText(text);toast('要求已复制，把它发给 AI 即可。');},
  'import-file':()=>{S.jsonPurpose='production';$('json-input').click();},
  'import-submit':async()=>{let value;try{value=JSON.parse($('production-json').value);}catch{throw Error('制作包不是合法 JSON。请让 AI 输出完整 JSON，或选择文件导入。');}const result=await api('/api/import',{project:S.projectId,package:value});close();S.shotId=result.shot;S.takeId=null;await navigate('studio');await load();toast('镜头与素材定义已导入。');},
  'filter-schemes':el=>{S.schemeFilter=el.dataset.filter;render();},
  'scheme-detail':el=>{const r=recipeById(S,el.dataset.id);modal(e(r.name),`<p>${e(r.description)}</p><div class="guide-card"><div><strong>版本 ${e(r.version)} · ${S.data.engine.offline?'离线审阅':r.readiness.ready?'依赖就绪':'尚未就绪'}</strong><p>${r.output?`${r.output.width} × ${r.output.height} · ${e(r.output.method||'')}`:'图片尺寸可在生成时设置。'}</p></div></div><p>参考图：${r.capabilities.references||0} 张<br>首帧 / 尾帧：${r.capabilities.first_frame?'支持':'无'} / ${r.capabilities.last_frame?'支持':'无'}<br>连续声画续接：${r.capabilities.motion_context?'支持，须匹配上段格式':'无'}<br>独立负向引导：${r.capabilities.negative?'支持':'当前默认配置不提供有效独立引导'}</p>${!S.data.engine.offline&&(r.readiness.missing_models.length||r.readiness.missing_nodes.length)?`<div class="notice-inline">缺少：${e([...r.readiness.missing_models,...r.readiness.missing_nodes].join('、'))}</div>`:''}<p>${e(r.verification||'新导入方案，需要实际生成与审阅验证。')}</p>`,button('关闭','close-dialog','primary'));},
  'install-scheme':()=>modal('导入新的生成方案',`<p>接入包包含工作流、参数映射和能力声明。安装后制作界面会按声明显示参数；同一版本不会被覆盖。</p>${field('生成方案 JSON','scheme-json','',{data:false,area:true,attrs:'class="scheme-json" placeholder="video-workbench.recipe/1 格式接入包"'})}<div class="plain-row">${button('选择方案文件','scheme-file','quiet small')}${button('下载接入包示例','scheme-template','quiet small')}</div>`,button('取消','close-dialog','quiet')+button('安装这个版本','scheme-install','primary')),
  'scheme-file':()=>{S.jsonPurpose='scheme';$('json-input').click();},
  'scheme-template':async()=>download(await api('/api/scheme-template'),'生成方案接入包示例.json'),
  'scheme-install':async()=>{let value;try{value=JSON.parse($('scheme-json').value);}catch{throw Error('请填写合法的生成方案 JSON。');}await api('/api/schemes/install',{package:value});close();await load();toast('新方案版本已安装。');}
};
actions['scheme-defaults']=async el=>{const card=el.closest('[data-scheme]'),values={};card.querySelectorAll('[data-field^="schemeparam:"]').forEach(x=>values[x.dataset.field.split(':').at(-1)]=x.type==='checkbox'?x.checked:x.type==='number'?Number(x.value):x.value);await api('/api/schemes/defaults',{id:card.dataset.scheme,values});await load();toast('方案默认参数已保存；镜头中已经填写的参数保持原值。');};
actions['scheme-reset']=async el=>{await api('/api/schemes/defaults',{id:el.closest('[data-scheme]').dataset.scheme,values:null});await load();toast('已恢复当前版本的内置默认值。');};
actions['scheme-version']=el=>{const r=recipeById(S,el.dataset.id);modal('切换生成方案版本',`<p>切换只影响后续任务。已经生成的候选保留原版本与参数。</p>${field('使用版本','scheme-version',r.version,{data:false,options:r.versions.map(v=>({value:v,label:v}))})}`,button('取消','close-dialog','quiet')+button('使用这个版本','scheme-activate','primary',`data-id="${r.id}"`));};
actions['scheme-activate']=async el=>{await api('/api/schemes/activate',{id:el.dataset.id,version:$('scheme-version').value});close();await load();toast('方案版本已切换，已有候选保持原记录。');};

actions['copy-seed']=async el=>{const value=el.dataset.seedInput?document.querySelector(el.dataset.seedInput).value:el.dataset.seed;await navigator.clipboard.writeText(String(value));toast('已复制种子 '+value);};

document.addEventListener('click',async event=>{
  const seedInput=event.target.closest('input[data-field="seed"],#image-seed');
  if(seedInput){try{await navigator.clipboard.writeText(seedInput.value);toast('已复制种子 '+seedInput.value);}catch(error){toast('复制失败：'+error.message,true);}return;}
  if(!event.target.closest('.queue-widget'))closeQueue();
  const el=event.target.closest('[data-action]');if(!el||el.disabled)return;const fn=actions[el.dataset.action];if(!fn)return;
  try{if(!['navigate','select-take','filter-assets','filter-schemes'].includes(el.dataset.action))el.disabled=true;await fn(el);}
  catch(error){toast(error.message,true);}finally{if(el.isConnected)el.disabled=false;}
});
document.addEventListener('input',event=>{
  const el=event.target;
  if(el.id==='asset-search'){const position=el.selectionStart;S.assetSearch=el.value;render();$('asset-search').focus();$('asset-search').setSelectionRange(position,position);return;}
  if(el.id==='picker-search'){const position=el.selectionStart;picker({...S.picker,query:el.value});$('picker-search').focus();$('picker-search').setSelectionRange(position,position);return;}
  if(el.id==='ai-request')queueSave({ai_request:el.value});
  if(el.id?.startsWith('ai-role-'))queueSave({reference_roles:{...currentShot(S).reference_roles,[el.id.slice(8)]:el.value}});
  if(el.id==='ai-reply')try{localStorage.setItem('yingzuo-ai-reply/'+S.projectId+'/'+currentShot(S).id,el.value);}catch {}
  if(el.closest('dialog')){readImageForm();return;}const name=el.dataset.field;if(!name)return;
  if(name==='recipe')return;
  if(name==='batch_count'){queueSave({batch_count:Number(el.value)});return;}
  if(name.startsWith('schemeparam:'))return;
  if(name.startsWith('param:'))queueSave({params:{...currentShot(S).params,[name.slice(6)]:el.type==='checkbox'?el.checked:el.type==='number'?Number(el.value):el.value}});
  else queueSave({[name]:el.type==='checkbox'?el.checked:el.type==='number'?Number(el.value):el.value});
});
document.addEventListener('change',async event=>{
  const el=event.target;
  try{
    if(el.id==='voice-source'){voiceExtract(el.value,$('voice-target').value);return;}
    if(el.dataset.projectSwitch!==undefined){await openProject(el.value,S.page);return;}
    if(el.dataset.field==='recipe'&&!el.closest('dialog')){const r=recipeById(S,el.value),result=await switchScheme(r.id);toast('已切换到 '+r.name+'；各方案的参数会分别记住。'+(result.adjusted.length?'不适用的 '+result.adjusted.join('、')+' 已使用方案默认值。':''));}
    if(el.dataset.field==='param:resolution'){await flush();render();}
    if(el.dataset.field==='batch_count'){await flush();render();}
    if(el.id==='image-recipe'){readImageForm();const f=S.imageForm,old=recipeById(S,f.recipe),r=recipeById(S,el.value);f.profiles||={};f.profiles[f.recipe]=compatibleParameters(old,f.params);f.recipe=r.id;f.params=compatibleParameters(r,f.profiles[r.id]||f.params);const refs=[...f.refs,...f.refReserve||[]];f.refs=refs.slice(0,r.capabilities.references||0);f.refReserve=refs.slice(r.capabilities.references||0);saveImageDraft(f);imageForm(f.asset,f.view,true);}
    if(el.dataset.useShot!==undefined){await flush();S.shotId=el.value;S.takeId=null;S.candidateView='all';S.showRejected=false;remember();render();}
    if(el.id==='export-size'){S.exportSize=el.value;localStorage.setItem('yingzuo-export-size',el.value);}
    if(el.dataset.trimShot){await api('/api/shot/save',{project:S.projectId,shot:el.dataset.trimShot,values:{[el.dataset.trimKey]:Number(el.value)}});await api('/api/export',{project:S.projectId,mode:'preview'});await load();toast('裁切已保存，粗剪正在更新。');}
  }catch(error){toast(error.message,true);}
});
$('upload-input').addEventListener('change',async event=>{try{await uploadFiles([...event.target.files],S.upload||{purpose:'asset'});}catch(error){toast(error.message,true);}event.target.value='';});
$('json-input').addEventListener('change',async event=>{try{const file=event.target.files[0];if(file){const text=await file.text();JSON.parse(text);$(S.jsonPurpose==='scheme'?'scheme-json':'production-json').value=text;}}catch(error){toast('文件内容不是合法 JSON。',true);}event.target.value='';});
document.addEventListener('dragstart',event=>{const row=event.target.closest('[data-timeline-shot]');if(row){dragged=row.dataset.timelineShot;row.classList.add('dragging');event.dataTransfer.effectAllowed='move';event.dataTransfer.setData('text/plain',dragged);}});
document.addEventListener('dragend',()=>{dragged=null;document.querySelectorAll('.dragging,.drop-active').forEach(x=>x.classList.remove('dragging','drop-active'));});
document.addEventListener('dragover',event=>{if(dragged||[...event.dataTransfer.types].includes('Files')){event.preventDefault();const el=event.target.closest('.ref,.anchor[data-anchor],.asset-drop,[data-timeline-shot],.viewer');if(el)el.classList.add('drop-active');}});
document.addEventListener('dragleave',event=>event.target.closest('.drop-active')?.classList.remove('drop-active'));
document.addEventListener('drop',async event=>{
  event.preventDefault();document.querySelectorAll('.drop-active').forEach(el=>el.classList.remove('drop-active'));
  try{if(dragged){const row=event.target.closest('[data-timeline-shot]');if(row&&row.dataset.timelineShot!==dragged){const keys=S.data.project.shots.map(s=>s.id);keys.splice(keys.indexOf(dragged),1);keys.splice(keys.indexOf(row.dataset.timelineShot),0,dragged);await api('/api/shot/order',{project:S.projectId,order:keys});await api('/api/export',{project:S.projectId,mode:'preview'});await load();}dragged=null;return;}
    const files=[...event.dataTransfer.files];if(!files.length)return;const ref=event.target.closest('.ref'),anchor=event.target.closest('.anchor[data-anchor]');await uploadFiles(files,ref?{purpose:'asset',slot:Number(ref.dataset.slot)}:anchor?{purpose:'asset',anchor:anchor.dataset.anchor}:event.target.closest('.viewer')?{purpose:'candidate'}:{purpose:'asset'});
  }catch(error){toast(error.message,true);}
});
document.addEventListener('toggle',event=>{const el=event.target;if(!el.dataset.detail)return;detailsState.set(el.dataset.detail,el.open);try{localStorage.setItem('yingzuo-folds',JSON.stringify([...detailsState]));}catch {}if(el.dataset.detail==='shot-parameters'&&el.querySelector('summary span'))el.querySelector('summary span').textContent=parameterSummary(recipeById(S,currentShot(S).recipe),currentShot(S).params);},true);
document.addEventListener('keydown',event=>{if(!event.target.matches('[data-inline-rename]'))return;if(event.key==='Escape'){event.preventDefault();event.stopPropagation();finishRename(event.target,true).catch(error=>toast(error.message,true));}if(event.key==='Enter'){event.preventDefault();finishRename(event.target).catch(error=>toast(error.message,true));}});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!$('queue-panel').hidden){closeQueue();$('connection').focus();}});
document.addEventListener('focusout',event=>{if(event.target.matches('[data-inline-rename]'))finishRename(event.target).catch(error=>toast(error.message,true));setTimeout(()=>{if(!typing()&&!S.renaming&&!watching()&&!$('dialog').open&&!edits.pending)load(false);},180);});
$('dialog').addEventListener('click',event=>{if(event.target===$('dialog'))close();});
$('dialog').addEventListener('cancel',()=>readImageForm());
window.addEventListener('hashchange',()=>{const next=location.hash.slice(1);if(next&&next!==S.page)navigate(next).catch(error=>{location.hash=S.page;toast(error.message,true);});});
window.addEventListener('beforeunload',event=>{if(edits.pending){event.preventDefault();event.returnValue='';}});
await load();
await pollQueue();
if(edits.pending){toast('已恢复上次未保存的镜头草稿。');flush().catch(error=>toast('草稿仍保留在本机，保存未完成。'+error.message,true));}
setInterval(async()=>{await load(false);if(S.waitingPreview){const j=S.data.jobs.find(j=>j.id===S.waitingPreview);if(j?.status==='done'){S.previewId=j.result.media;S.waitingPreview=null;if(!typing()&&!watching()&&!$('dialog').open)render();}}},3000);
setInterval(()=>{if(Date.now()-queueLast>($('queue-panel').hidden?2600:850))pollQueue();},1000);
