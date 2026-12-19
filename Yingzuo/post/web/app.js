const $ = selector => document.querySelector(selector)
const screen = $('#screen')
const sound = $('#sound')
const roles = {DX:'对白', AMB:'环境', FX:'拟音', MX:'音乐'}
const modes = {film:'1080p 成片', clean:'1080p 干净版', preview:'540p 预览', project:'工程压缩包', mix:'混音试听'}
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const pad = n => String(n).padStart(2,'0')
const clock = n => [Math.floor(n/86400),Math.floor(n/1440)%60,Math.floor(n/24)%60,n%24].map(pad).join(':')
const len = c => Math.ceil((c.end-c.start)/c.speed)
const total = () => doc.clips.reduce((s,c)=>s+len(c),0)
const before = i => doc.clips.slice(0,i).reduce((s,c)=>s+len(c),0)
const current = () => Math.max(0, Math.floor(screen.currentTime*24+.0001))
const changed = () => JSON.stringify(doc) !== saved
const id = () => crypto.randomUUID().replaceAll('-','').slice(0,12)
let project = new URLSearchParams(location.search).get('project') || ''
let doc, saved, tab = 'cuts', selected = 0, history = [], files = [], issues = {}
let viewing, busy = false, upload, initialSeek = 0, notifyTimer
const url = (path,extra={}) => path+'?'+new URLSearchParams({project,...extra})
const filmLink = name => url('/result',{name})
function message(text, error=false) {
  clearTimeout(notifyTimer)
  const box=$('#message')
  box.textContent=text
  box.className=error?'error':''
  box.hidden=!text
  if (!error && text && !busy) notifyTimer=setTimeout(()=>box.hidden=true,5000)
}
async function request(path, body, extra={}) {
  const options=body===undefined?{}:{
    method:'POST',headers:{'X-Workbench':'1'},body:body instanceof File?body:JSON.stringify(body)
  }
  const response=await fetch(url(path,{rev:doc?.revision,...extra}),options)
  const result=await response.json()
  if (!response.ok) throw new Error(result.error||'未能完成操作')
  return result
}
async function run(task,label='') {
  if(busy) return
  busy=true
  document.querySelectorAll('header,main').forEach(el=>el.inert=true)
  if(label) message(label)
  else message('')
  try {await task()}
  catch(e) {message(e.message,true)}
  finally {
    busy=false
    document.querySelectorAll('header,main').forEach(el=>el.inert=false)
    if(!$('#message').classList.contains('error') && !$('#message').hidden)
      notifyTimer=setTimeout(()=>$('#message').hidden=true,5500)
  }
}
function syncStatus() {
  const dirty=doc && changed()
  $('#status').textContent=doc?(dirty?'未保存':'已保存 · '+doc.revision):'未打开'
  $('#status').classList.toggle('dirty',!!dirty)
  $('[data-act=undo]').disabled=!history.length
  $('[data-act=save]').disabled=!dirty
  $('[data-act=film]').disabled=!doc
  if (viewing) {
    const stale = viewing.rev && (viewing.rev!==doc.revision||dirty)
    $('#now').textContent = viewing.label + (stale?' · 修改后请重新预览':'')
  }
}
function snapshot() {
  history.push(structuredClone(doc))
  if(history.length>35) history.shift()
}
function receive(state, reset=false) {
  doc=state.doc; saved=JSON.stringify(doc); files=state.files; issues=state.issues
  selected=Math.min(selected,doc.clips.length-1)
  if(reset) history=[]
  $('#editor').hidden=false
  $('#missing').innerHTML=Object.entries(issues).map(([key,v])=>'<div class="warning row"><span class="spacer">'+esc(v)+'</span><button data-act="relink" data-key="'+key+'">重新连接</button></div>').join('')
  draw()
}
async function save() {
  if (!changed()) return
  const state=await request('/api/save',doc)
  receive(state)
  $('#projects').selectedOptions[0].textContent=doc.title
}
async function init(wanted=project) {
  const list=await request('/api/projects')
  $('#projects').innerHTML=list.map(p=>'<option value="'+esc(p.id)+'">'+esc(p.title)+'</option>').join('')
  if(!list.length){syncStatus();message('还没有工程。可先新建，再导入 24 帧原片。');return}
  if(!wanted) wanted=list.find(p=>p.id==='morning-bell')?.id||list[0].id
  if(!list.some(p=>p.id===wanted)){
    $('#projects').selectedIndex=-1
    throw new Error('未找到指定工程。请检查后期台的工程目录，或选择现有工程。')
  }
  const state=await request('/api/state',undefined,{project:wanted})
  project=wanted
  window.history.replaceState(null,'',url('/'))
  $('#projects').value=project
  selected=0
  tab=project==='morning-bell'?'captions':'cuts'
  sound.pause();sound.hidden=true
  viewing=null
  screen.pause();screen.removeAttribute('src');screen.load()
  receive(state,true)
  const film=files.find(n=>/^(film|preview|clean)-/.test(n))
  const ix=doc.clips.findIndex(c=>c.asset&&!issues[c.asset])
  if(film) showFilm(film)
  else if(ix!==-1) showSource(ix)
  else $('#now').textContent='导入原片或合成黑场预览'
}
function watch(link, label, key, rev, seek=0) {
  sound.pause()
  screen.pause()
  viewing={key,rev,label}
  initialSeek=seek
  screen.src=link
  screen.volume=.35
  syncStatus()
}
function showSource(i) {
  const c=doc.clips[i]
  if(!c?.asset || issues[c.asset]) return
  watch(url('/source',{key:c.asset}), '原片 · '+c.name, c.asset, null, c.start)
}
function showFilm(name) {
  watch(filmLink(name), modes[name.split('-')[0]], null, Number(name.split('-')[1].slice(1)))
}
function seek(n) {
  if(!screen.src) return
  screen.pause()
  screen.currentTime=Math.max(0,Math.min(n,Math.round(screen.duration*24)-1))/24+.001
}
screen.onloadedmetadata=()=>seek(initialSeek)
screen.onloadeddata=()=>{ if(!initialSeek) screen.currentTime=0 }
screen.ontimeupdate=()=>{
  $('#stamp').textContent=clock(current())
  $('#frame').textContent=(viewing?.key?'原片':'成片')+'第 '+current()+' 帧'
}
screen.onerror=()=>{if(screen.getAttribute('src')) message('浏览器暂时无法播放此文件，请先合成预览。',true)}
screen.onplay=()=>sound.pause()
sound.onplay=()=>screen.pause()

