import {retakeNeighbors,characterVoices,isCharacter} from './editing.js';
export const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const paths = {
  projects:'M3 7h7l2 2h9v11H3z M3 7V4h7l2 3', assets:'M3 4h18v16H3z M3 16l5-5 4 4 3-3 6 6 M16 8h.01',
  studio:'M3 5h13v14H3z M16 10l5-3v10l-5-3', timeline:'M3 7h18 M3 17h18 M6 4v6 M12 14v6 M17 4v6',
  export:'M12 3v12 M7 10l5 5 5-5 M4 15v6h16v-6', schemes:'M4 4h6v6H4z M14 4h6v6h-6z M4 14h6v6H4z M14 14h6v6h-6z',
  play:'M8 5l11 7-11 7z', plus:'M12 4v16 M4 12h16', upload:'M12 17V3 M7 8l5-5 5 5 M4 16v5h16v-5',
  check:'M4 12l5 5L20 6', help:'M9 8a3 3 0 0 1 6 0c0 2-3 2-3 5 M12 17h.01 M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20',
  arrow:'M5 12h14 M14 7l5 5-5 5', film:'M4 3h16v18H4z M4 8h16 M4 16h16 M8 3v5 M16 3v5 M8 16v5 M16 16v5',
  settings:'M4 6h16 M4 12h16 M4 18h16 M8 3v6 M16 9v6 M10 15v6', eye:'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12 M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6'
};
export const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[name] || paths.film}"/></svg>`;
export const button = (label, action, cls='', attrs='') => `<button class="button ${cls}" data-action="${action}" ${attrs}>${label}</button>`;
export const seedButton = (value,cls='') => value==null?'':button('种子 '+escape(value),'copy-seed','seed-copy '+cls,`data-seed="${escape(value)}" title="点击复制种子" aria-label="复制种子 ${escape(value)}"`);
export function pickerImages(s,context) {
  const assets=s.data.project.assets,active=new Set(assets.filter(a=>!a.archived).flatMap(a=>[...Object.values(a.views),...a.candidates.map(c=>c.media)])),deleted=new Set(assets.filter(a=>a.archived).flatMap(a=>[...Object.values(a.views),...a.candidates.map(c=>c.media)]));
  let previousFrame;
  if(context.anchor==='first_frame') {
    const shots=s.data.project.shots,index=shots.findIndex(v=>v.id===s.shotId),previous=shots.slice(0,index).reverse().find(v=>v.first_frame||v.takes.some(t=>!t.archived&&!t.rejected));
    const take=previous?.takes.find(t=>t.id===previous.adopted)||previous?.takes.filter(t=>!t.archived&&!t.rejected).at(-1);
    previousFrame=previous?.first_frame||mediaById(s,take?.media)?.metadata.first;
  }
  const query=(context.query||'').toLowerCase();
  return s.data.media.filter(m=>m.kind==='image'&&!m.metadata.archived&&(context.anchor==='first_frame'?(active.has(m.id)||m.id===previousFrame):(active.has(m.id)||context.all&&!deleted.has(m.id)))&&(!query||m.title.toLowerCase().includes(query))).map(m=>m.id===previousFrame?{...m,title:'上一段首帧 · '+m.title}:m).sort((a,b)=>(b.id===previousFrame)-(a.id===previousFrame));
}
export const pages = [['projects','我的作品'],['assets','素材库'],['studio','镜头制作'],['timeline','剪辑与审阅'],['export','成片导出'],['schemes','生成方案']];
export const nav = page => pages.map(([key,label]) => `<button class="nav-item ${page===key?'active':''}" data-action="navigate" data-page="${key}" ${page===key?'aria-current="page"':''}>${icon(key)}${label}</button>`).join('');
export const mediaById = (s,id) => s.data.media.find(m=>m.id===id);
export const currentShot = s => s.data.project?.shots.find(v=>v.id===s.shotId) || s.data.project?.shots[0];
export const latestBatch = (s,v=currentShot(s)) => s.data.jobs.find(j=>j.shot===v?.id&&j.kind==='generation')?.batch;
export const visibleTakes = (s,v=currentShot(s)) => {const batch=latestBatch(s,v);return (v?.takes||[]).filter(t=>!t.archived&&(s.candidateView==='all'||!batch||t.snapshot?.batch?.id===batch.id)&&(s.showRejected||!t.rejected));};
export const currentTake = s => {const v=currentShot(s),values=visibleTakes(s,v);return values.find(t=>t.id===s.takeId) || values.find(t=>t.id===v.adopted) || values.at(-1) || v?.takes.find(t=>t.id===v.adopted&&!t.rejected&&!t.archived);};
export const recipeById = (s,id) => s.data.recipes.find(r=>r.id===id);
export const url = (s,id) => mediaById(s,id)?.url || '';
export const assetMediaId = (s,a,includeArchived=false) => [...new Set([a.views.default,a.views.portrait,...Object.values(a.views),...a.candidates.map(c=>c.media).reverse()])].find(id=>id&&mediaById(s,id)&&(includeArchived||!mediaById(s,id).metadata.archived));
export const editableName = (name,kind,id) => `<span class="inline-name">${button(escape(name)+' <span aria-hidden="true">✎</span>','rename-inline','editable-name',`data-kind="${kind}" data-id="${id}" aria-label="重命名 ${escape(name)}" title="点击名称直接修改"`)}</span>`;
export const time = value => value ? new Date(value).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}) : '';
export const seconds = value => `${Number(value||0).toFixed(2)} 秒`;
export const audioPlayer = m => `<audio class="voice-player" controls preload="metadata" src="${m.url}" aria-label="试听 ${escape(m.title)}"></audio>`;
const pill = (text,cls='') => `<span class="pill ${cls}">${escape(text)}</span>`;
const empty = (title,description,actions='',type='film') => `<div class="empty">${icon(type)}<h3>${title}</h3><p>${description}</p>${actions}</div>`;
export function field(label,id,value,{type='text',help='',options=null,attrs='',area=false,data=true}={}) {
  const identity=`id="${id}" aria-labelledby="${id}-label" ${help?`aria-describedby="${id}-help"`:''} ${data?`data-field="${id}"`:''}`;
  const input=area?`<textarea ${identity} ${attrs}>${escape(value)}</textarea>`:options?`<select ${identity}>${options.map(o=>`<option value="${escape(o.value)}" ${o.value===value?'selected':''}>${escape(o.label)}</option>`).join('')}</select>`:`<input ${identity} type="${type}" value="${escape(value)}" ${attrs}>`;
  return `<label class="field" for="${id}"><span class="field-label" id="${id}-label">${label}</span>${input}${help?`<span class="field-hint" id="${id}-help">${help}</span>`:''}</label>`;
}
export function recipeFields(spec,params={},prefix='param:') {
  const markup = f=>f.type==='boolean'?`<label class="checkbox-row"><input type="checkbox" data-field="${prefix+f.id}" ${params[f.id]??f.default?'checked':''}>${escape(f.label)}</label>${f.help?`<p class="field-hint">${escape(f.help)}</p>`:''}`:
    field(escape(f.label),prefix+f.id,params[f.id]??f.default,{type:f.type==='number'?'number':'text',options:f.options,
      help:escape(f.help||''),attrs:f.type==='number'?[['min',f.min],['max',f.max],['step',f.step??1]].filter(([,v])=>v!==undefined).map(([k,v])=>`${k}="${escape(v)}"`).join(' '):''});
  const regular=(spec.fields||[]).filter(f=>!f.advanced),advanced=(spec.fields||[]).filter(f=>f.advanced);
  return regular.map(markup).join('')+(advanced.length?`<details class="details" data-detail="${prefix}advanced"><summary>更多生成参数</summary><div style="margin-top:16px">${advanced.map(markup).join('')}</div></details>`:'');
}
export const outputSize = (r,params={})=>r.resolutions?.[params.resolution||r.fields.find(f=>f.id==='resolution')?.default]||r.output;
export function parameterSummary(r,params={}) {
  const values=Object.fromEntries((r.fields||[]).map(f=>[f.id,params[f.id]??f.default])),size=outputSize(r,params),parts=[];
  const target=r.preview_targets?.[values.resolution];
  if(size)parts.push(`${size.width} × ${size.height}${target?'（成片'+target.label+'）':''}`);
  if(r.adapter==='astra'&&r.mode!=='draft')parts.push(`一采 ${values.steps} 步 + 二采 ${values.steps_high} 步`);
  else if(values.steps!==undefined)parts.push(`${values.steps} 步`);
  if(values.steps_low!==undefined&&values.steps_high!==undefined)parts.push(`1采 ${values.steps_low} / 2采 ${values.steps_high} 步`);
  if(values.duration!==undefined)parts.push(`${values.duration} 秒`);
  return parts.join(' · ');
}
function projectSwitcher(s) {return `<select class="project-switch" aria-label="当前作品" data-project-switch>${s.data.projects.map(p=>`<option value="${p.id}" ${p.id===s.projectId?'selected':''}>${escape(p.title)}</option>`).join('')}</select>`;}
function head(s,title,description,actions='') {return `<div class="page-head"><div><h1>${title}</h1></div><div class="head-actions">${s.data.project?projectSwitcher(s):''}${actions}</div></div>`;}
export function projects(s) {
  return `${head(s,'我的作品','','')}
  ${s.data.profile==='portable'?`<section class="intro-panel">
    ${s.data.demo?`<video controls playsinline preload="auto" muted src="/api/demo#t=0.4" aria-label="晨铃 · 代码示例"></video>`:''}
    <div><small>映作　/　从第一镜开始</small>
    <h2>${s.data.demo?'晨铃':'试拍一镜'}</h2>
    <p>${s.data.demo?'这段 6.83 秒的短片由代码绘制。打开后期台，改一句字幕，直接导出。':'新建作品导入已有视频，或使用一张原创镜头卡开始。'}</p>
    <div class="plain-row">${s.data.demo?`<a class="button primary" target="_blank" rel="noopener" href="http://127.0.0.1:${s.data.editor_port}/?project=morning-bell">剪辑《晨铃》 ↗</a>`:''}${button('打开 H3 试拍卡','open-pilot','quiet')}</div>
    <p class="pilot-tip">${s.data.engine.offline?'剪辑与镜头卡可以离线使用。模型实拍需先连接生成引擎。':'试拍卡包含分秒动作和声音要求，点击生成才会使用显卡。'}</p></div></section>`:''}
  ${s.data.projects.length?`<div class="project-grid">${s.data.projects.map((p,i)=>`<button class="project-card" data-action="open-project" data-id="${p.id}"><div class="project-cover ${i%2?'alt':''}"><span>${String(i+1).padStart(2,'0')}</span>${p.example?'<em>操作示例</em>':''}</div><div class="project-card-body"><h3>${escape(p.title)}</h3><p>${p.shots} 个镜头 · ${p.adopted} 段已采用 · ${p.assets} 份素材</p><div class="project-card-foot"><span>更新于 ${time(p.updated)}</span><span>继续制作 ↗</span></div></div></button>`).join('')}</div>`:
  empty('还没有作品。','新建作品开始制作。',button('＋ 新建作品','new-project','primary'))}`;
}
function refSlots(s,value,spec) {
  const cap=spec.capabilities.references||0;
  if(!cap)return '';
  return `<div class="references-box field"><div class="reference-title"><span>参考图片</span><small>${value.references.length} / ${cap} · 按顺序编号</small></div><div class="ref-grid">${Array.from({length:cap},(_,i)=>{
    const image=mediaById(s,value.references[i]);return `<div class="ref ${image?'selected':''}" data-slot="${i}"><button class="ref-picture" data-action="${image?'manage-reference':'pick-reference'}" data-slot="${i}" aria-label="${image?'管理 Picture '+(i+1)+' · '+escape(image.title):'选择空槽 '+(i+1)}" title="${image?escape(image.title):'选择或拖入图片'}">${image?`<img src="${image.url}" alt="${escape(image.title)}">`:'<span class="ref-empty">＋</span>'}<span class="ref-label">${image?'Picture '+(i+1):'空槽 '+(i+1)}</span></button>${image?`<button class="ref-remove" data-action="remove-reference" data-slot="${i}" aria-label="移除 Picture ${i+1}" title="仅移出本镜头">×</button>`:''}</div>`;
  }).join('')}</div></div>`;
}
export function viewer(s,mediaId,tag='候选预览') {
  const m=mediaById(s,mediaId);
  return `<div class="viewer">${m?`<span class="viewer-tag">${escape(tag)}</span><video id="main-video" controls playsinline preload="metadata" ${m.metadata.thumbnail?`poster="${url(s,m.metadata.thumbnail)}"`:''} src="${m.url}"></video>`:`<div class="viewer-placeholder">${icon('play')}<h3>暂无视频</h3></div>`}</div>`;
}
function candidates(s,v) {
  const chosen=currentTake(s),batch=latestBatch(s,v),values=visibleTakes(s,v),related=batch?s.data.jobs.filter(j=>j.batch?.id===batch.id):[],active=related.some(j=>!['done','failed','cancelled'].includes(j.status)),completed=related.filter(j=>j.status==='done').length,rejected=v.takes.filter(t=>t.rejected&&!t.archived).length,archived=v.takes.filter(t=>t.archived).length;
  return `<div class="section-subhead"><h3>候选版本 <span class="count">${values.length}</span></h3>${archived?button('候选回收站（'+archived+'）','candidate-trash','quiet small'):''}</div>${batch||rejected?`<div class="batch-review">${batch?`<div><strong>本轮 ${batch.count} 抽 · 已完成 ${completed} / ${batch.count}</strong></div>`:''}<div class="plain-row">${batch?`${button('本轮候选','candidate-view',s.candidateView==='all'?'quiet small':'small', 'data-view="latest"')}${button('全部候选','candidate-view',s.candidateView==='all'?'small':'quiet small','data-view="all"')}${active?button('停止剩余连抽','cancel-batch','quiet small',`data-id="${batch.id}"`):button('本轮都不要','reject-batch','quiet small',`data-id="${batch.id}" ${!v.takes.some(t=>t.snapshot?.batch?.id===batch.id&&!t.rejected&&!t.archived)?'disabled':''}`)}`:''}${rejected?button(s.showRejected?'隐藏已放弃':'查看已放弃（'+rejected+'）','toggle-rejected','quiet small'):''}</div></div>`:''}<div class="candidate-row ${batch&&s.candidateView!=='all'?'batch-candidate-row':''}">${values.map(t=>{
    const i=v.takes.indexOf(t),m=mediaById(s,t.media);return `<div class="candidate-item"><button class="candidate ${t.id===chosen?.id?'active':''} ${t.id===v.adopted?'adopted':''} ${t.rejected?'rejected':''}" data-action="select-take" data-id="${t.id}" aria-label="候选 ${i+1}${t.snapshot.seed!==undefined?' · 种子 '+t.snapshot.seed:''}"><img src="${url(s,m?.metadata.thumbnail||m?.metadata.first)}" alt="候选 ${i+1}"><span class="candidate-info"><span>${t.snapshot.batch?'第 '+t.snapshot.batch.index+' / '+t.snapshot.batch.count+' 抽':'版本 '+String(i+1).padStart(2,'0')}</span><span>${t.rejected?'已放弃':t.source==='generated'?'生成':'导入'}</span></span></button>${seedButton(t.snapshot.seed,'candidate-seed')}${button('删除','archive-candidate','candidate-delete quiet small',`data-id="${t.id}" aria-label="删除候选 ${i+1}" ${!s.data.candidate_archive?'disabled title="请重启工作台网站以启用删除"':t.id===v.adopted||t.id===v.resume_sampling?.take?'disabled title="请先撤销采用或取消二采"':''}`)}</div>`;
  }).join('')}${batch&&s.candidateView!=='all'?'':`<button class="upload-take" data-action="upload-candidate">${icon('upload')}导入已有视频</button>`}</div>${batch&&s.candidateView!=='all'?button('导入已有视频','upload-candidate','quiet small','style="margin-top:10px"'):''}`;
}
function strip(s) {
  return `<div class="shot-strip">${s.data.project.shots.map((v,i)=>`<button class="shot-card ${v.id===currentShot(s)?.id?'active':''}" data-action="select-shot" data-id="${v.id}"><span class="shot-card-head"><span>SHOT ${String(i+1).padStart(2,'0')}</span><span>${v.stale?'待复核':v.adopted?'✓ 已采用':v.takes.some(t=>!t.rejected&&!t.archived)?'待挑选':'待生成'}</span></span><strong>${escape(v.title)}</strong></button>`).join('')}<button class="shot-add" data-action="new-shot">＋<br>新镜头</button></div>`;
}
export function jobs(s) {
  const values=s.data.jobs.filter(j=>!['done','cancelled'].includes(j.status)).slice(0,5);
  const labels={queued:'等待处理',submitting:'提交到引擎',unknown:'核对提交状态',engine_queued:'引擎排队中',generating:'正在生成',collecting:'整理生成素材',processing:'处理视频',failed:'已失败'};
  return values.length?`<div class="jobs">${values.map(j=>`<div class="job ${j.status==='failed'?'':'active-job'}"><div>${j.status==='failed'?'':`<span class="progress-dots"><i></i><i></i><i></i></span>`}<strong>${escape(labels[j.status]||j.status)}</strong> · ${escape(j.title)}<small>${escape(j.recipe||'视频处理')}${j.batch?' · 第 '+j.batch.index+'/'+j.batch.count+' 抽':''}${j.seed!=null?' · '+seedButton(j.seed):''}</small>${j.error?`<div class="job-error">${escape(j.error)}</div>`:''}</div>${j.status==='failed'?button('收起','dismiss-job','small quiet',`data-id="${j.id}"`):button('取消','cancel-job','small quiet',`data-id="${j.id}"`)}</div>`).join('')}</div>`:'';
}
export function studio(s) {
  const v=currentShot(s);
  if(!v)return `${head(s,escape(s.data.project.title),'先新建一个镜头，或从回收站恢复。')}${empty('这里还没有镜头。','素材与生成记录继续保留。',button('＋ 新镜头','new-shot','primary'))}${button('镜头回收站（'+(s.data.project.archived_shots?.length||0)+'）','shot-trash','quiet small','style="margin-top:16px"')}`;
  const t=currentTake(s),m=mediaById(s,t?.media),r=recipeById(s,v.recipe)||s.data.recipes.find(r=>r.kind==='video');
  const active=s.data.jobs.some(j=>j.shot===v.id&&j.kind==='generation'&&!['done','failed','cancelled'].includes(j.status));
  const available=s.data.recipes.filter(r=>r.kind==='video');
  const batchMax=r.capabilities.batch_max||1,count=batchMax>1?Math.min(batchMax,v.batch_count||1):1;
  const isAdopted=t&&v.adopted===t.id;
  const [before,after]=retakeNeighbors(s.data.project.shots,v.id),canRetake=!!before?.adopted&&!!after?.adopted&&!active;
  return `${head(s,escape(s.data.project.title),'一段一段挑选，慢慢组成你的作品。',(s.data.profile==='portable'?'':button('审阅镜头包','cards-open','primary small'))+button('导出镜头卡','card-export','quiet small',s.data.profile!=='portable'&&(v.resume_sampling||v.recipe!=='h3-draft'||v.transition==='continue')?'disabled title="仅导出可独立拍摄的小样卡"':'')+button('查看剧本','script','quiet small'))}
  <div class="workspace"><div class="studio-main">
  <div class="page-head shot-heading" style="margin-bottom:15px"><div class="view-title"><label for="shot-title">镜头名称</label><input id="shot-title" aria-label="镜头名称" data-field="title" maxlength="100" value="${escape(v.title)}"></div><div class="shot-actions">${button('改名','rename-shot','quiet small')}${button('复制','copy-shot','quiet small','aria-label="复制镜头"')}${button('删除镜头','delete-shot','quiet small')}</div></div>
  ${!t&&s.data.profile==='portable'?`<div class="viewer pilot-view">${v.first_frame?`<img src="${url(s,v.first_frame)}" alt="固定首帧"><span class="viewer-tag">固定首帧 · 未生成</span>`:`<div class="viewer-placeholder">${icon('film')}<h3>${v.card_line?escape(v.card_line):'从自己的第一镜开始'}</h3><p>${s.data.engine.offline?'可导入已有视频，查看、选择和剪辑。':'检查提示词与参考图，确认后再生成。'}</p>${button('导入已有视频','upload-candidate','quiet small')}</div>`}</div>`:viewer(s,t?.media,isAdopted?'已采用':'候选预览')}
  <div class="viewer-footer"><div class="viewer-description">${m?`<strong>${seconds(m.metadata.duration)}</strong> · ${m.metadata.width} × ${m.metadata.height} ${t.snapshot.seed!==undefined?'· '+seedButton(t.snapshot.seed):''}`:s.data.profile==='portable'?'':'生成结果会出现在这里。'}<div class="pills" style="margin-top:7px">${t?.snapshot?.resume_sampling?button('回看来源小样','origin-take','quiet small',`data-id="${t.snapshot.resume_sampling.take}"`):''}${v.stale?pill('上游版本变化 · 请复核','warn'):''}${t?.snapshot.recipe?pill(recipeById(s,t.snapshot.recipe)?.name||t.snapshot.recipe):''}</div></div><div class="plain-row">${t?button(isAdopted?(v.stale?'确认仍可采用':'✓ 已采用'):'采用这一版','adopt',isAdopted?'quiet':'primary',`data-id="${t.id}"`):''}${t?.snapshot.recipe==='h3-draft'&&t.id!==v.resume_sampling?.take&&(s.data.profile!=='portable'||v.recipe==='h3-draft')?button(t.sampling_checkpoint?'选中这张卡 · 准备二采':s.data.profile==='portable'?'准备正式版 · 重新采样':'转正式生成（旧卡重新采样）','formalize','quiet small'):''}${isAdopted?button('撤销采用','unadopt','quiet small'):''}</div></div>
  <div class="retake-bar">${button('重拍（固定首末帧）','retake-fixed','quiet small',canRetake?'':`disabled title="${active?'请等待本镜任务结束':'需要前后两镜都已采用'}"`)}${v.before_retake?button('撤销重拍准备','undo-retake','quiet small'):''}${v.adopted&&before?.adopted?button('对照接缝','compare-seam','quiet small',`data-id="${v.id}"`):''}${m?.metadata.audio?button('提取声音参考','extract-voice','quiet small',`data-media="${m.id}"`):''}</div>
  ${candidates(s,v)}
  <div class="continuation-bar"><strong>下一镜</strong><div class="continuation-actions">${button('下一镜（固定首帧）','continue','small quiet',`data-mode="reframe" ${!v.adopted?'disabled':''}`)}${button('下一镜（不固定首帧）','continue','small quiet',`data-mode="cut" ${!v.adopted?'disabled':''}`)}${s.data.profile==='portable'?'':button('下一镜（延续动作与声音）','continue','small quiet',`data-mode="continue" ${!v.adopted?'disabled':''}`)}</div></div>
  <div id="jobs-region">${jobs(s)}</div>${strip(s)}<div class="shot-footer">${button('镜头回收站（'+(s.data.project.archived_shots?.length||0)+'）','shot-trash','quiet small')}</div></div>
  <aside class="studio-side panel"><div class="settings-top"><strong>这一段怎么拍</strong><span class="save-state" id="save-state">已保存</span></div><div class="generate-box">${batchMax>1?field('抽卡次数','batch_count',count,{type:'number',options:Array.from({length:batchMax},(_,i)=>({value:i+1,label:i?'连抽 '+(i+1)+' 次':'抽 1 次'}))}):''}${button(s.data.engine.offline?'离线审阅 · 生成已关闭':s.data.profile==='portable'&&!r.readiness.ready?'方案缺少依赖':active?'已提交，等待结果':(v.resume_sampling?'继续二采':count>1?'连抽 '+count+' 次':s.data.profile==='portable'?(r.mode==='draft'?'生成独立小样':'生成正式片段'):'重抽一次')+' '+icon('arrow'),'generate','primary wide',active||s.data.engine.offline||(s.data.profile==='portable'&&!r.readiness.ready)?'disabled':'')}${v.resume_sampling?button('取消二采 / 修改输入','sampling-redraft','quiet wide sampling-cancel',active?'disabled':''):''}</div><div class="seed-box"><span class="field-label">种子 ${button('复制','copy-seed','seed-copy','data-seed-input="input[data-field=seed]" aria-label="复制当前镜头种子"')}</span><div class="fields-row"><input class="input" type="number" data-field="seed" aria-label="种子" value="${v.seed}" min="0" max="9007199254740991"><label class="checkbox-row"><input type="checkbox" data-field="randomize" ${v.randomize?'checked':''}>每次换一个</label></div>${count>1?'<p class="field-hint batch-seed-help">连抽使用不同种子；锁定时从所填种子依次加1。</p>':''}</div><div class="settings-body" id="shot-settings">
  ${field('生成方案','recipe',r.id,{options:available.map(x=>({value:x.id,label:x.name+((!s.data.engine.offline&&s.data.profile==='portable'&&!x.readiness.ready)?' · 缺依赖':'')})),})}
  ${s.data.profile==='portable'?`<p class="pilot-tip">${escape(r.description)}</p>`:''}
  <details class="details scheme-parameters" data-detail="shot-parameters"><summary><strong>生成参数</strong><span>${escape(parameterSummary(r,v.params))}</span></summary><div class="parameter-fields">${recipeFields(r,v.params)}${button('恢复此方案默认参数','reset-shot-params','quiet small')}</div></details>
  ${v.reference_reserve?.length?`<p class="field-hint">另有 ${v.reference_reserve.length} 张图已保留；当前方案不发送，切回支持的方案会恢复。</p>`:''}
  ${r.capabilities.first_frame?`<div class="first-frame-box"><div class="reference-title"><span>首帧</span><small>${v.first_frame?'已固定':'可选'}</small></div><div class="first-frame-row"><button class="anchor" data-action="pick-anchor" data-anchor="first_frame" aria-label="${v.first_frame?'替换固定首帧':'选择首帧图片'}">${v.first_frame?`<img src="${url(s,v.first_frame)}" alt="已固定的首帧">`:icon('plus')}<span>${v.first_frame?'替换首帧':'拖入 / 选择首帧'}</span></button><div>${v.first_frame?button('取消固定首帧','clear-anchor','quiet small','data-anchor="first_frame"'):''}</div></div></div>`:''}
  ${v.prompt_stale?'<div class="notice-inline">参考顺序或方案已变，请检查提示词中的图号，或重新让 AI 编写。</div>':''}
  <div class="prompt-assist">${button('让 AI 写提示词','ai-prompt','quiet small')}</div>
  ${field('视频提示词','prompt',v.prompt,{area:true,attrs:'placeholder="在这里粘贴 AI 给出的镜头提示词…"'})}
  ${r.capabilities.negative?field('负向提示词','negative',v.negative,{area:true}):''}
  ${refSlots(s,v,r)}
  ${characterVoices(s.data.project.assets,v.references,v.card_audio).length?`<div class="voice-summary"><strong>角色声音参考${r.capabilities.audio_references?'':' · 当前方案不使用'}</strong>${characterVoices(s.data.project.assets,v.references,v.card_audio).map(({asset:a,picture},i)=>`<div><span>${r.capabilities.audio_references?'Audio '+(i+1)+' · ':''}${escape(a.title)} · Picture ${picture}</span>${button('管理','asset-detail','quiet small',`data-id="${a.id}"`)}</div>`).join('')}${r.capabilities.audio_references&&characterVoices(s.data.project.assets,v.references,v.card_audio).length>r.capabilities.audio_references?'<p class="field-hint">声音参考超出上限，请减少人物参考。</p>':''}</div>`:''}
  ${v.card_audio?`<div class="card-sound-note">按镜头卡顺序绑定 · ${v.card_audio.length} 份声音 ${button('改用素材库自动匹配','unbind-card','quiet small')}</div>`:''}
  ${r.capabilities.last_frame?`<details class="details" data-detail="tail-anchor" ${v.last_frame?'open':''}><summary>固定尾帧 · 按需使用${v.last_frame?' · 已固定':''}</summary><div class="anchor-row"><button class="anchor" data-action="pick-anchor" data-anchor="last_frame">${v.last_frame?`<img src="${url(s,v.last_frame)}" alt="尾帧">`:icon('plus')}尾帧</button></div>${v.last_frame?button('取消固定尾帧','clear-anchor','quiet small','data-anchor="last_frame"'):''}</details>`:''}
  ${v.notes||v.reference_requests?.length?`<details class="details" data-detail="shot-notes"><summary>镜头意图与计划素材</summary>${v.reference_requests?.length?`<p class="field-hint">剧本计划参考：${escape(v.reference_requests.join('、'))}。可按当前镜头需要调整上面的图片。</p>`:''}${field('镜头备注','notes',v.notes||'',{area:true})}</details>`:''}
  </div><div class="generate-box">${button('检查输入','preflight','quiet small','style="width:100%"')}</div></aside></div>`;
}
export function assets(s) {
  const query=(s.assetSearch||'').trim().toLowerCase(),matches=a=>!query||[a.title,a.type,a.prompt].filter(Boolean).join(' ').toLowerCase().includes(query);
  const values=s.data.project.assets.filter(a=>!!a.archived===!!s.assetTrash&&(s.assetFilter==='全部'||a.type===s.assetFilter)&&matches(a));
  const deleted=s.assetTrash?s.data.media.filter(m=>m.metadata.archived&&matches(m)):[];
  const types=['全部',...new Set(s.data.project.assets.filter(a=>!!a.archived===!!s.assetTrash).map(a=>a.type))];
  const target=currentShot(s);
  return `${head(s,'素材库','人物、服装与场景只需选定一次，随时复用。',button('＋ 新建素材','new-asset','primary'))}
  <div class="asset-toolbar"><input class="input" id="asset-search" aria-label="搜索素材" placeholder="搜索名称、类型或描述…" value="${escape(s.assetSearch||'')}">${button(s.assetTrash?'返回素材库':'回收站','toggle-trash','quiet small')}</div>
  ${s.assetTrash?'':`<div class="asset-target"><span>添加参考到</span><select class="input" data-use-shot aria-label="素材要用于哪个镜头">${s.data.project.shots.map(v=>`<option value="${v.id}" ${target?.id===v.id?'selected':''}>${escape(v.title)}</option>`).join('')}</select></div>`}
  <div class="filter-row">${types.map(t=>`<button class="filter ${s.assetFilter===t?'active':''}" data-action="filter-assets" data-filter="${escape(t)}">${escape(t)}</button>`).join('')}<span class="result-count">${values.length+deleted.length} 项</span></div>
  <div class="asset-grid">${values.map(a=>{
    const id=assetMediaId(s,a,s.assetTrash),m=mediaById(s,id);
    return `<article class="asset-card" data-asset-card="${a.id}"><div class="asset-image ${m?.kind==='audio'?'audio-asset':''}">${m?(m.kind==='image'?`<button class="image-button" data-action="asset-detail" data-id="${a.id}" aria-label="查看 ${escape(a.title)}"><img src="${m.url}" alt="${escape(a.title)}"></button>`:m.kind==='audio'?`<span class="audio-mark">♪</span>${audioPlayer(m)}`:`<video controls preload="metadata" src="${m.url}"></video>`):`${icon('assets')}<span class="muted" style="margin-left:8px">等待参考图</span>`}</div><div class="asset-card-body"><div class="asset-card-title"><h3>${editableName(a.title,'asset',a.id)}</h3>${pill(a.type)}</div>${a.voice_media?'<p class="field-hint">已绑定声音参考</p>':''}<div class="asset-card-actions">${s.assetTrash?button('恢复素材','restore-asset','small primary',`data-id="${a.id}"`):`${button('查看 / 编辑','asset-detail','small quiet',`data-id="${a.id}"`)}${isCharacter(a)&&m?.kind==='image'?button('声音参考','pick-voice','small quiet',`data-asset="${a.id}" aria-label="管理 ${escape(a.title)} 的声音参考"`):''}${m?.kind==='image'?button('用作参考','use-asset','small',`data-media="${m.id}"`):''}${m?.kind==='video'?button('用作候选','use-video','small',`data-media="${m.id}"`):''}${m?.kind==='video'&&m.metadata.audio?button('提取声音参考','extract-voice','small quiet',`data-media="${m.id}"`):''}${button('删除','archive-asset','small quiet',`data-id="${a.id}" aria-label="删除 ${escape(a.title)}"`)}`}</div></div></article>`;
  }).join('')}${deleted.map(m=>`<article class="asset-card"><div class="asset-image">${m.kind==='image'?`<img src="${m.url}" alt="${escape(m.title)}">`:m.kind==='audio'?audioPlayer(m):`<video src="${m.url}" controls preload="metadata"></video>`}</div><div class="asset-card-body"><h3>${escape(m.title)}</h3><p class="field-hint">已删除的${m.kind==='image'?'图片':m.kind==='audio'?'音频':'视频'}</p>${button('恢复素材文件','restore-media','small primary',`data-id="${m.id}"`)}</div></article>`).join('')}${!s.assetTrash?`<button class="asset-drop" data-action="upload-assets" id="asset-dropzone">${icon('upload')}<strong>把素材拖到这里</strong><p>图片、视频、声音参考 · 支持多选<br>或点击从电脑选择</p></button>`:''}</div>${s.assetTrash&&!values.length&&!deleted.length?empty('回收站是空的。','删除的素材会保存在这里，可以随时恢复。','', 'assets'):''}`;
}
export function timelineView(s) {
  const adopted=s.data.project.shots.filter(v=>v.adopted),preview=s.data.project.exports.filter(e=>e.mode==='preview'&&!e.seam&&e.signature===s.data.timeline_signature).at(-1);
  return `${head(s,'剪辑与审阅','拖动调整顺序，裁切片段，重点检查每一个接缝。',button('送往后期 · 新建副本','post-create','quiet',adopted.length?'':'disabled')+button('更新整片预览','preview','primary'))}
  ${preview||s.previewId?`<div class="timeline-preview">${viewer(s,s.previewId||preview?.media,s.previewId?'接缝预览':s.data.jobs.some(j=>j.kind==='export'&&j.mode==='preview'&&!j.seam&&!['done','failed','cancelled'].includes(j.status))?'整片粗剪 · 正在更新到最新采用版本':'整片粗剪 · 轻量预览')}${s.data.project.shots.some(v=>v.stale)?'<p class="review-copy">有片段依赖已改变，粗剪保留它们供你检查。</p>':''}</div>`:''}
  <div class="section-title"><h2>镜头顺序 <span class="count">${adopted.length} 段已采用</span></h2>${button('回到镜头制作','navigate','quiet small','data-page="studio"')}</div>
  ${adopted.length?`<div class="timeline-list">${adopted.map((v,i)=>{
    const t=v.takes.find(t=>t.id===v.adopted),m=mediaById(s,t.media);return `<div class="timeline-item" draggable="true" data-timeline-shot="${v.id}"><div class="timeline-index">${String(i+1).padStart(2,'0')}<small>⠿</small></div><img src="${url(s,m.metadata.thumbnail||m.metadata.first)}" alt="${escape(v.title)}"><div><h3>${escape(v.title)}</h3><div class="pills">${pill(seconds(m.metadata.duration))}${v.stale?pill('待复核','warn'):pill('已采用','good')}</div><div style="margin-top:6px">${button('查看镜头','edit-shot','small quiet',`data-id="${v.id}"`)}${i?button('对照接缝','compare-seam','small quiet',`data-id="${v.id}"`):''}</div></div><div class="trim-row"><label>从第几秒开始<input type="number" min="0" step="0.041667" value="${v.trim_in}" data-trim-shot="${v.id}" data-trim-key="trim_in" aria-label="${escape(v.title)} 开始时间"></label><label>到第几秒结束<input type="number" min="0" max="${m.metadata.duration}" step="0.041667" value="${v.trim_out??m.metadata.duration}" data-trim-shot="${v.id}" data-trim-key="trim_out" aria-label="${escape(v.title)} 结束时间"></label></div><div class="order-controls"><button data-action="move-shot" data-id="${v.id}" data-direction="-1" aria-label="上移镜头">↑</button><button data-action="move-shot" data-id="${v.id}" data-direction="1" aria-label="下移镜头">↓</button></div></div>`;
  }).join('')}</div>`:empty('先选定一段你喜欢的视频。','在制作页点击“采用这一版”，它就会进入这里。',button('去挑选镜头','navigate','primary','data-page="studio"'))}
  <div id="jobs-region">${jobs(s)}</div>`;
}
export function exportView(s) {
  const shots=s.data.project.shots.filter(v=>v.adopted),entries=s.data.project.exports.filter(e=>e.mode==='final'),last=entries.at(-1)||s.data.project.exports.filter(e=>!e.seam).at(-1);
  const duration=shots.reduce((n,v)=>{const m=mediaById(s,v.takes.find(t=>t.id===v.adopted)?.media);return n+(v.trim_out??m?.metadata.duration??0)-v.trim_in;},0);
  return `${head(s,'成片导出','预览、正式成片与制作资料，都可以从这里保存。')}
  <div class="export-layout"><div>${viewer(s,s.previewId||last?.media,last?.mode==='final'?'正式成片':'粗剪预览')}${last?`<div style="margin-top:15px">${button('保存这份视频 '+icon('export'),'download-media','quiet',`data-id="${s.previewId||last.media}"`)}</div>`:''}</div>
  <div class="panel panel-pad"><div class="panel-heading"><h3>导出设置</h3>${pill('本机处理')}</div><div class="guide-card" style="margin-bottom:20px"><div><strong>${shots.length} 段采用片段 · ${seconds(duration)}</strong></div></div>${field('输出规格','export-size',s.exportSize||'native',{data:false,options:[{value:'native',label:'沿用素材尺寸'},{value:'1920x1080',label:'1080P · 1920 × 1080'},{value:'2560x1440',label:'2K · 2560 × 1440'},{value:'3840x2160',label:'4K · 3840 × 2160'}]})}<p class="field-hint" style="margin-bottom:18px">导出尺寸仅缩放画面。</p>${button('导出正式成片 '+icon('arrow'),'final-export','primary wide',!shots.length?'disabled':'')}<div style="margin-top:12px">${button('更新整片预览','preview','quiet','style="width:100%"')}</div><div style="margin-top:12px">${button('保存项目资料','project-export','quiet','style="width:100%"')}</div></div></div>
  <div id="jobs-region">${jobs(s)}</div><div class="export-history"><div class="section-title"><h2>正式成片 <span class="count">${entries.length} 份</span></h2></div>${entries.map((e,i)=>{const m=mediaById(s,e.media);return `<div class="export-entry"><div><h3>成片 ${String(i+1).padStart(2,'0')}</h3><p>${m?.metadata.width} × ${m?.metadata.height} · ${seconds(m?.metadata.duration)} · ${time(m?.created)}</p></div><div class="plain-row">${button('播放','play-export','quiet small',`data-id="${e.media}"`)}${button('保存视频','download-media','small',`data-id="${e.media}"`)}</div></div>`;}).reverse().join('')||'<p class="muted" style="font-size:14px">导出的正式成片会保存在这里。</p>'}</div>`;
}
export function schemes(s) {
  return `${head(s,'生成方案','生成方案包含工作流、参数、能力与版本。选择适合当前镜头的方案。',s.data.profile==='portable'?'':button('导入生成方案','install-scheme','primary'))}
  <div class="filter-row" ${s.data.profile==='portable'?'style="display:none"':''}>${['全部','视频','图片'].map(t=>`<button class="filter ${s.schemeFilter===t?'active':''}" data-action="filter-schemes" data-filter="${t}">${t}</button>`).join('')}</div>
  <div class="scheme-grid">${s.data.recipes.filter(r=>s.schemeFilter==='全部'||r.kind===(s.schemeFilter==='视频'?'video':'image')).map(r=>`<article class="scheme" data-scheme="${r.id}"><div class="scheme-icon">${icon(r.kind==='video'?'film':'assets')}</div><h3>${escape(r.name)}</h3><div class="scheme-features">${pill(r.kind==='video'?'视频':'图片')}${r.output?pill(r.output.width+' × '+r.output.height):''}${r.capabilities.references?pill(r.capabilities.references+' 张参考图'):pill('文本输入')}${r.capabilities.motion_context?pill('声画续接','good'):''}${r.capabilities.negative?pill('正向 + 负向'):''}</div><details class="details scheme-controls"><summary>修改方案默认参数${r.custom_defaults?' · 已自定义':''}</summary><div style="margin-top:16px">${recipeFields(r,{},'schemeparam:'+r.id+':')}<div class="plain-row">${button('保存默认参数','scheme-defaults','primary small')}${button('恢复内置默认','scheme-reset','quiet small')}</div></div></details><div class="scheme-meta"><span>版本 ${escape(r.version)} · ${s.data.engine.offline?'离线审阅':r.readiness.ready?'依赖就绪':'缺少依赖'}</span><div class="plain-row">${r.versions?.length>1?button('版本','scheme-version','quiet small',`data-id="${r.id}"`):''}${button('详情','scheme-detail','quiet small',`data-id="${r.id}"`)}</div></div></article>`).join('')}</div>
`;
}
export function renderPage(s) {
  if(s.page!=='projects'&&!s.data.project&&s.page!=='schemes')return `${head(s,'从一个作品开始。','新建作品，或打开已有作品继续制作。')}${empty('还没有选择作品。','新建作品，导入镜头卡或本地视频。',button('新建作品','new-project','primary'))}`;
  return ({projects,assets,studio,timeline:timelineView,export:exportView,schemes}[s.page]||projects)(s);
}