function drawTimeline() {
  $('#length').textContent=total()+' 帧 · '+clock(total())
  $('#rail').innerHTML=doc.clips.map((c,i)=>
    '<button class="clip '+(c.asset?'':'black ')+(i===selected?'sel':'')+'" data-act="select" data-i="'+i+'" title="'+esc(c.name)+' · 出现在 '+clock(before(i))+'" style="flex:'+Math.max(1,len(c))+' 0 0">'
    +'<b>'+pad(i+1)+' '+esc(c.name.split(' · ')[0])+'</b><small>'+len(c)+' 帧'+(c.speed>1?' ×'+c.speed:'')+'</small></button>').join('')
  $('#lanes').innerHTML=Object.entries(roles).map(([role,name])=>{
    const t=doc.tracks[role]
    return '<button class="'+(!t.asset||t.mute?'off':'')+'" data-act="tab" data-tab="sound" data-role="'+role+'">'+name+' '+(!t.asset?'＋':t.mute?'静音':t.solo?'独听':t.gain+' dB')+'</button>'
  }).join('')+'<button data-act="tab" data-tab="captions">字幕 '+(doc.subtitles?doc.captions.length+' 句':'关闭')+'</button>'
  $('#summary').textContent=doc.clips.length+' 段 · '+new Set(doc.clips.map(c=>c.asset).filter(Boolean)).size+' 份原片'
  syncStatus()
}
function drawFiles(){
  $('#files').innerHTML=files.map(f=>{
    const [mode,v]=f.split('-')
    return '<div class="file"><span>'+modes[mode]+' · '+v+'</span>'+(mode==='project'?'':'<button data-act="view" data-file="'+esc(f)+'">播放</button>')+
      '<a href="'+esc(filmLink(f))+'" download="'+esc(f)+'">下载</a></div>'
  }).join('')
}
function target(path) {
  const fields=path.split('.')
  const name=fields.pop()
  return [fields.reduce((o,k)=>o[k],doc),name]
}
function get(path){const [obj,key]=target(path);return obj[key]}
function field(label,path,min,max,type='number'){
  return '<label>'+label+'<input data-path="'+path+'" type="'+type+'" value="'+esc(get(path))+'" '+(type==='number'?'min="'+min+'" max="'+max+'"':'')+'></label>'
}
function check(label,path) {
  return '<label class="switch"><input type="checkbox" data-path="'+path+'" '+(get(path)?'checked':'')+'>'+label+'</label>'
}
function select(label,path,opts) {
  return '<label>'+label+'<select data-path="'+path+'">'+Object.entries(opts).map(([k,v])=>'<option value="'+k+'" '+((get(path)??'bottom')==k?'selected':'')+'>'+v+'</option>').join('')+'</select></label>'
}
function button(act,text,attrs='') {return '<button data-act="'+act+'" '+attrs+'>'+text+'</button>'}
function cuts(){
  const i=selected, c=doc.clips[i], m=doc.media[c.asset], p='clips.'+i+'.'
  return '<div class="row"><span class="index spacer">第 '+pad(i+1)+' 段 · '+clock(before(i))+'</span>'+
    (m?button('source','看原片'):'')+'</div><div class="bottom">'+field('片段名称',p+'name',0,0,'text')+'</div>'+
    (m?'<p class="small">'+esc(m.name)+' · '+m.width+' × '+m.height+' · '+m.frames+' 帧</p>':'')+
    '<div class="grid">'+field('入点 / 帧',p+'start',0,m?.frames||86400)+field('出点 / 帧',p+'end',1,m?.frames||86400)+select('播放速度',p+'speed',{1:'原速',2:'2 倍',3:'3 倍'})+'</div>'+
    '<div class="row tight">'+(m?button('in','当前帧作入点')+button('out','保留至当前帧'):'')+'</div>'+
    (m?.audio?'<div class="bottom">'+check('保留这段原声 · 随画面变速',p+'original')+'</div>':'')+
    '<p>按源帧剪切。变速从入点开始隔帧取画面，原声保留音调。外部音轨与字幕固定在成片时间上。</p>'+
    '<div class="row tight">'+button('left','前移',i?'':'disabled')+button('right','后移',i<doc.clips.length-1?'':'disabled')+button('copy','再用一次')+button('remove','移除','class="danger" '+(doc.clips.length===1?'disabled':''))+'</div>'+
    (m?'<div class="section">'+check('重新取景 · 铺满画幅',p+'reframe')+
    '<div class="grid">'+field('缩放 %',p+'zoom',100,250)+field('左右 %',p+'x',0,100)+field('上下 %',p+'y',0,100)+'</div><p>50% 为居中。先勾选效果，再合成预览。</p></div>'+
    '<div class="section row">'+check('调整曝光',p+'light')+field('亮度 −30 至 30',p+'exposure',-30,30)+'</div>':'')
}
function tracks() {
  return '<div class="row"><h2>四轨混音</h2>'+button('mix','合成试听','class="primary"')+'</div>'+
    '<p>独听会关闭原片声音和其余音轨。静音优先。所有时间值以帧计，24 帧为一秒。保留原声的片段请在剪辑页单独关闭，以免重叠。</p>'+
    Object.entries(roles).map(([key,name])=>{
      const t=doc.tracks[key],m=doc.media[t.asset],p='tracks.'+key+'.'
      return '<div class="section" id="track-'+key+'"><div class="row tight"><h3>'+name+' · '+key+'</h3>'+button('track',m?'换音频':'＋ 导入音频','data-role="'+key+'"')+
        (m?button('clear','移除','data-role="'+key+'"'):'')+'</div>'+
        (m?'<p class="small">'+esc(m.name)+' · '+m.frames+' 帧</p><div class="row">'+check('独听',p+'solo')+check('静音',p+'mute')+field('音量 dB',p+'gain',-60,18)+'</div>'+
          '<div class="grid">'+field('原音入点',p+'offset',0,m.frames-1)+field('成片起点',p+'at',0,86400)+'</div>'+
          '<div class="grid">'+field('淡入',p+'fadeIn',0,86400)+field('淡出',p+'fadeOut',0,86400)+'</div>':'')+'</div>'
    }).join('')
}
function captions(){
  return '<div class="row">'+check('烧录字幕','subtitles')+button('add','＋ 加一句')+'</div>'+
    (project==='morning-bell'?'<p>《晨铃》由代码绘制，原片没有字幕。改一句话，点「合成预览」看效果，无需模型。</p>':'')+
    '<p>时间按成片帧号填写，每行最多 24 字，支持两行。合成预览和成片均使用当前开关。</p>'+
    doc.captions.map((s,i)=>{
      const p='captions.'+i+'.'
      return '<div class="section"><div class="row tight"><span class="index spacer">第 '+pad(i+1)+' 句 · '+clock(s.start)+'</span>'+
      button('cue','定位','data-i="'+i+'"')+button('delete','移除','data-i="'+i+'"')+'</div>'+
      '<div class="grid">'+field('入点',p+'start',0,total()-1)+field('出点',p+'end',1,total())+select('位置',p+'position',{bottom:'下方',top:'上方'})+'</div>'+
      '<label>字幕文字<textarea data-path="'+p+'text" rows="2" maxlength="49">'+esc(s.text)+'</textarea></label></div>'
    }).join('')
}
function inspector() {
  document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('active',tab===b.dataset.tab))
  $('#inspector').innerHTML=({cuts,sound:tracks,captions})[tab]()
}
function draw(){drawTimeline();inspector();drawFiles()}
function updateField(el,snap) {
  const path=el.dataset.path
  if(!path) return
  const [obj,key]=target(path)
  const value=el.type==='checkbox'?el.checked:el.type==='number'||key==='speed'?Number(el.value):el.value
  if(obj[key]===value)return
  if(snap) snapshot()
  obj[key]=value
  drawTimeline()
}
$('#inspector').addEventListener('input',e=>{
  if(e.target.type==='number'&&e.target.value==='')return
  if(!e.target.dataset.started){snapshot();e.target.dataset.started='1'}
  updateField(e.target,false)
})
$('#inspector').addEventListener('change',e=>{
  if(e.target.type==='number'&&e.target.value==='')e.target.value=get(e.target.dataset.path)
  updateField(e.target,!e.target.dataset.started)
  delete e.target.dataset.started
})
function playAudio(name) {
  screen.pause()
  sound.hidden=false
  sound.src=filmLink(name)
  sound.volume=.35
  sound.play().catch(()=>message('试听已就绪，点击音频播放器播放。'))
}
function choose(target,key) {
  upload={target,key}
  const input=$('#upload')
  input.value=''
  input.accept=target==='video'?'.mp4,.mov,.webm,.mkv':target==='relink'?'':'.wav,.flac,.mp3,.m4a,.aac,.ogg'
  input.click()
}
$('#upload').onchange=e=>{
  const file=e.target.files[0]
  if(!file) return
  run(async()=>{
    if(upload.target!=='relink')await save()
    const state=await request('/api/upload',file,{...upload,name:file.name})
    if(upload.target==='video'){tab='cuts';selected=state.doc.clips.length-1}
    if(upload.target==='relink'&&changed()) {
      issues=state.issues
      await save()
    }
    else receive(state,true)
    if(upload.target==='video')showSource(selected)
    message(upload.target==='relink'?'已核对原件并重新连接。':'已另存工程副本中的素材，原文件保持不变。')
  },'正在复制并检查素材…')
}
function mayLeave(){
  return !doc||!changed()||confirm('仍有未保存的修改。放弃这些修改并继续？')
}
$('#projects').onchange=e=>{
  const next=e.target.value
  e.target.value=project
  if(mayLeave())run(()=>init(next))
}
$('#new').onclose=()=>{
  if($('#new').returnValue!=='ok')return
  run(async()=>{const res=await request('/api/new',{title:$('#title').value});await init(res.id)})
}
window.addEventListener('beforeunload',e=>{if(doc&&changed()){e.preventDefault();e.returnValue=''}})
document.addEventListener('click',e=>{
  const btn=e.target.closest('[data-act]')
  if(!btn||busy)return
  const {act,i,file,role}=btn.dataset
  if(act==='new'){if(mayLeave())$('#new').showModal();return}
  if(act==='save'){run(async()=>{await save();message('工程已保存。')});return}
  if(act in modes){
    run(async()=>{
      await save()
      const res=await request('/api/render',{}, {mode:act})
      files.unshift(res.name)
      drawFiles()
      if(act==='mix')playAudio(res.name)
      else if(act==='project')$('#files a').click()
      else showFilm(res.name)
      message(modes[act]+'已完成。可在交付区打开或下载。')
    },'正在保存并制作'+modes[act]+'，请保持页面打开…')
    return
  }
  if(act==='view'){file.startsWith('mix-')?playAudio(file):showFilm(file);return}
  if(act==='tab'){
    tab=btn.dataset.tab;inspector()
    $('#inspector').scrollTop=0
    if(role)$('#track-'+role)?.scrollIntoView({block:'nearest'})
    return
  }
  if(act==='video'||act==='track'||act==='relink'){choose(role||act,btn.dataset.key);return}
  if(act==='prev'||act==='next'){seek(current()+(act==='prev'?-1:1));return}
  if(act==='source'){showSource(selected);return}
  if(act==='cue'){
    if(!viewing?.key||project==='morning-bell'&&doc.clips.length===1)seek(doc.captions[i].start)
    else message('请先合成预览，再按成片时间定位。',true)
    return
  }
  if(act==='select'){
    selected=Number(i)
    tab='cuts'
    if(!viewing?.key&&viewing?.rev===doc.revision&&!changed())seek(before(selected))
    else if(doc.clips[selected].asset)showSource(selected)
    draw()
    return
  }
  if(act==='undo'){
    const old=history.pop()
    if(old){doc={...old,revision:doc.revision};selected=Math.min(selected,doc.clips.length-1);draw()}
    return
  }
  const c=doc.clips[selected]
  if((act==='in'||act==='out') && viewing?.key!==c.asset){message('请先点「看原片」，定位到要保留的帧。',true);return}
  snapshot()
  switch(act){
    case 'in':c.start=current();break
    case 'out':c.end=current()+1;break
    case 'copy':doc.clips.splice(++selected,0,{...structuredClone(c),id:id()});break
    case 'remove':doc.clips.splice(selected,1);selected=Math.min(selected,doc.clips.length-1);break
    case 'black':
      selected=0
      doc.clips.unshift({id:id(),name:'黑场',asset:null,start:0,end:24,speed:1,original:false,reframe:false,zoom:110,x:50,y:50,light:false,exposure:0,card:{}})
      tab='cuts'
      break
    case 'left':case 'right':{
      const j=selected+(act==='left'?-1:1)
      ;[doc.clips[selected],doc.clips[j]]=[doc.clips[j],doc.clips[selected]]
      selected=j
      break
    }
    case 'clear':doc.tracks[role]={asset:null,mute:false,solo:false,gain:0,at:0,offset:0,fadeIn:0,fadeOut:0};break
    case 'delete':doc.captions.splice(Number(i),1);break
    case 'add':{
      const start=doc.captions.reduce((a,s)=>Math.max(a,s.end),0)
      if(start>=total()){history.pop();message('末尾时间已用完，请先缩短或调整已有字幕。',true);return}
      doc.captions.push({start,end:Math.min(start+48,total()),text:'新字幕',position:'bottom'})
      break
    }
  }
  draw()
  if(act==='add')$('#inspector .section:last-child textarea')?.focus()
  $('#rail .sel')?.scrollIntoView({block:'nearest',inline:'nearest'})
})
run(()=>init())
